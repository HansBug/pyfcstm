"""Plan local trials with rollback of touched fields and region state."""

from collections import defaultdict

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model.model import IfBlock, Operation
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import render_c_action_body
from pyfcstm.utils import to_c_identifier

from .bounded import helpers
from .classify import FIELD
from .indexed import guard_body
from .layout import Unsupported, require
from .uniform import RegionRows, factor


def touched(ops):
    for op in ops:
        if isinstance(op, IfBlock):
            for branch in op.branches:
                yield from touched(branch.statements)
        else:
            require(isinstance(op, Operation), "unrecognized exit action")
            yield op.var_name


def undo(rows, s, t):
    machine_layout = rows.l
    ops = [*rows.groups[s.path, "exit"], t.effects]
    # A block-local temporary expires at the closing brace. Only fields of
    # the machine survive to the next candidate and need an undo record.
    persistent = machine_layout.model.persistent_variables
    fields = sorted(
        {name for block in ops for name in touched(block) if name in persistent}
    )
    require(len(fields) <= 16, "local exit record")
    load = []
    restore = []
    rows.peak_undo = max(rows.peak_undo, len(fields))
    for i, field in enumerate(fields):
        kind = "@M@Int" if persistent[field].type == "int" else "double"
        dest = "fcx->ctx.vars." + to_c_identifier(field)
        load.append(f"{kind} old_value_{i} = {dest};")
        restore.append(f"{dest} = old_value_{i};")
    return load, restore


class BranchRows:
    def __init__(self, machine_layout, poll):
        from .ordered import supported

        self.l = machine_layout
        self.poll = poll
        self.output = []
        self.uses_epilogue = False
        self.parent_probe = False
        self.guarded = False
        self.gates = {}
        self.modes = None
        self.peak_undo = 0
        require(
            4
            <= len(machine_layout.plan.regions)
            <= (991 if machine_layout.native_proof else 256)
            and not machine_layout.plan.hooks,
            "not a repeated local branch",
        )
        try:
            self.owner, self.done = supported(machine_layout, poll)
        except Unsupported:
            # supported() declines models with conditional or multiple owners.
            require(len(machine_layout.plan.regions) <= 256, "complex group work")
            # Entry guards require group rollback. A pure join may also use a single gate.
            from .owner_modes import shape

            try:
                self.owner, self.done = shape(machine_layout, poll)
                self.guarded = True
            except Unsupported:
                # Multiple owner modes keep the original dynamic state table.
                from .owner_modes import Modes

                modes = Modes(machine_layout, poll, parent_probes=True)
                if len(modes.owners) > 1:
                    self.modes = modes
                else:
                    require(len(modes.owners) == 1, "multiple group modes")
                self.owner = modes.owners[0]
                self.gates = modes.gates
                self.done = modes.done
        self.owner_id = machine_layout.ids[self.owner.path]
        require(
            max(len(s.transitions_from) for s in machine_layout.states)
            <= (36 if self.modes else 16),
            "too many transitions in a branch",
        )
        self.groups = defaultdict(list)
        for s, g, item in iter_action_items(machine_layout.model):
            action = _resolve(item)
            require(not action.is_abstract, "visible callback")
            if action.operations:
                self.groups[s.path, g].append(action.operations)
        self.shared = [machine_layout.root, self.owner]

    def accept(self, depth):
        self.uses_epilogue = True
        self.put(depth, "goto accepted;")

    def put(self, d, line):
        self.output.append("    " * d + line)

    emit = put

    @staticmethod
    def vars(text):
        return FIELD.sub(lambda m: "fcx->ctx.vars." + m[1], text)

    def block(self, d, ops):
        if not ops:
            return
        body = render_c_action_body(ops, self.l.model.defines, self.l.cls, self.l.macro)
        self.put(d, "{")
        for text in body.splitlines()[2:-1]:
            self.put(d, self.vars(text))
        self.put(d, "}")

    def run(self, d, s, group):
        for ops in self.groups[s.path, group]:
            self.block(d, ops)

    def during(self, d, s, region=None):
        if self.l.aspects and region is not None:
            self.put(d, "if (!visited) {")
            self.put(d + 1, "visited = 1;")
            for parent in self.shared:
                self.run(d + 1, parent, "aspect_before")
            self.put(d, "}")
        parent = self.l.root if region is None else region
        self.run(d, parent, "aspect_before")
        self.run(d, s, "during")
        self.run(d, parent, "aspect_after")

    def test(self, t):
        tests = []
        if t.event is not None:
            tests.append(
                "@P@event_active(fcx,&fcx->ctx,%d)" % self.l.plan.event_id(t.event)
            )
        if t.guard is not None:
            tests.append(self.vars(guard_body(self.l, t.guard)))
        if t.to_state in self.gates:
            tests.append(self.vars(self.gates[t.to_state][0]))
        return " && ".join("(" + expr + ")" for expr in tests) or "1"

    def main_move(self, d, s, t):
        if s is not self.l.root:
            self.run(d, s, "exit")
        self.block(d, t.effects)
        target = self.l.root.substates[t.to_state]
        if target.is_pseudo:
            target = self.l.states[self.gates[target.name][1]]
        self.run(d, target, "enter")
        self.put(d, "fcx->ctx.main.size=2;")
        self.put(d, "fcx->ctx.main.frames[0].mode=@MM@_K_ACTIVE;")
        self.put(d, f"fcx->ctx.main.frames[1].state={self.l.ids[target.path]};")
        self.put(d, "fcx->ctx.main.frames[1].mode=@MM@_K_ACTIVE;")
        self.put(d, "fcx->ctx.main.frames[1].plain_before_pending=0;")
        if self.modes and target.regions:
            self.put(d, f"entering=1; goto group_{self.l.ids[target.path]};")
        elif target is self.owner:
            self.put(d, "entering=1; goto group;")
        else:
            self.during(d, target)
            self.accept(d)

    def trial(self, d, s, t, i):
        self.put(d, "if (remaining == 1) {")

        load, restore = undo(self, s, t)
        for line in load:
            self.put(d + 1, line)
        from .region_exit import emit

        emit(self, d + 1)
        self.run(d + 1, s, "exit")
        self.block(d + 1, t.effects)
        for more in self.owner.transitions_from:
            self.put(d + 1, "if (" + self.test(more) + ") {")
            self.main_move(d + 2, self.owner, more)
            self.put(d + 1, "}")
        for line in restore:
            self.put(d + 1, line)
        self.put(d, "} else {")
        self.run(d + 1, s, "exit")
        self.block(d + 1, t.effects)
        self.put(
            d + 1,
            "--remaining; slot->size=0; slot->region_mode=@MM@_K_POST_CHILD_EXIT;",
        )
        self.put(d + 1, f"goto finished_{i};")
        self.put(d, "}")

    def row(self, i, r, s):
        ls = s.transitions_from if s else r.init_transitions
        for t in ls:
            self.put(2, "if (" + self.test(t) + ") {")
            if t.to_state is EXIT_STATE:
                self.trial(3, s, t, i)
            else:
                if s:
                    self.run(3, s, "exit")
                self.block(3, t.effects)
                target = r.substates[t.to_state]
                self.run(3, target, "enter")
                self.during(3, target, r)
                if not s:
                    self.put(3, "slot->size=1; slot->region_mode=@MM@_K_ACTIVE;")
                    self.put(
                        3,
                        "slot->frames[0].mode=@MM@_K_ACTIVE; slot->frames[0].plain_before_pending=0;",
                    )
                if s is not target:
                    self.put(3, f"slot->frames[0].state={self.l.ids[target.path]};")
                self.put(3, f"goto finished_{i};")
            self.put(2, "}")
        if s:
            self.during(2, s, r)
            self.put(2, f"goto finished_{i};")
        else:
            self.put(2, "goto rejected;" if self.guarded else "return 0;")

    def compile(self, events):
        if self.modes:
            from .owner_modes import compile_modes

            return compile_modes(self)
        machine_layout = self.l
        self.put(
            0,
            """static int @P@run_cycle(@T@Priv *fcx)
{
    @M@ *machine = @P@pub(fcx);
    @T@RegionStack *slot;
    int entering=0;
    int source=fcx->ctx.main.frames[fcx->ctx.main.size-1].state;""",
        )
        if machine_layout.aspects:
            self.put(1, "int visited=0;")
        if self.done:
            self.put(1, "int remaining=0;")
        if self.guarded:
            self.put(1, f"int may_reject = source != {self.owner_id};")
            self.put(
                1,
                "if (!may_reject) { int r; for (r=0; r<@NR@; ++r) if (@P@region_pending(&fcx->ctx,r)) { may_reject=1; break; } }",
            )
            self.put(1, "if (may_reject) fcx->snapshot = fcx->ctx;")
        self.put(1, "(void)machine;")
        self.put(1, "switch (source) {")
        self.put(1, "case @ROOT_ID@:")
        self.main_move(2, machine_layout.root, machine_layout.root.init_transitions[0])
        for s in machine_layout.root.substates.values():
            self.put(1, "case %d:" % machine_layout.ids[s.path])
            if s is self.owner:
                self.put(2, "goto group;")
                continue
            for t in s.transitions_from:
                self.put(2, "if (" + self.test(t) + ") {")
                self.main_move(3, s, t)
                self.put(2, "}")
            if s.is_pseudo:
                self.put(2, "fcx->delta=1; return 1;")
            else:
                self.during(2, s)
                self.accept(2)
        self.put(1, "default: return 0;")
        self.put(1, "}")
        self.put(0, "group:")
        self.put(1, "fcx->ctx.main.frames[1].mode=@MM@_K_ACTIVE;")
        if self.done:
            self.put(
                1,
                "if (entering) remaining=@NR@; else { int r; for(r=0;r<@NR@;++r) remaining+=fcx->ctx.regions[r].region_mode!=@MM@_K_POST_CHILD_EXIT; }",
            )
        regions = RegionRows(self.output)
        for i, r in enumerate(machine_layout.plan.regions):
            self.put(1, f"slot = &fcx->ctx.regions[{i}];")
            self.put(
                1,
                f"if (!entering && slot->region_mode == @MM@_K_POST_CHILD_EXIT) goto finished_{i};",
            )
            self.put(
                1, "switch (entering || !slot->size ? -1 : slot->frames[0].state) {"
            )
            self.put(1, "case -1:")
            self.row(i, r, None)
            for s in r.substates.values():
                self.put(1, f"case {machine_layout.ids[s.path]}:")
                self.row(i, r, s)
            self.put(1, "default: return 0;")
            self.put(1, "}")
            self.put(0, f"finished_{i}:;")
            regions.finish()
        if machine_layout.aspects:
            self.put(1, "if (visited) {")
            for s in reversed(self.shared):
                self.run(2, s, "aspect_after")
            self.put(1, "}")
        # A root whose only child is the group has no direct jump to the epilogue.
        if self.uses_epilogue:
            self.put(0, "accepted:")
        self.put(1, "fcx->started=1; return 1;")
        if self.guarded:
            self.put(0, "rejected:")
            self.put(1, "if (!may_reject) return 0;")
            self.put(1, "fcx->ctx=fcx->snapshot;")
            self.put(
                1,
                f"if (source == @ROOT_ID@ || source == {self.owner_id}) {{ fcx->delta=1; return 1; }}",
            )
            for s in machine_layout.root.substates.values():
                if s is self.owner:
                    continue
                self.put(1, "if (source==%d) {" % machine_layout.ids[s.path])
                self.during(2, s)
                self.put(1, "}")
            self.put(1, "return 1;")
        self.put(0, "}")
        from .event_regions import plan_scan

        scan = (
            plan_scan(machine_layout, events)
            if not self.guarded and not self.done
            else None
        )
        share = len(machine_layout.plan.regions) > 16 or scan is not None
        body, count = factor(regions, machine_layout, share=share, scan=scan)
        require(len(body) < 350000 and count, "no useful repeated branches")
        features = ["specialized_transition_rows"]
        if self.done:
            features.append("last_exit_undo")
        if self.guarded:
            features.append("entry_undo")
        code = helpers(machine_layout, False, False) + body
        details = dict(
            features=features,
            poll_probe="parent" if self.parent_probe else "",
            snapshot=self.guarded,
            slots=0,
            single_scope=True,
            factored=count,
            undo_fields=self.peak_undo,
            direct_chars=len(body),
        )
        if regions.scan:
            code = regions.scan.helper() + code
            details["region_scan"] = regions.scan.metadata()
        return machine_layout.fill(code), details

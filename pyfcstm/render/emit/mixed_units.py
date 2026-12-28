"""Lower independent local hierarchies with observable calls and guarded leaves.

Outgoing rows retain the original order of guards, hooks and during actions. Poll results are cached before any visible hook is replayed.
"""

import re
from collections import defaultdict

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import render_c_action_body

from .bounded import helpers
from .classify import FIELD, may_fail
from .indexed import guard_body
from .layout import require
from .ordered import shared_actions
from .uniform import RegionRows, factor


class Groups:
    step_calls = None

    def __init__(self, machine_layout, poll):
        self.l = machine_layout
        self.poll = poll
        self.out = []
        self.count = 0
        self.keys = set()
        self.fallible = False
        owners = [s for s in machine_layout.states if s.regions]
        require(
            len(owners) == 1 and owners[0].parent is machine_layout.root,
            "indirect region owner",
        )
        self.owner = owner = owners[0]
        require(
            1 <= len(machine_layout.plan.regions) <= 140
            and len(machine_layout.states) < 2800
            and len(machine_layout.ordered) < 3600,
            "mixed unit budget",
        )
        self.join = None
        if machine_layout.native_proof and owner.transitions_from:
            from .region_exit import Join

            require(len(machine_layout.root.init_transitions) == 1, "conditional root")
            self.join = Join(self)
        else:
            require(
                not owner.transitions_from
                and all(
                    s.is_stoppable or s is owner
                    for s in machine_layout.root.substates.values()
                ),
                "main termination",
            )
        require(
            len(machine_layout.root.init_transitions) == 1
            and machine_layout.root.init_transitions[0].guard is None
            and machine_layout.root.init_transitions[0].event is None,
            "waiting root",
        )
        require(
            all(len(s.transitions_from) <= 12 for s in machine_layout.states),
            "wide group",
        )
        self.sids = {
            id(t): k for k, (s, initial, t) in enumerate(machine_layout.ordered)
        }
        self.stages = defaultdict(list)
        for s, stage, item in iter_action_items(machine_layout.model):
            require(
                (
                    s is owner
                    and (
                        stage in ("enter", "aspect_before", "aspect_after")
                        or (self.join and stage == "exit")
                    )
                )
                or (
                    s.path in machine_layout.ids
                    and s.is_stoppable
                    and stage in ("enter", "exit", "during")
                )
                or (
                    machine_layout.native_proof
                    and s is not machine_layout.root
                    and s is not owner
                    and s.path in machine_layout.ids
                    and not s.is_pseudo
                    and stage in ("enter", "exit")
                ),
                "compound stage",
            )
            a = _resolve(item)
            self.stages[s.path, stage].append(item)
            if not a.is_abstract and a.operations:
                self.operations(a.operations, s.is_stoppable and stage == "during")
        self.mutable = 0
        self.needs_value = False
        self.gates = False
        self.nested = False
        self.combo = False
        for source, initial, t in machine_layout.ordered:
            if t.event is not None:
                require(
                    not initial
                    and (source.is_stoppable or (self.join and source is owner))
                    and not isinstance(t.guard, Boolean),
                    "nonlocal poll",
                )
            if t.guard is not None:
                guard_body(machine_layout, t.guard)
            if t.effects:
                self.operations(t.effects, False)
            if source is machine_layout.root and not initial:
                continue
            if source is machine_layout.root or source.parent is machine_layout.root:
                require(t.to_state is not EXIT_STATE, "main completion")
        self.region_states = []
        for r in machine_layout.plan.regions:
            require(
                len(r.init_transitions) == 1
                and r.init_transitions[0].guard is None
                and r.init_transitions[0].to_state is not EXIT_STATE,
                "pending region",
            )
            states = []
            for s in r.substates.values():
                states.append(s)
                if s.is_pseudo:
                    self.combo = True
                    require(1 <= len(s.transitions_from) <= 4, "empty pseudo")
                    for t in s.transitions_from:
                        require(
                            t.to_state is not EXIT_STATE
                            and r.substates[t.to_state].is_stoppable,
                            "deep pseudo chain",
                        )
                elif not s.is_stoppable:
                    self.nested = True
                    require(
                        len(s.init_transitions) == 1
                        and all(q.is_stoppable for q in s.substates.values()),
                        "deep group",
                    )
                    require(
                        s.init_transitions[0].to_state is not EXIT_STATE,
                        "initial completion",
                    )
                    states += list(s.substates.values())
                for t in s.transitions_from:
                    require(
                        t.to_state is not EXIT_STATE or (self.join and s.is_stoppable),
                        "region termination",
                    )
            for src in [r] + states:
                for t in list(src.init_transitions) + (
                    list(src.transitions_from) if src is not r else []
                ):
                    actual, init, _ = machine_layout.ordered[self.sids[id(t)]]
                    target = self.target(actual, init, t)
                    if self.join and t.to_state is EXIT_STATE:
                        continue
                    if actual is r:
                        require(target.is_stoppable, "indirect region init")
                    if not init and not actual.is_stoppable:
                        require(target.is_stoppable, "long continuation")
                    if target.is_stoppable:
                        continue
                    require(actual.is_stoppable and not init, "transient source")
                    for u in self.follow(actual, t):
                        if u.guard is not None:
                            if FIELD.search(guard_body(machine_layout, u.guard)):
                                require(
                                    machine_layout.native_proof
                                    and t.to_state is EXIT_STATE,
                                    "mutable continuation guard",
                                )
                                self.needs_value = True
                            if not target.is_stoppable:
                                self.gates = True
            self.region_states.append(states)
        self.wait = bool(self.join and self.join.gates) or any(
            (
                s.is_pseudo
                or (not s.is_stoppable and s.init_transitions[0].guard is not None)
            )
            for states in self.region_states
            for s in states
        )
        require(
            self.join
            or self.nested
            or self.combo
            or self.fallible
            or (poll and machine_layout.plan.hooks and machine_layout.plan.events)
            or self.stages[owner.path, "enter"],
            "no mixed behavior",
        )
        require(
            6 * len(machine_layout.plan.regions) + 16
            < min(1000, machine_layout.plan.arena_capacity),
            "shared traversal budget",
        )
        from .live_stages import Commit

        self.writer = Commit(self)
        self.replay = bool(
            poll and machine_layout.plan.events and machine_layout.plan.hooks
        )
        self.safety = self.wait or self.fallible or self.replay

    def operations(self, ops, permitted):
        machine_layout = self.l
        text = render_c_action_body(
            ops, machine_layout.model.defines, machine_layout.cls, machine_layout.macro
        )
        if not may_fail(text):
            return
        require(permitted, "exception before stable position")
        read = re.escape(machine_layout.cls) + r"_get_(?:input|param)_\w+\(machine\)"
        if machine_layout.native_proof:
            read = "(?:" + read + r"|\(\(\(" + read + r"\) \+ \([0-9]{1,6}\)\)\))"
        rx = (
            r"(?m)^([ ]+)if \(\(("
            + read
            + r")\) == 0\) \{\n\1    #ifdef PYFCSTM_EXPRESSION_ERROR\n\1    PYFCSTM_EXPRESSION_ERROR\(machine, MODULO_BY_ZERO\);\n\1    #endif\n\1    [^\n]+\n\1    return "
            + machine_layout.macro
            + r"_FAILURE;\n\1\}"
        )

        def keep(m):
            # Moving an addition out of its branch can overflow on a skipped
            # arm. Compare the read with -offset without any runtime addition.
            shifted = re.fullmatch(r"\(\(\(([^ ]+)\) \+ \(([0-9]{1,6})\)\)\)", m[2])
            if shifted:
                self.keys.add(shifted[1] + " == -" + shifted[2])
            elif "+" in m[2]:
                self.keys.add("1")
            else:
                self.keys.add(m[2] + " == 0")
            return ""

        require(
            not may_fail(re.sub(rx, keep, text)) and len(self.keys) <= 6,
            "unproved arithmetic failure",
        )
        self.fallible = True

    @staticmethod
    def target(s, initial, t):
        if t.to_state is EXIT_STATE:
            return s.parent
        return (s if initial else s.parent).substates[t.to_state]

    def follow(self, src, t):
        target = self.target(src, False, t)
        if t.to_state is EXIT_STATE or target.is_pseudo:
            return target.transitions_from
        return target.init_transitions

    def emit(self, d, text):
        self.out.append("    " * d + text)

    def predicate(self, t):
        factors = []
        if t.event is not None:
            factors.append(
                "@P@event_active(fcx,&fcx->ctx,%d)" % self.l.plan.event_id(t.event)
            )
        if t.guard is not None:
            factors.append(
                FIELD.sub(
                    lambda m: "fcx->ctx.vars." + m[1], guard_body(self.l, t.guard)
                )
            )
        return " && ".join("(" + z + ")" for z in factors) or "1"

    def execute(self, d, i, t):
        tid = self.sids[id(t)]
        kind = "initial" if self.l.ordered[tid][1] else "transition"
        argument = tid if self.step_calls is None else self.step_calls.record(i, tid)
        self.emit(
            d, f"if (@P@execute_{kind}(fcx,&fcx->ctx,{i},{argument}) < 0) return 0;"
        )

    def choose(self, i, r, s, d, seq):
        self.count += 1
        if self.join and seq and seq[0].to_state is EXIT_STATE:
            require(len(seq) == 1, "unexpected completion suffix")
            self.join.exit(i, r, s, d, seq[0])
            return
        if self.writer:
            self.writer.apply(self, r, s, d, seq)
            self.emit(d, f"goto finished_{i};")
            return
        for t in seq:
            self.execute(d, i, t)
        if not seq:
            self.emit(
                d,
                "if (@P@run_leaf_during(fcx,&fcx->ctx,%d) < 0) return 0;"
                % self.l.ids[s.path],
            )
        self.emit(d, "slot->frames[slot->size-1].mode = @MM@_K_ACTIVE;")
        self.emit(d, f"goto finished_{i};")

    def row(self, i, r, s):
        if self.needs_value:
            from .projected_exit import local_row

            return local_row(self, i, r, s)
        initial = s is r or not (s.is_stoppable or s.is_pseudo)
        for t in s.init_transitions if initial else s.transitions_from:
            self.emit(2, "if (" + self.predicate(t) + ") {")
            if (self.join and t.to_state is EXIT_STATE) or self.target(
                s, initial, t
            ).is_stoppable:
                self.choose(i, r, s, 3, [t])
            else:
                for u in self.follow(s, t):
                    self.emit(3, "if (" + self.predicate(u) + ") {")
                    self.choose(i, r, s, 4, [t, u])
                    self.emit(3, "}")
            self.emit(2, "}")
        if s is not r and s.is_stoppable:
            self.choose(i, r, s, 2, [])
        self.emit(2, "return -1;")

    def compile(self):
        machine_layout = self.l
        if self.join:
            self.join.start()
        self.emit(
            0,
            """static int @P@advance_local(@T@Priv *fcx)
{
    @M@ *machine = @P@pub(fcx);
    @T@RegionStack *slot;"""
            + ("\n    int remaining=-1, handoff=0;" if self.join else "")
            + """
    (void)machine;
    fcx->ctx.before_done[0] = 0;
    switch (fcx->ctx.main.frames[fcx->ctx.main.size-1].state) {""",
        )
        for s in [machine_layout.root] + list(machine_layout.root.substates.values()):
            self.emit(1, "case %d:" % machine_layout.ids[s.path])
            if s is self.owner:
                self.emit(2, "goto group;")
                continue
            for t in (
                s.init_transitions if s is machine_layout.root else s.transitions_from
            ):
                self.emit(2, "if (" + self.predicate(t) + ") {")
                self.execute(3, -1, t)
                if t.to_state == self.owner.name:
                    self.emit(3, "goto group;")
                else:
                    self.emit(
                        3, "fcx->ctx.main.frames[1].mode = @MM@_K_ACTIVE; return 1;"
                    )
                self.emit(2, "}")
            if s is machine_layout.root or s.is_pseudo:
                self.emit(2, "return -1;")
            else:
                self.emit(
                    2,
                    "return @P@run_action(fcx,&fcx->ctx,@P@states[%d].during) == 0;"
                    % machine_layout.ids[s.path],
                )
        self.emit(1, "default: return 0;")
        self.emit(1, "}")
        self.emit(0, "group:")
        self.emit(1, "fcx->ctx.main.frames[1].mode = @MM@_K_ACTIVE;")
        self.emit(1, "fcx->ctx.main.frames[1].plain_before_pending = 0;")
        regions = RegionRows(self.out)
        for i, r in enumerate(machine_layout.plan.regions):
            self.emit(1, f"slot = &fcx->ctx.regions[{i}];")
            self.emit(
                1,
                f"if (slot->region_mode == @MM@_K_POST_CHILD_EXIT) goto finished_{i};",
            )
            self.emit(
                1, "switch (!slot->size ? -1 : slot->frames[slot->size-1].state) {"
            )
            self.emit(1, "case -1:")
            self.row(i, r, r)
            for s in self.region_states[i]:
                self.emit(1, f"case {machine_layout.ids[s.path]}:")
                self.row(i, r, s)
            self.emit(1, "default: return 0;")
            self.emit(1, "}")
            self.emit(0, f"finished_{i}:;")
            regions.finish()
        if self.join:
            self.join.end()
        self.emit(1, "return @P@flush_after(fcx,&fcx->ctx,-1) == 0;")
        self.emit(0, "}")
        body, count = factor(regions, machine_layout)
        require(len(body) < 500000, "mixed unit source budget")
        aspects = None
        if machine_layout.aspects:
            aspects = shared_actions(
                machine_layout.ids[self.owner.path],
                top_level=len(machine_layout.root.substates) > 1,
            )
            require(
                self.join
                or len(machine_layout.root.substates) == 1
                or all(
                    not self.stages[s.path, "during"]
                    and not self.stages[s.path, "enter"]
                    for s in machine_layout.root.substates.values()
                    if s is not self.owner
                ),
                "main during with shared aspect",
            )
        base = helpers(machine_layout, True, False, aspects=aspects)
        prep = " || ".join(sorted(self.keys)) or "0"
        if self.replay:
            prep = "fcx->hooks != NULL || (" + prep + ")"
        wrapper = cycle_wrapper(machine_layout, prep, self.safety, self.wait)
        detail = dict(
            paths=self.count,
            slots=0,
            snapshot=self.safety,
            single_scope=True,
            features=["ordered_local_rows"],
            poll_probe="projected" if self.join and self.join.calls else "",
            factored=count,
            poll_barrier=self.replay,
            restored_wait=self.wait,
            fallible_during=self.fallible,
            direct_chars=len(body),
        )
        if self.wait:
            detail["guard_restart"] = True
        if self.join:
            detail["ordered_join"] = len(self.join.finish)
        if self.mutable:
            detail["projected_guards"] = self.mutable
        if self.fallible:
            detail["preflight"] = sorted(self.keys)
        return machine_layout.fill(base + body + "\n" + wrapper), detail


_DIRECT = """static int @P@run_cycle(@T@Priv *fcx)
{
    int result;
@RESUME@    fcx->hooks_live = 1;
    result = @P@advance_local(fcx);
    fcx->hooks_live = 0;
@COMMIT@
    return result == 1;
}"""
_WRAP = """static int @P@run_cycle(@T@Priv *fcx)
{
    @M@ *machine = @P@pub(fcx);
    int plan = @PREP@;
    int result;
    (void)machine;
@CHECK@
    if (plan) {
        fcx->snapshot = fcx->ctx;
        fcx->hooks_live = 0;
        result = @P@advance_local(fcx);
        if (result != 1) {
            fcx->ctx = fcx->snapshot;
            if (result < 0) { fcx->delta = 1; return 1; }
            return 0;
        }
        if (!@HOOKS@ || !fcx->hooks) { @RESET@fcx->started = 1; return 1; }
        fcx->ctx = fcx->snapshot;
    }
    fcx->hooks_live = 1;
    result = @P@advance_local(fcx);
    fcx->hooks_live = 0;
    if (result != 1) return 0;
    @RESET@fcx->started = 1;
    return 1;
}"""


def cycle_wrapper(layout, condition, snapshot, waiting, *, checked_resume=False):
    """Emit one commit path for both forms of parameterized hot start.

    The recovery flag stays set on Delta or failure. Clear it only when a
    restored branch can commit, including a successful pass without hooks.
    """
    if not snapshot:
        resume = ""
        commit = "    if (result == 1) fcx->started = 1;"
        if checked_resume:
            resume = "    if (fcx->ctx.after_pending[0] && !@P@resume_allowed(fcx)) { fcx->delta = 1; return 1; }\n"
            commit = """    if (result == 1) { fcx->ctx.after_pending[0] = 0; fcx->started = 1; }
    if (result < 0) { fcx->delta = 1; return 1; }"""
        return _DIRECT.replace("@RESUME@", resume).replace("@COMMIT@", commit)
    return (
        _WRAP.replace("@PREP@", condition)
        .replace(
            "@CHECK@",
            "    plan = plan || fcx->ctx.after_pending[0];" if waiting else "",
        )
        .replace("@RESET@", "fcx->ctx.after_pending[0] = 0; " if waiting else "")
        .replace("@HOOKS@", str(int(bool(layout.plan.hooks))))
    )


def lower(machine_layout, poll):
    return Groups(machine_layout, poll).compile()

"""Test parent events and resolve joins after the final region exits."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import render_c_action_body

from .classify import FIELD
from .indexed import guard_body
from .layout import require
from .owner_modes import gates


def accept(machine_layout, poll, parent_probes):
    if not (poll and machine_layout.plan.events):
        return
    require(not machine_layout.plan.hooks, "callbacks inside parent search")
    for s, initial, t in machine_layout.ordered:
        if t.event is None:
            continue
        require(
            not initial and not isinstance(t.guard, Boolean),
            "initial poll or dropped guard",
        )
        if s.is_stoppable:
            continue
        require(
            parent_probes and s.regions and s.parent is machine_layout.root,
            "nonlocal poll",
        )
    owners = [
        s
        for s in machine_layout.states
        if s.regions and any(t.event is not None for t in s.transitions_from)
    ]
    if not owners:
        return
    require(len(machine_layout.plan.var_names) <= 12, "trial variable copy budget")
    exits = {
        s.path
        for s, stage, fn in iter_action_items(machine_layout.model)
        if stage == "exit" and _resolve(fn).operations
    }
    for owner in owners:
        needed = {
            machine_layout.plan.event_id(t.event)
            for t in owner.transitions_from
            if t.event is not None
        }
        for r in owner.regions.values():
            for child in r.substates.values():
                for edge in child.transitions_from:
                    if edge.to_state is not EXIT_STATE:
                        continue
                    # If this exit can change variables, only already cached
                    # parent events can be inspected without a second snapshot.
                    if edge.effects or child.path in exits:
                        require(
                            edge.event is not None
                            and needed == {machine_layout.plan.event_id(edge.event)},
                            "parent poll observes trial writes",
                        )


def emit(comp, d):
    if not comp.poll:
        return
    machine_layout = comp.l
    for t in reversed(comp.owner.transitions_from):
        if t.event is not None:
            comp.parent_probe = True
            comp.emit(
                d, "@P@probe_parent(fcx, %d);" % machine_layout.plan.event_id(t.event)
            )


class Join:
    def __init__(self, c):
        self.c = c
        self.gates = gates(c.l)
        self.calls = (
            list(
                reversed(
                    [
                        c.l.plan.event_id(t.event)
                        for t in c.owner.transitions_from
                        if t.event is not None
                    ]
                )
            )
            if c.poll
            else []
        )
        require(len(c.l.plan.var_names) <= 16, "large projected variable record")
        for t in c.owner.transitions_from:
            require(
                t.to_state is not EXIT_STATE and t.to_state != c.owner.name,
                "cyclic or terminal owner",
            )
        self.finish = []

    def cases(self):
        c = self.c
        paths = []
        for t in c.owner.transitions_from:
            target = c.l.root.substates[t.to_state]
            paths.append(
                [t] if target.is_stoppable else [t, target.transitions_from[0]]
            )
        return paths

    def start(self):
        c = self.c
        require(not c.nested and not c.fallible, "non-flat group completion")
        c.emit(
            0,
            """static int @P@continuation(@T@Priv *fcx, const @M@Vars *values)
{
    @M@ *machine = @P@pub(fcx);
    (void)machine; (void)values;""",
        )
        for event in self.calls:
            c.emit(1, "@P@probe_projected(fcx, values, %d);" % event)
        for j, path in enumerate(self.cases(), 1):
            test = []
            for t in path:
                if t.event is not None:
                    test.append(
                        "@P@event_active(fcx,&fcx->ctx,%d)" % c.l.plan.event_id(t.event)
                    )
                if t.guard is not None:
                    test.append(
                        FIELD.sub(lambda m: "values->" + m[1], guard_body(c.l, t.guard))
                    )
            c.emit(
                1,
                "if ("
                + (" && ".join("(" + z + ")" for z in test) or "1")
                + ") return %d;" % j,
            )
            self.finish.append(path)
        c.emit(1, "return 0;")
        c.emit(0, "}")
        c.emit(
            0,
            """static int @P@live_regions(const @T@Ctx *ctx)
{
    int i, count=0;
    for (i=0; i<@NR@; ++i) count += ctx->regions[i].region_mode != @MM@_K_POST_CHILD_EXIT;
    return count;
}""",
        )

    def exit(self, i, r, s, d, t):
        c = self.c
        require(s.is_stoppable and s.parent is r, "indirect completion")
        c.emit(d, "if (remaining < 0) remaining = @P@live_regions(&fcx->ctx);")
        c.emit(d, "if (remaining == 1) {")
        c.emit(d + 1, "@M@Vars projected = fcx->ctx.vars;")
        blocks = [
            _resolve(a).operations
            for a in c.stages[s.path, "exit"]
            if not _resolve(a).is_abstract
        ] + [t.effects]
        for ops in blocks:
            if not ops:
                continue
            c.emit(d + 1, "{")
            code = render_c_action_body(ops, c.l.model.defines, c.l.cls, c.l.macro)
            for line in code.splitlines()[2:-1]:
                c.emit(d + 2, FIELD.sub(lambda m: "projected." + m[1], line))
            c.emit(d + 1, "}")
        c.emit(d + 1, "handoff = @P@continuation(fcx,&projected);")
        c.emit(d, "}")
        c.emit(d, "if (remaining > 1 || handoff) {")
        c.writer.stage(d + 1, s, "exit")
        c.writer.block(d + 1, t.effects)
        c.emit(d + 1, "slot->size = 0; slot->region_mode = @MM@_K_POST_CHILD_EXIT;")
        c.emit(d + 1, "--remaining;")
        c.emit(d + 1, f"goto finished_{i};")
        c.emit(d, "}")

    def end(self):
        c = self.c
        c.emit(1, "if (!remaining) {")
        c.emit(2, "fcx->ctx.main.frames[1].mode = @MM@_K_POST_CHILD_EXIT;")
        c.emit(2, "switch (handoff) {")
        for j, path in enumerate(self.finish, 1):
            c.emit(2, f"case {j}:")
            for t in path:
                c.execute(3, -1, t)
            c.emit(3, "break;")
        c.emit(2, "default: return 0;")
        c.emit(2, "}")
        c.emit(2, "fcx->ctx.main.frames[1].mode = @MM@_K_ACTIVE;")
        c.emit(1, "}")

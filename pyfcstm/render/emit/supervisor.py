"""Compile ordered completion of a single supervisor with observable leaf actions.

The last live exit is conditional on finding an owner continuation. Evaluate
parent event checks in the same order and with the same projected variable
values as the reference search. Earlier exits cannot make a join fail. A
restored configuration may contain an arbitrary mixture of Done and Pending.
"""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _resolve
from pyfcstm.render.c_runtime import render_c_action_body

from .action_fields import FIELD
from .indexed import guard_body, require
from .transient_gate import gates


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

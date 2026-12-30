"""Test parent events and resolve joins after the final region exits."""

from pyfcstm.render.c_kernel import _resolve
from pyfcstm.render.c_runtime import render_c_action_body

from ...analysis.classify import FIELD, guard_body
from ...analysis.layout import require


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
    """Emit the handoff for a previously validated exit path."""

    def __init__(self, compiler, path):
        self.c = compiler
        self.path = path
        self.finish = []

    def start(self):
        c = self.c
        require(
            not c.graph.nested and not c.graph.fallible, "non-flat group completion"
        )
        c.emit(
            0,
            """static int @P@continuation(@T@Priv *fcx, const @M@Vars *values)
{
    @M@ *machine = @P@pub(fcx);
    (void)machine; (void)values;""",
        )
        for event in self.path.calls:
            c.emit(1, "@P@probe_projected(fcx, values, %d);" % event)
        for j, path in enumerate(self.path.cases(), 1):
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
            for a in c.graph.stages[s.path, "exit"]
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

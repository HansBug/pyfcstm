"""Keep the exit projection proportional to the actual continuation read-set."""

from pyfcstm.model.expr import Integer
from pyfcstm.model.model import Operation
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.utils import to_c_identifier

from .action_fields import FIELD
from .indexed import guard_body
from .layout import Unsupported
from .mixed_units import Groups


def scalar_fields(em, routes):
    # Providers can inspect any projected member and compare the pointer. Only
    # use a scalar projection when there is no observable parent callback.
    if em.poll and any(t.event is not None for t in em.owner.transitions_from):
        return None
    reads = {
        name
        for path in routes
        for t in path
        if t.guard is not None
        for name in FIELD.findall(guard_body(em.l, t.guard))
    }
    fields = {
        to_c_identifier(k): v.type for k, v in em.l.model.persistent_variables.items()
    }
    from pyfcstm.dsl import EXIT_STATE

    if len(reads) > 8 or any(fields.get(k) != "int" for k in reads):
        return None
    for r in em.owner.regions.values():
        for s in r.substates.values():
            for t in s.transitions_from:
                if t.to_state is not EXIT_STATE:
                    continue
                for block in em.transition_blocks(t):
                    for op in block:
                        if (
                            not isinstance(op, Operation)
                            or not isinstance(op.expr, Integer)
                            or not 0 <= op.expr.value <= 2147483647
                        ):
                            return None
    return {k: "value_" + str(i) for i, k in enumerate(sorted(reads))}


def emit_last(em, d, t):
    if em.fields is None:
        em.needs_view = True
        workspace = "exit_view" if em.compact else "arena[0].ctx.vars"
        em.emit(d, f"@M@Vars *view = &fcx->{workspace};")
        em.emit(d, "*view = fcx->ctx.vars;")
        em.project(d, em.transition_blocks(t), "view->")
        args = ",view"
    else:
        assigned = {
            to_c_identifier(op.var_name): str(op.expr.value)
            for block in em.transition_blocks(t)
            for op in block
        }
        args = "".join("," + assigned.get(k, "fcx->ctx.vars." + k) for k in em.fields)
        em.scalar_exits += 1
    em.emit(d, f"handoff = @P@continuation_{em.oid}(fcx{args});")


def incident_conditions(em):
    # Reuse the checked input-divisor detector. If it cannot prove the order,
    # run the checked pass only for that class of operations.
    em.keys = set()
    for s, stage, item in iter_action_items(em.l.model):
        ops = _resolve(item).operations
        if not em.raises(ops):
            continue
        try:
            Groups.operations(em, ops, True)
        except Unsupported:
            # A cast or a variable divisor depending on a prior store must run in order.
            return "1"
    return " || ".join(sorted(em.keys)) or ("1" if em.fallible else "0")


def pure_start(em):
    """Check restored transient targets using inputs alone, before any stores."""
    if em.poll or em.fallible or not em.wait or em.links:
        return ""
    machine_layout = em.l
    entries = {}
    for owner in em.owners:
        rows = {}
        for r in owner.regions.values():
            for s in r.substates.values():
                if not s.is_pseudo:
                    continue
                t = s.transitions_from[0]
                if t.guard is None:
                    continue
                condition = guard_body(machine_layout, t.guard)
                if FIELD.search(condition) or t.event is not None:
                    return ""
                rows.setdefault(condition, []).append(machine_layout.ids[s.path])
        ids = [em.indices[r.path] for r in owner.regions.values()]
        if ids != list(range(ids[0], ids[-1] + 1)):
            return ""
        if rows:
            entries[machine_layout.ids[owner.path]] = (ids, rows)
    if not entries:
        return ""
    lines = [
        "static int @P@resume_allowed(@T@Priv *fcx)",
        "{",
        "    @M@ *machine = @P@pub(fcx);",
        "    int i; (void)machine;",
        "    switch (fcx->ctx.main.frames[fcx->ctx.main.size-1].state) {",
    ]
    for oid, (ids, rows) in entries.items():
        lines += [
            "    case %d:" % oid,
            "        for (i=%d; i<%d; ++i) {" % (ids[0], ids[-1] + 1),
            "            const @T@RegionStack *slot = &fcx->ctx.regions[i];",
            "            if (!slot->size) continue;",
            "            switch (slot->frames[slot->size-1].state) {",
        ]
        for guard, labels in rows.items():
            lines.extend("            case %d:" % sid for sid in labels)
            lines += [
                "                if (!(" + guard + ")) return 0;",
                "                break;",
            ]
        lines += [
            "            default: break;",
            "            }",
            "        }",
            "        break;",
        ]
    lines += ["    default: break;", "    }", "    return 1;", "}"]
    body = "\n".join(lines)
    return body if len(body) < 54000 else ""

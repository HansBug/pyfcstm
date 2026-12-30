"""Project a branch result for its exit and completion tests."""

import re

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model.expr import Integer
from pyfcstm.model.model import Operation
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import render_c_action_body
from pyfcstm.utils import to_c_identifier

from ...analysis.classify import FIELD, check_divisors, guard_body, may_fail
from ...analysis.layout import Unsupported, require
from ..columns.uniform import VALID


def projected(c, src, t, u, d):
    if u.guard is None or not FIELD.search(guard_body(c.l, u.guard)):
        return c.predicate(u)
    require(
        t.to_state is EXIT_STATE and src.is_stoppable and u.event is None,
        "dependent group entry",
    )
    machine_layout = c.l
    # At a local child exit only the child exit block and the edge effects
    # precede the continuation test. The parent exit remains a commit action.
    blocks = [
        _resolve(item).operations
        for item in c.graph.stages[src.path, "exit"]
        if not _resolve(item).is_abstract
    ] + [t.effects]
    lines = []
    written = []
    for ops in blocks:
        if not ops:
            continue
        code = render_c_action_body(
            ops, machine_layout.model.defines, machine_layout.cls, machine_layout.macro
        )
        require(not may_fail(code), "fallible prefix")
        for line in VALID.sub("", code).splitlines()[2:-1]:
            if not line.strip():
                continue
            assignment = re.fullmatch(r"\s*scope->(\w+) = (.+);", line)
            require(assignment is not None, "non-scalar prefix")
            if assignment[1] not in written:
                written.append(assignment[1])
            lines.append(line.strip())
    if not lines:
        return c.predicate(u)
    types = {
        to_c_identifier(k): ("@M@Int" if v.type == "int" else "double")
        for k, v in machine_layout.model.persistent_variables.items()
    }
    require(
        len(written) <= 8 and len(lines) <= 20 and all(k in types for k in written),
        "prefix size or type",
    )

    def local(key):
        return "projected_" + str(written.index(key))

    def access(m):
        return "fcx->ctx.vars." + m[1]

    for k in written:
        c.emit(d, types[k] + " " + local(k) + " = fcx->ctx.vars." + k + ";")
    for line in lines:
        c.emit(d, FIELD.sub(access, line))
    guard = FIELD.sub(access, guard_body(machine_layout, u.guard))
    c.emit(d, "int permitted = !!(" + guard + ");")
    for k in written:
        c.emit(d, "fcx->ctx.vars." + k + " = " + local(k) + ";")
    guard = "permitted"
    return guard


def local_row(c, i, r, s):
    initial = s is r or not (s.is_stoppable or s.is_pseudo)
    for t in s.init_transitions if initial else s.transitions_from:
        c.emit(2, "if (" + c.predicate(t) + ") {")
        if c.graph.target(s, initial, t).is_stoppable:
            c.choose(i, r, s, 3, [t])
        else:
            for u in c.graph.follow(s, t):
                c.emit(3, "{")
                expr = projected(c, s, t, u, 4)
                c.emit(4, "if (" + expr + ") {")
                c.choose(i, r, s, 5, [t, u])
                c.emit(4, "}")
                c.emit(3, "}")
        c.emit(2, "}")
    if s is not r and s.is_stoppable:
        c.choose(i, r, s, 2, [])
    c.emit(2, "return -1;")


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
                for block in em.graph.transition_blocks(t):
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
        workspace = "exit_view" if em.graph.compact else "arena[0].ctx.vars"
        em.emit(d, f"@M@Vars *view = &fcx->{workspace};")
        em.emit(d, "*view = fcx->ctx.vars;")
        em.project(d, em.graph.transition_blocks(t), "view->")
        args = ",view"
    else:
        assigned = {
            to_c_identifier(op.var_name): str(op.expr.value)
            for block in em.graph.transition_blocks(t)
            for op in block
        }
        args = "".join("," + assigned.get(k, "fcx->ctx.vars." + k) for k in em.fields)
    em.emit(d, f"handoff = @P@continuation_{em.oid}(fcx{args});")


def incident_conditions(em):
    # Reuse the checked input-divisor detector. If it cannot prove the order,
    # run the checked pass only for that class of operations.
    em.keys = set()
    for s, stage, item in iter_action_items(em.l.model):
        ops = _resolve(item).operations
        if not em.graph.raises(ops):
            continue
        try:
            em.fallible |= check_divisors(em.l, ops, True, em.keys)
        except Unsupported:
            # A cast or a variable divisor depending on a prior store must run in order.
            return "1"
    return " || ".join(sorted(em.keys)) or ("1" if em.fallible else "0")


def pure_start(em):
    """Check restored transient targets using inputs alone, before any stores."""
    if em.poll or em.fallible or not em.graph.wait or em.graph.links:
        return ""
    machine_layout = em.l
    entries = {}
    for owner in em.graph.owners:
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
        ids = [em.graph.indices[r.path] for r in owner.regions.values()]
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

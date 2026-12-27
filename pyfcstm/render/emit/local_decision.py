"""Compute a post-exit predicate without emitting any externally visible stage."""

import re

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _resolve
from pyfcstm.render.c_runtime import render_c_action_body
from pyfcstm.utils import to_c_identifier

from .action_fields import FIELD, may_fail
from .indexed import guard_body, require
from .uniform import VALID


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
        for item in c.stages[src.path, "exit"]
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
    c.mutable += 1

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
        if c.target(s, initial, t).is_stoppable:
            c.choose(i, r, s, 3, [t])
        else:
            for u in c.follow(s, t):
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

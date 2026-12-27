"""Index a wide set of composite entries when each requires an immutable input key."""

from dataclasses import dataclass

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.model.model import Operation
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import readonly_value_identifier

from .classify import can_raise
from .dense import table_integer


@dataclass
class Index:
    source: int
    key: str
    first: int
    targets: list


def find(machine_layout):
    item = regular(machine_layout)
    if item:
        return item
    from .entry_intervals import build

    return build(machine_layout)


def regular(machine_layout):
    if (
        machine_layout.aspects
        or machine_layout.plan.regions
        or machine_layout.plan.events
        or machine_layout.plan.hooks
        or not machine_layout.within_limits
    ):
        return None
    candidates = [
        s
        for s in machine_layout.states
        if s.is_stoppable and len(s.transitions_from) >= 6
    ]
    if len(candidates) != 1:
        return None
    src = candidates[0]
    if can_raise(machine_layout):
        return None
    endpoints = []
    keys = []
    signature = None
    actions = list(iter_action_items(machine_layout.model))
    for t in src.transitions_from:
        if t.to_state is EXIT_STATE or t.guard is not None:
            return None
        dest = src.parent.substates[t.to_state]
        if dest.is_pseudo or dest.is_stoppable or len(dest.init_transitions) != 1:
            return None
        initial = dest.init_transitions[0]
        g = initial.guard
        if (
            initial.to_state is EXIT_STATE
            or not dest.substates[initial.to_state].is_stoppable
        ):
            return None
        if not isinstance(g, BinaryOp) or g.op != "==" or not isinstance(g.y, Variable):
            return None
        x = g.x
        mod = None
        if (
            isinstance(x, BinaryOp)
            and x.op == "%"
            and isinstance(x.y, Integer)
            and 0 < x.y.value < 2147483647
        ):
            mod = x.y.value
            x = x.x
        if (
            not isinstance(x, Variable)
            or x.name not in machine_layout.model.inputs
            or machine_layout.model.inputs[x.name].type != "int"
        ):
            return None
        if (
            g.y.name not in machine_layout.model.persistent_variables
            or machine_layout.model.persistent_variables[g.y.name].type != "int"
        ):
            return None
        if signature is None:
            signature = x.name, mod
        if signature != (x.name, mod):
            return None
        value = None
        ops = list(t.effects)
        for state, stage, item in actions:
            if state is dest and stage == "enter":
                ops.extend(_resolve(item).operations)
        for op in ops:
            if not isinstance(op, Operation):
                return None
            if op.var_name == g.y.name:
                value = op.expr.value if isinstance(op.expr, Integer) else None
        if value is None or not 0 <= value <= 2147483647:
            return None
        endpoints.append(dest)
        keys.append(value)
    if keys != list(range(keys[0], keys[0] + len(keys))):
        return None
    expr = "@M@_get_input_" + readonly_value_identifier(signature[0]) + "(machine)"
    if signature[1]:
        expr = "@P@floormod_i64(" + expr + ", " + str(signature[1]) + ")"
    return Index(machine_layout.ids[src.path], expr, keys[0], endpoints)


def prune(machine_layout, body, index):
    if index is None:
        return body
    from .entry_intervals import Partition
    from .entry_intervals import prune as narrow

    if isinstance(index, Partition):
        return narrow(body, index)
    n = len(index.targets)
    word = table_integer((index.first, index.first + n - 1))
    key = index.key.replace("(machine)", "(@P@pub(m))")
    pre = """    int end = info->outgoing_count;
    i = 0;
    if (s == %d) {
        @M@Int key = %s;
        if (key < %d || key > %d) end = 0;
        else { i = (%s)key - %d; end = i + 1; }
    }
    for (; i < end; ++i) {""" % (
        index.source,
        key,
        index.first,
        index.first + n - 1,
        word,
        index.first,
    )
    return body.replace("    for (i = 0; i < info->outgoing_count; ++i) {", pre)

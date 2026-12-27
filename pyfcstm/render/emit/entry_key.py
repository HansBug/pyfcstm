"""Index a wide set of composite entries when each requires an immutable input key."""

from dataclasses import dataclass
from typing import Optional

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.model.model import Operation
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import readonly_value_identifier

from .classify import can_raise


@dataclass(frozen=True)
class InputKey:
    """An integer sample, optionally reduced modulo a positive constant.

    Share the proof between targets. In particular, a negative sample needs
    floor division in C to select the same bucket as the Python expression.
    """

    name: str
    modulus: Optional[int] = None

    @classmethod
    def parse(cls, machine_layout, expr):
        modulus = None
        if (
            isinstance(expr, BinaryOp)
            and expr.op == "%"
            and isinstance(expr.y, Integer)
            and 0 < expr.y.value < 2147483647
        ):
            modulus = expr.y.value
            expr = expr.x
        if not isinstance(expr, Variable):
            return None
        item = machine_layout.model.inputs.get(expr.name)
        if item is None or item.type != "int":
            return None
        return cls(expr.name, modulus)

    def c_expression(self, receiver="machine"):
        name = readonly_value_identifier(self.name)
        value = f"@M@_get_input_{name}({receiver})"
        if self.modulus is None:
            return value
        return f"@P@floormod_i64({value}, {self.modulus})"

    def python_expression(self):
        value = f"self.get_input_{self.name}()"
        if self.modulus is None:
            return value
        return f"({value} % {self.modulus})"


@dataclass(frozen=True)
class Index:
    """Exactly one contiguous run of keys, in original transition order."""

    source: int
    key: InputKey
    first: int
    count: int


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
        key = InputKey.parse(machine_layout, g.x)
        if key is None:
            return None
        if (
            g.y.name not in machine_layout.model.persistent_variables
            or machine_layout.model.persistent_variables[g.y.name].type != "int"
        ):
            return None
        if signature is None:
            signature = key
        if signature != key:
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
        keys.append(value)
    if keys != list(range(keys[0], keys[0] + len(keys))):
        return None
    return Index(machine_layout.ids[src.path], signature, keys[0], len(keys))

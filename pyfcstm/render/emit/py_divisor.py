"""Permit ordered conditional modulo with a checked path on any zero denominator."""

from pyfcstm.model.expr import BinaryOp, Boolean, Integer, Variable
from pyfcstm.model.model import IfBlock, Operation
from pyfcstm.render.c_kernel import _resolve, iter_action_items

from .classify import region_owner
from .indexed import require
from .layout import Unsupported


def divisor(machine_layout, x):
    shift = 0
    if isinstance(x, BinaryOp) and x.op == "+" and isinstance(x.y, Integer):
        shift = x.y.value
        x = x.x
    require(isinstance(x, Variable) and x.name.isidentifier(), "nontrivial divisor")
    kind = (
        "input"
        if x.name in machine_layout.model.inputs
        else "param"
        if x.name in machine_layout.model.parameters
        else None
    )
    require(
        kind and machine_layout.model.defines[x.name].type == "int",
        "mutable or floating divisor",
    )
    return f"self.get_{kind}_{x.name}() == {-shift}"


def predicates(machine_layout, mixed=False):
    if (
        not machine_layout.plan.regions
        or (
            not mixed
            and (machine_layout.plan.events or region_owner(machine_layout) is None)
        )
        or len(machine_layout.ordered) >= 2600
    ):
        return ()
    checks = set()

    def walk(x):
        if x is None or isinstance(x, (Integer, Variable, Boolean)):
            return
        require(isinstance(x, BinaryOp), "non-binary expression")
        if x.op == "%" and not (isinstance(x.y, Integer) and x.y.value > 0):
            checks.add(divisor(machine_layout, x.y))
        walk(x.x)
        walk(x.y)

    def visit(seq):
        for op in seq:
            if isinstance(op, IfBlock):
                for branch in op.branches:
                    walk(branch.condition)
                    visit(branch.statements)
            else:
                require(isinstance(op, Operation), "operation type")
                walk(op.expr)

    try:
        for s, init, t in machine_layout.ordered:
            walk(t.guard)
            visit(t.effects)
        for s, g, a in iter_action_items(machine_layout.model):
            require(
                mixed or (s.is_stoppable and g in ("enter", "exit", "during")),
                "owner operation",
            )
            if not _resolve(a).is_abstract:
                visit(_resolve(a).operations)
    except Unsupported:
        # Dynamic arithmetic without a read-only preflight stays on the checked path.
        return ()
    return tuple(sorted(checks)) if len(checks) <= 12 else ()

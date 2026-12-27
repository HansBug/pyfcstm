"""Remove repeated normalization only on proven integer operations over a working map."""

from pyfcstm.model import Boolean, Operation
from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.model.model import IfBlock
from pyfcstm.render.c_kernel import _resolve, iter_action_items


def all_integer(machine_layout, allow_callbacks=False):
    def valid(node, condition):
        if isinstance(node, (Integer, Variable)):
            return (
                not isinstance(node, Variable)
                or node.name in machine_layout.model.defines
            )
        if isinstance(node, Boolean):
            return condition
        if not isinstance(node, BinaryOp):
            return False
        if node.op in ("&&", "||"):
            return condition and valid(node.x, True) and valid(node.y, True)
        if node.op in ("==", "!=", ">=", "<=", ">", "<"):
            return condition and valid(node.x, False) and valid(node.y, False)
        if node.op == "%":
            return (
                (
                    (isinstance(node.y, Integer) and node.y.value > 0)
                    or bool(getattr(machine_layout, "mod_guard", ()))
                )
                and valid(node.x, False)
                and valid(node.y, False)
            )
        return (
            node.op in ("+", "-", "*", "&", "|", "^")
            and valid(node.x, False)
            and valid(node.y, False)
        )

    def block(ops):
        for op in ops:
            if isinstance(op, IfBlock):
                for branch in op.branches:
                    if (
                        branch.condition is not None
                        and not valid(branch.condition, True)
                    ) or not block(branch.statements):
                        return False
            elif (
                not isinstance(op, Operation)
                or op.var_name not in machine_layout.model.persistent_variables
                or not valid(op.expr, False)
            ):
                return False
        return True

    return (
        (allow_callbacks or not machine_layout.plan.hooks)
        and all(v.type == "int" for v in machine_layout.model.defines.values())
        and all(block(t.effects) for _, _, t in machine_layout.ordered)
        and all(
            _resolve(item).is_abstract or block(_resolve(item).operations)
            for s, g, item in iter_action_items(machine_layout.model)
        )
    )

"""Build checked Python predicates and preconditions for sampled divisors."""

from pyfcstm.model.expr import BinaryOp, Boolean, Integer, Variable
from pyfcstm.model.model import IfBlock, Operation
from pyfcstm.render.c_kernel import _resolve, iter_action_items

from ..analysis.classify import region_owner
from ..analysis.layout import Unsupported, require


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


def _split(expression):
    """Keep all brackets, operands and evaluation order intact.

    Expressions here contain only generated names, numeric literals and
    quoted DSL identifiers. In particular an identifier has no whitespace
    or parentheses. A ternary must stay within the original parentheses.
    """
    level = 0
    parts = []
    start = 0
    for i, char in enumerate(expression):
        if char in "([{":
            level += 1
        elif char in ")]}":
            level -= 1
        elif char == " " and level == 0:
            if expression.startswith(" if ", i):
                return [expression]
            if expression.startswith((" and ", " or "), i):
                parts.append(expression[start:i])
                start = i + 1
    parts.append(expression[start:])
    return parts


def _lines(expression, indent, outer_indent):
    pad = " " * indent
    if len(expression) + indent + outer_indent <= 88:
        yield pad + expression
        return
    for term in _split(expression):
        if len(term) + indent + outer_indent > 88:
            prefix, bracket, group = term.partition("(")
            if (
                bracket
                and prefix in ("", "not ", "or ", "and ", "and not ", "or not ")
                and term.endswith(")")
                and len(_split(group[:-1])) > 1
            ):
                yield pad + prefix + "("
                yield from _lines(group[:-1], indent + 4, outer_indent)
                yield pad + ")"
                continue
            if term.endswith((" in events", " in d_events")):
                path, name = term.rsplit(" in ", 1)
                yield pad + path
                yield pad + "in " + name
                continue
        yield pad + term


def guard_lambda(expression):
    prefix = "            lambda scope=scope: "
    if len(expression) <= 51 or " if " in expression:
        return prefix + expression + ","
    return "\n".join([prefix + "(", *_lines(expression, 16, 4), "            ),"])


def if_statement(expression, indent, outer_indent=0):
    pad = " " * indent
    if len(expression) + indent + outer_indent + 4 <= 88:
        return pad + "if " + expression + ":"
    parts = _split(expression)
    if (
        len(parts) == 2
        and parts[1].startswith(("and (", "or ("))
        and parts[1].endswith(")")
    ):
        prefix, _, group = parts[1].partition("(")
        opening = pad + "if " + parts[0] + " " + prefix + "("
        if len(opening) + outer_indent <= 88:
            return "\n".join(
                [opening, *_lines(group[:-1], indent + 4, outer_indent), pad + "):"]
            )
    return "\n".join(
        [pad + "if (", *_lines(expression, indent + 4, outer_indent), pad + "):"]
    )

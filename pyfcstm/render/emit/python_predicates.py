"""Break a single Python condition at its top-level short-circuit operators."""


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


def emit_guard(factors):
    """Test the event first and short-circuit conjunctions in declaration order."""
    condition = " and ".join(factors)
    return (
        if_statement(condition, 8) + "\n            return True\n        return False"
    )

"""Keep exactly one outer pair on generated equality conditions in C and C++."""

import re

CONDITION = re.compile(
    r'(?m)^([ \t]*(?:\} )?(?:else )?if\s*\()(\([^\n;{}"\']*==[^\n;{}"\']*\))(\)\s*\{?)'
)


def outer(expr):
    if not (expr.startswith("(") and expr.endswith(")")):
        return False
    level = 0
    for c in expr[:-1]:
        level += (c == "(") - (c == ")")
        if level <= 0:
            return False
    return level == 1


def simplify(src):
    def unwrap(m):
        expr = m[2]
        while outer(expr):
            expr = expr[1:-1].strip()
        return m[1] + expr + m[3]

    return CONDITION.sub(unwrap, src)

"""Emit exact modulo diagnostics with a constant format and a numbered lane."""

import re


def compressed(messages):
    if len(messages) == 1:
        return (
            "    (void)index;\n    @P@set_error(machine, " + next(iter(messages)) + ");"
        )
    text = list(messages)
    groups = [
        re.fullmatch(
            r"""("operation assignment to '[A-Za-z_][A-Za-z_0-9]*?)([0-9]+)(' evaluation failed: integer modulo by zero")""",
            msg,
        )
        for msg in text
    ]
    if not all(groups):
        return None
    first = groups[0]
    start = int(first[2])
    if start + len(groups) > 1000000000 or any(
        value != first[1] + str(i + start) + first[3] for i, value in enumerate(text)
    ):
        return None
    return f"    @P@set_error(machine, {first[1]}%d{first[3]}, index + {start});"

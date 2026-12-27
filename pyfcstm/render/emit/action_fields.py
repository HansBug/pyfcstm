"""Recognize variable accesses and fallible statements in individual C action bodies."""

import re

FIELD = re.compile(r"\bscope->([A-Za-z_0-9]+)")
ASSIGN = re.compile(r"\bscope->([A-Za-z_0-9]+) = (?!=)")


def may_fail(body):
    # Literal shifts in range and positive decimal divisors cannot trigger
    # the renderer's checks. Leave those checks intact in the emitted C.
    body = re.sub(
        r"(?m)^([ ]+)if \(\((?:[0-9]|[1-5][0-9]|6[0-3])\) < 0\) \{\n(?:\1    [^\n]*\n)+\1\}$",
        "",
        body,
    )
    body = re.sub(
        r"(?m)^([ ]+)if \(\([1-9][0-9]{0,7}\) == 0\) \{\n(?:\1    [^\n]*\n)+\1\}$",
        "",
        body,
    )
    return "_FAILURE;" in body

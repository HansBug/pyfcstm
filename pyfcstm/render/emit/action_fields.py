"""Recognize variable accesses and fallible statements in individual C action bodies."""

import re

FIELD = re.compile(r"\bscope->([A-Za-z_0-9]+)")
ASSIGN = re.compile(r"\bscope->([A-Za-z_0-9]+) = (?!=)")


def may_fail(body):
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
    # The renderer guards even a literal divisor. Keep the guard in C, but it
    # cannot throw for a positive decimal literal of this size.
    body = re.sub(
        r"(?m)^    if \(\([1-9][0-9]{0,7}\) == 0\) \{\n(?:        [^\n]*\n)+    \}$",
        "",
        body,
    )
    return "_FAILURE;" in body

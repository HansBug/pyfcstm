"""Recognise generated floor-modulo helper calls with a positive power-of-two divisor."""

import re


def masks(src, machine_layout):
    call = machine_layout.fill("@P@floormod_i64(")
    count = 0

    def line(text):
        nonlocal count
        # We inspect only whole argument lists in code, never diagnostic strings or comments.
        if (
            call not in text
            or '"' in text
            or "/*" in text
            or "//" in text
            or text.lstrip().startswith("#")
        ):
            return text
        starts = [m.start() for m in re.finditer(re.escape(call), text)]
        for begin in reversed(starts):
            argument = begin + len(call)
            level = 0
            comma = None
            for pos in range(argument, len(text)):
                c = text[pos]
                if c == "(":
                    level += 1
                if c == ")":
                    if level == 0:
                        break
                    level -= 1
                if c == "," and level == 0:
                    comma = pos
            else:
                continue
            if comma is None:
                continue
            literal = text[comma + 1 : pos].strip()
            if not re.fullmatch("[1-9][0-9]{0,8}", literal):
                continue
            value = int(literal)
            if value & (value - 1):
                continue
            dividend = text[argument:comma]
            item = f"((PYFCSTM_GENERATED_INT64)((PYFCSTM_GENERATED_UINT64)({dividend}) & {value - 1}ul))"
            text = text[:begin] + item + text[pos + 1 :]
            count += 1
        return text

    text = "".join(line(text) for text in src.splitlines(keepends=True))
    return text, count

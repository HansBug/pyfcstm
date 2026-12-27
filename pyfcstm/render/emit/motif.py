"""Compact periodic data in generated controllers, with a bounded integer quotient."""

from functools import lru_cache

from .dense import data_column


@lru_cache(maxsize=512)
def multiplier(width, count):
    # Check every possible index. The range is the length of a static array,
    # and the generated multiplication cannot overflow a 32-bit unsigned long.
    if width & (width - 1) == 0:
        return None
    for bit in range(max(2, count.bit_length()), 31):
        scale = ((1 << bit) + width - 1) // width
        if scale * count > 4294967295:
            return None
        if all(((i * scale) >> bit) == i // width for i in range(count)):
            return scale, bit
    return None


def quotient(width, count, index):
    pair = multiplier(width, count)
    if pair is None:
        return f"((int)({index})/{width})"
    scale, bits = pair
    return f"((int)(((unsigned long)({index})*{scale}ul)>>{bits}))"


def periodic(values, name, index, exception=False):
    original = data_column(values, name, index)
    n = len(values)
    if (
        not original[0]
        or n < 96
        or n > 20000
        or min(values) < 0
        or max(values) > 10000000
    ):
        return original
    for offset in [0, 1] if exception else [0]:
        series = values[offset:]
        for width in range(1, min(128, len(series) // 5) + 1):
            initial = series[:width]
            slopes = tuple(series[i + width] - v for i, v in enumerate(initial))
            if not exception and len(set(slopes)) > 1:
                continue
            if not all(
                v == initial[i % width] + (i // width) * slopes[i % width]
                for i, v in enumerate(series)
            ):
                continue
            local = f"({index}-{offset})" if offset else index
            q = quotient(width, len(series), local)
            rem = f"({local}-{q}*{width})"
            block, first = data_column(initial, name, rem)
            more, step = data_column(slopes, name + "_step", rem)
            result = first if step == "0" else f"({first}+{q}*({step}))"
            if offset:
                result = f"({index}==0 ? {values[0]} : {result})"
            return block + more, result
    return original


def repeats(fields):
    width = next((i for i, name in enumerate(fields) if name != fields[0]), 1)
    if width <= 1 or len(fields) % width:
        return 1
    return (
        width
        if all(name == fields[i // width * width] for i, name in enumerate(fields))
        else 1
    )

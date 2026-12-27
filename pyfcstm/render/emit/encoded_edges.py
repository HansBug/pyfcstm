"""Encode the target, action kind and row in one 32-bit argument at the caller.

Only lower direct generated calls with a constant or a proven affine row
number. Validate every array index and the reconstruction in the entire loop
domain. Any shape we cannot recognize keeps the original implementation.
"""

import re

from .rom_tables import ATTR, emit_column


def values(text, kind):
    pat = (
        r"(?m)^        static const (?:unsigned char|unsigned short|int) "
        + kind
        + r"\[\] = \{([0-9, ]+)\};\n"
    )
    found = list(re.finditer(pat, text))
    if len(found) != 1:
        return None, None
    return found[0][0], list(map(int, found[0][1].split(", ")))


def literal(arg, sequence, n):
    if re.fullmatch(r"\d+", arg):
        index = int(arg)
        if index < len(sequence):
            return str(sequence[index]) + "ul"
        return None
    linear = re.fullmatch(r"\((\d+) \+ \(\(int\)unit\) \* \((-?\d+)\)\)", arg)
    if not linear or not 2 <= n <= 512:
        return None
    indices = [int(linear[1]) + j * int(linear[2]) for j in range(n)]
    if min(indices) < 0 or max(indices) >= len(sequence):
        return None
    out = [sequence[x] for x in indices]
    start = out[0]
    step = out[1] - start
    if any(value != start + i * step for i, value in enumerate(out)):
        return None
    assert (n - 1) * abs(step) < 2**32
    if not step:
        return str(start) + "ul"
    sign = "+" if step > 0 else "-"
    return f"({start}ul {sign} (unsigned long)unit * {abs(step)}ul)"


def fuse(text, machine_layout, note, targets):
    if len(targets) < 320:
        return text
    p = machine_layout.values["P"]
    ty = machine_layout.values["T"]
    entry = p + "combined_effects"
    if entry + "(" not in text:
        return text
    begin = text.find(ATTR + "int " + entry + "(")
    if begin < 0:
        return text
    body = text[begin : text.index("\n}\n", begin) + 3]
    k, kind = values(body, "kind")
    r, rank = values(body, "rank")
    if not k or not r or len(kind) != len(targets) or len(rank) != len(targets):
        return text
    bits = max(kind).bit_length()
    shift = (max(targets) + 2).bit_length()
    if bits + shift + max(rank).bit_length() > 32 or max(targets) + 2 > 32767:
        return text
    packed = [
        (dst + 2) + ((a + (i << bits)) << shift)
        for dst, a, i in zip(targets, kind, rank)
    ]
    for val, dst, a, i in zip(packed, targets, kind, rank):
        assert 0 <= val < 2**32 and (val & ((1 << shift) - 1)) - 2 == dst
        assert ((val >> shift) & ((1 << bits) - 1)) == a and val >> (shift + bits) == i
    new = (
        body.replace(k, "").replace(r, "").replace("int index)", "unsigned long index)")
    )
    new = new.replace("((int)kind[index])", f"((int)(index & {(1 << bits) - 1}ul))")
    new = new.replace("((int)rank[index])", f"((int)(index >> {bits}))")
    if "kind[" in new or "rank[" in new or new.count("index") != 4:
        return text
    dtype = "signed char" if max(targets) <= 127 else "short"
    decl = emit_column(dtype, p + "targets", targets)
    if text.count(decl) != 1:
        return text
    candidate = text.replace(decl, "").replace(body, new)
    total = 0
    for key in ("initial", "transition"):
        name = p + "execute_" + key
        sig = (
            ATTR
            + "int "
            + name
            + "("
            + ty
            + "Priv *m, "
            + ty
            + "Ctx *c, int stack, int tid)\n{"
        )
        if sig not in candidate:
            sig = sig.replace(ATTR, "static ", 1)
        if candidate.count(sig) != 1:
            return text
        pos = candidate.index(sig)
        extent = candidate.index("\n}\n", pos) + 3
        old = candidate[pos:extent]
        if old.count(entry + "(m,c,tid)") != 1:
            return text
        current = old.replace(
            sig,
            sig.replace("int tid)", "unsigned long edge)")
            + f"\n    int target = (int)(edge & {(1 << shift) - 1}ul) - 2;",
        )
        current = current.replace(p + "targets[tid]", "target").replace(
            entry + "(m,c,tid)", entry + f"(m,c,edge >> {shift})"
        )
        if re.search(r"\btid\b", current):
            return text
        candidate = candidate.replace(old, current)
        call = re.compile(
            r"(?m)(if \("
            + name
            + r"\(fcx,(?:&fcx->ctx|destination),[^,\n]+,)([^,\n]+)(\) < 0\) return 0;)"
        )
        parts = []
        cursor = 0
        number = 0
        for match in call.finditer(candidate):
            arg = match[2]
            count = 1
            if "unit" in arg:
                opening = candidate.rfind("for (unit = 0; unit < ", 0, match.start())
                loop = re.match(
                    r"for \(unit = 0; unit < (\d+); \+\+unit\) \{",
                    candidate[opening : opening + 70],
                )
                sparse = candidate.rfind(
                    "for (; unit < stop; ++unit) {", 0, match.start()
                )
                if sparse > opening and note.get("region_scan"):
                    count = len(machine_layout.plan.regions)
                    opening = sparse
                    # A singleton uses its own contiguous slot, every other
                    # packet observes the same checked half-open range.
                    if "int stop = %d;" % count not in candidate[:opening]:
                        return text
                    prefix = candidate[opening : match.start()]
                    if (
                        "unit = " + p + "next_region(" not in prefix
                        or "if (unit >= stop) break;" not in prefix
                    ):
                        return text
                else:
                    if opening < 0 or not loop:
                        return text
                    count = int(loop[1])
                    prefix = candidate[opening : match.start()]
                if prefix.count("{") <= prefix.count("}"):
                    return text
            form = literal(arg, packed, count)
            if form is None:
                return text
            parts.append(candidate[cursor : match.start()] + match[1] + form + match[3])
            cursor = match.end()
            total += count
            number += 1
        if not number or candidate.count(name + "(") != number + 1:
            return text
        candidate = "".join(parts) + candidate[cursor:]
    if p + "targets[" in candidate:
        return text
    note["encoded_edges"] = dict(
        transitions=len(targets),
        verified_calls=total,
        kind_bits=bits,
        target_bits=shift,
    )
    return candidate

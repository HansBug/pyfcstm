"""Pack equivalent source blocks without changing the order of any choices."""

import re
from collections import defaultdict

from .dense import data_column
from .indexed import LITERAL
from .uniform import MEMBER, VALID, portable

LOCAL = re.compile(r"(?<!\.)\bfcx_v\d+\b")
ROW = re.compile(r"(?m)^    case (-?\d+):\n")


def normalize(raw):
    cleaned = VALID.sub("", raw)
    if any(z in cleaned for z in ('"', "#", "goto ", "case ", "/*", "//", "fcx_vars")):
        return None, None
    symbols = {}
    cleaned = LOCAL.sub(
        lambda m: "fcx_work_" + str(symbols.setdefault(m[0], len(symbols))), cleaned
    )
    return cleaned, LITERAL.sub("@NUM@", MEMBER.sub("@FIELD@", cleaned))


def packed_body(rows, machine_layout, expr):
    packed = portable(rows, machine_layout, 0)
    if not packed:
        return None
    lines = packed.splitlines()
    index = next(j for j, line in enumerate(lines) if "for (unit = 0;" in line)
    body = "\n".join(lines[index + 1 : -2])
    head = [
        "    {",
        "        int unit = (int)(" + expr + ");",
        "        (void)unit;",
        *lines[2:index],
    ]
    return "\n".join(head + [body, "    }"])


def emit_partition(chunks, machine_layout):
    keys = {}
    indices = []
    kinds = []
    buckets = defaultdict(list)
    for i, raw in enumerate(chunks):
        body, key = normalize(raw)
        if key is None:
            key = ("single", i)
        kinds.append(keys.setdefault(key, len(keys)))
        indices.append(len(buckets[key]))
        buckets[key].append((i, body, raw))
    if len(keys) > min(96, len(chunks) // 3):
        return None
    output = []
    folded = 0
    if len(set(kinds)) == 1:
        body = packed_body(
            [r[1] for r in list(buckets.values())[0]], machine_layout, "source"
        )
        return (body, len(chunks)) if body else None
    # Regular grids use arithmetic, mixed grids use compact readonly tables.
    period = next(
        (
            k
            for k in range(2, 33)
            if k < len(chunks) // 3
            and all(kind == i % k for i, kind in enumerate(kinds))
        ),
        None,
    )
    if period:
        kind = f"(source % {period})"
        index = f"(source / {period})"
    elif not machine_layout.plain_columns:
        from .motif import periodic

        prefix, kind = periodic(kinds, "row_kind", "source", True)
        other, index = periodic(indices, "row_index", "source", True)
        output.extend([prefix, other])
    else:
        prefix, kind = data_column(kinds, "row_kind", "source")
        other, index = data_column(indices, "row_index", "source")
        output.extend([prefix, other])
    output += ["        switch (" + kind + ") {"]
    for rank, bucket in enumerate(buckets.values()):
        output.append("        case %d:" % rank)
        if len(bucket) == 1:
            output.append(bucket[0][2])
            continue
        packed = packed_body([row[1] for row in bucket], machine_layout, index)
        if not packed:
            return None
        output.append(packed)
        folded += len(bucket)
    output.extend(["        default: return 0;", "        }"])
    if all(len(bucket) == 1 for bucket in buckets.values()):
        return None
    if "row_index[" in index and not any("row_index[" in x for x in output[2:]):
        output[1] = ""
    return "\n".join(output), folded


def partition(chunks, machine_layout):
    from copy import copy

    compact = emit_partition(chunks, machine_layout)
    if not compact or machine_layout.plain_columns or len(chunks) < 96:
        return compact
    menu = copy(machine_layout)
    menu.plain_columns = True
    fast = emit_partition(chunks, menu)
    if not fast or fast[0] == compact[0] or len(compact[0]) * 1.12 >= len(fast[0]):
        return compact
    body = (
        "#if (defined(__OPTIMIZE_SIZE__) || defined(PYFCSTM_COMPACT_DISPATCH)) && !defined(PYFCSTM_TABLE_DISPATCH)\n"
        + compact[0]
        + "\n#else\n"
        + fast[0]
        + "\n#endif\n"
    )
    if len(body) > 115000:
        return compact
    return body, compact[1]


def collapse(src, emitter):
    machine_layout = emitter.l
    if emitter.is_region or emitter.fallible or len(machine_layout.states) < 18:
        return src
    marker = "    switch (fcx->started ? fcx->ctx.main.frames[fcx->ctx.main.size - 1].state : -1) {"
    if marker not in src:
        return src
    first = src.index(marker)
    last = src.rindex("    default: return 0;")
    rows = ROW.split(src[first:last])
    if list(map(int, rows[1::2])) != list(range(-1, len(machine_layout.states))):
        return src
    chunks = rows[2::2]
    result = partition(chunks[1:], machine_layout)
    if not result:
        return src
    packed, n = result
    code = (
        """    if (!fcx->started) {
"""
        + chunks[0]
        + """    }
    {
        int source = fcx->ctx.main.frames[fcx->ctx.main.size-1].state;
        if ((unsigned)source >= %du) return 0;
"""
        % len(machine_layout.states)
        + packed
        + "\n    }\n}"
    )
    if len(code) >= 0.75 * (len(src) - first):
        return src
    emitter.packed_sources = n
    return src[:first] + code

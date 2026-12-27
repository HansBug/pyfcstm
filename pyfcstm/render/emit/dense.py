"""Share long action bodies, compress homogeneous stores and avoid hot-start scratch copies."""

import re
from itertools import groupby

NEVER = re.compile(
    r"(?m)^    if \(\([1-9][0-9]{0,7}\) == 0\) \{\n(?:        [^\n]*\n)+    \}\n"
)
CHECK = re.compile(
    r"(?m)^    if \(\(([A-Za-z0-9_]+_get_(?:input|param)_\w+\(machine\))\) == 0\) \{\n(?:        [^\n]*\n)+    \}\n"
)
FIELD = re.compile(r"\bscope->([A-Za-z_0-9]+)")
STORE = re.compile(r"^    scope->(\w+) = (.+);$")
SMALL = re.compile(r"\(([0-9]{1,7})\)")
INIT = re.compile(r"""(?m)^    if \(options != NULL && options->vars_present\.(\w+)\) \{
        scope->\1 = options->vars\.\1;
    \} else \{
        scope->\1 = ([0-9]{1,9});
    \}\n""")


def checked_prefix(text):
    """Move input-only checks ahead of straight-line stores with no other failures."""
    cleaned = NEVER.sub("", text + "\n")
    matches = list(CHECK.finditer(cleaned))
    operations = CHECK.sub("", cleaned)
    if len(matches) != 1 or not all(
        STORE.match(line) for line in operations.splitlines()
    ):
        return None
    if "_FAILURE;" in operations or "PYFCSTM_EXPRESSION_ERROR" in operations:
        return None
    return matches[0].group(0), operations.rstrip()


def table_integer(values):
    """Choose a C type that holds the entries and all differences within the column."""
    low, high = min(values), max(values)
    if low < -32767 or high > 32767 or high - low > 32767:
        return "PYFCSTM_GENERATED_TABLE_INT"
    return "int"


def data_column(values, name, index="i"):
    if len(set(values)) == 1:
        return "", str(values[0])
    word = table_integer(values)
    step = values[1] - values[0]
    if all(values[0] + step * i == v for i, v in enumerate(values)):
        return "", f"({values[0]} + (({word}){index}) * ({step}))"
    kind = (
        "unsigned char"
        if min(values) >= 0 and max(values) < 256
        else "unsigned short"
        if min(values) >= 0 and max(values) < 65536
        else word
    )
    return f"        static const {kind} {name}[] = {{" + ", ".join(
        map(str, values)
    ) + "};\n", f"(({word}){name}[{index}])"


def offsets(names, typ, label):
    return (
        f"        static const unsigned short {label}[] = {{"
        + ", ".join(f"offsetof({typ}, {k})" for k in names)
        + "};\n"
    )


def reset_table(src, machine_layout, ints):
    matches = list(INIT.finditer(src))
    if len(matches) < 16 or any(m[1] not in ints for m in matches):
        return src, 0
    if any(a.end() != b.start() for a, b in zip(matches, matches[1:])):
        return src, 0
    fields = [m[1] for m in matches]
    constants, expr = data_column([int(m[2]) for m in matches], "initial")
    block = (
        "    {\n"
        + offsets(fields, "@M@Vars", "at")
        + offsets(fields, "@M@VarsPresent", "present")
        + constants
        + """
        unsigned i;
        for (i = 0; i < sizeof(at)/sizeof(at[0]); ++i) {
            @M@Int *dest = (@M@Int *)(void *)((unsigned char *)scope + at[i]);
            if (options && *(const int *)(const void *)((const unsigned char *)&options->vars_present + present[i])) {
                *dest = *(const @M@Int *)(const void *)((const unsigned char *)&options->vars + at[i]);
            } else {
                *dest = @INITIAL@;
            }
        }
    }
""".replace("@INITIAL@", expr)
    )
    return src[: matches[0].start()] + machine_layout.fill(block) + src[
        matches[-1].end() :
    ], len(fields)


def simple_store(line, ints):
    store = STORE.match(line)
    if store and store[1] in ints and set(FIELD.findall(line)) == {store[1]}:
        param = FIELD.sub("(*slot)", line)
        return (
            SMALL.sub("(@INDEX@)", param),
            store[1],
            [int(x) for x in SMALL.findall(param)],
        )
    return None, None, None


def loop_body(text, machine_layout, ints, use_loops):
    def shaped(line):
        return simple_store(line, ints)[0] if "scope->" in line else None

    result = []
    folded = 0
    for shape, block in groupby(text.splitlines(), key=shaped):
        lines = list(block)
        if shape is None or len(lines) < 12:
            result.extend(lines)
            continue
        keys = [simple_store(line, ints) for line in lines]
        fields = [key[1] for key in keys]
        code = "    {\n" + offsets(fields, "@M@Vars", "at")
        for k, values in enumerate(zip(*(key[2] for key in keys))):
            data, expression = data_column(values, "constants" + str(k))
            code += data
            shape = shape.replace("@INDEX@", expression, 1)
        code += (
            """        unsigned i;
        for (i = 0; i < sizeof(at)/sizeof(at[0]); ++i) {
            @M@Int *slot = (@M@Int *)(void *)((unsigned char *)scope + at[i]);
"""
            + "        "
            + shape
            + """\n        }
    }"""
        )
        if not use_loops:
            result.append(
                "#if defined(__OPTIMIZE_SIZE__) || defined(PYFCSTM_DENSE_STORES)"
            )
        result.append(machine_layout.fill(code))
        if not use_loops:
            result.extend(["#else", *lines, "#endif"])
        folded += len(fields)
    return "\n".join(result) + "\n", folded

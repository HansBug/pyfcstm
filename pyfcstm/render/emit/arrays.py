"""Pack repeated constants, default values and independent stores into C tables."""

import re
from itertools import groupby

from pyfcstm.render.c_runtime import readonly_value_identifier
from pyfcstm.utils import to_c_identifier

NEVER = re.compile(
    r"(?m)^    if \(\([1-9][0-9]{0,7}\) == 0\) \{\n(?:        [^\n]*\n)+    \}\n"
)
FIELD = re.compile(r"\bscope->([A-Za-z_0-9]+)")
STORE = re.compile(r"^    scope->(\w+) = (.+);$")
SMALL = re.compile(r"\(([0-9]{1,7})\)")
INIT = re.compile(r"""(?m)^    if \(options != NULL && options->vars_present\.(\w+)\) \{
        scope->\1 = options->vars\.\1;
    \} else \{
        scope->\1 = ([0-9]{1,9});
    \}\n""")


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


RESET = re.compile(r"""(?m)^    if \(options != NULL && options->vars_present\.(\w+)\) \{
        scope->\1 = options->vars\.\1;
    \} else \{
        scope->\1 = ([-+]?[0-9]+\.[0-9]+(?:[eE][+-]?[0-9]+)?);
    \}\n""")


def group_entries(text, pattern, emitter, fields):
    blocks = []
    last = -1
    for m in pattern.finditer(text):
        if m[1] not in fields:
            continue
        if m.start() != last:
            blocks.append([])
        blocks[-1].append(m)
        last = m.end()
    count = 0
    for group in reversed(blocks):
        if len(group) < 8:
            continue
        names = [m[1] for m in group]
        if len(set(names)) != len(names):
            continue
        text = (
            text[: group[0].start()] + emitter(group, names) + text[group[-1].end() :]
        )
        count += len(group)
    return text, count


def reset(rows, names):
    values = [r[2] for r in rows]
    same = len(set(values)) == 1
    definition = (
        ""
        if same
        else "        static const double initial[] = {" + ", ".join(values) + "};\n"
    )
    code = (
        "    {\n"
        + offsets(names, "@M@Vars", "at")
        + offsets(names, "@M@VarsPresent", "present")
        + definition
    )
    return (
        code
        + """        typedef char offsets_fit[(sizeof(@M@Vars) < 65536u && sizeof(@M@VarsPresent) < 65536u) ? 1 : -1];
        unsigned i;
        (void)sizeof(offsets_fit);
        for (i = 0; i < sizeof(at)/sizeof(at[0]); ++i) {
            double *dest = (double *)(void *)((unsigned char *)scope + at[i]);
            if (options != NULL && *(const int *)(const void *)((const unsigned char *)&options->vars_present + present[i])) {
                *dest = *(const double *)(const void *)((const unsigned char *)&options->vars + at[i]);
            } else {
                *dest = @VALUE@;
            }
        }
    }
""".replace("@VALUE@", values[0] if same else "initial[i]")
    )


_STORE_LOCALS = re.compile(
    r"\b(?:i|slot|at|at_packed|constants\d+|read_(?:input|param)\d+)\b"
)


def offset(fields, ty, record, label):
    if len(set(fields)) != len(fields):
        return offsets(fields, record, label), label + "[i]"
    begin = f"offsetof({record}, {fields[0]})"
    # Check every address. Pointer arithmetic proceeds through the enclosing
    # record's unsigned-char representation, never through adjacent members.
    checks = [
        "offsetof(%s, %s) == %s + %d * sizeof(%s)" % (record, name, begin, i, ty)
        for i, name in enumerate(fields[1:], 1)
    ]
    definitions = (
        "        enum { "
        + label
        + "_packed =\n            "
        + " &&\n            ".join(checks)
        + " };\n"
        + offsets(fields, record, label)
    )
    expr = f"({label}_packed ? {begin} + i * sizeof({ty}) : {label}[i])"
    return definitions, expr


def layout_stores(text, machine_layout, integers):
    # A loop must not shadow a temporary declared by the action. A field
    # named i or slot is qualified by scope and cannot collide with a local.
    if _STORE_LOCALS.search(FIELD.sub("", text)):
        return text, 0
    reals = {
        to_c_identifier(k)
        for k, v in machine_layout.model.persistent_variables.items()
        if v.type == "float"
    }

    def shaped(line):
        if "scope->" not in line:
            return None
        x = simple_store(line, integers)
        if x[0]:
            return x[0], "@M@Int"
        m = STORE.match(line)
        if m and m[1] in reals and set(FIELD.findall(line)) == {m[1]}:
            return FIELD.sub("(*slot)", line), "double"
        return None

    items = []
    folded = 0
    for template, block in groupby(text.splitlines(), key=shaped):
        lines = list(block)
        if not template or len(lines) < 12:
            items.extend(lines)
            continue
        shape, ty = template
        fields = [STORE.match(line)[1] for line in lines]
        definitions, index = offset(fields, ty, "@M@Vars", "at")
        body = "    {\n" + definitions
        if ty != "double":
            keys = [simple_store(line, integers) for line in lines]
            for k, values in enumerate(zip(*(key[2] for key in keys))):
                data, expression = data_column(values, "constants" + str(k))
                body += data
                shape = shape.replace("@INDEX@", expression, 1)
        for group, kind in [
            (machine_layout.model.inputs, "input"),
            (machine_layout.model.parameters, "param"),
        ]:
            for j, (name, field) in enumerate(group.items()):
                fn = "%s_get_%s_%s(machine)" % (
                    machine_layout.cls,
                    kind,
                    readonly_value_identifier(name),
                )
                if fn in shape:
                    target = "read_" + kind + str(j)
                    body += (
                        "        const "
                        + ("@M@Int" if field.type == "int" else "double")
                        + " "
                        + target
                        + " = "
                        + fn
                        + ";\n"
                    )
                    shape = shape.replace(fn, target)
        body += """        unsigned i;
        for (i = 0; i < %du; ++i) {
            %s *slot = (%s *)(void *)((unsigned char *)scope + %s);
        %s
        }
    }""" % (len(fields), ty, ty, index, shape)
        if ty != "double" and (
            "@P@" in shape
            or "GENERATED_UINT64" in shape
            or "constants" in shape
            or " % " in shape
        ):
            items += [
                "#if defined(__OPTIMIZE_SIZE__) || defined(__ARM_ARCH) || (defined(__AVX2__) && defined(__OPTIMIZE__))",
                machine_layout.fill(body),
                "#else",
                *lines,
                "#endif",
            ]
        else:
            items.append(machine_layout.fill(body))
        folded += len(fields)
    return "\n".join(items) + "\n", folded


def plan_modulo(block, machine_layout, constants):
    """Record bounded divisors in this action or decision block."""
    prefix = machine_layout.fill("@P@floormod_i64(")

    def patch(line):
        if (
            prefix not in line
            or '"' in line
            or "/*" in line
            or "//" in line
            or line.lstrip().startswith("#")
        ):
            return line
        indices = [item.start() for item in re.finditer(re.escape(prefix), line)]
        for pos in reversed(indices):
            begin = pos + len(prefix)
            depth = 0
            comma = None
            for k in range(begin, len(line)):
                if line[k] == "(":
                    depth += 1
                if line[k] == ")":
                    if depth == 0:
                        break
                    depth -= 1
                if depth == 0 and line[k] == ",":
                    comma = k
            else:
                continue
            if comma is None:
                continue
            digits = line[comma + 1 : k].strip()
            if not re.fullmatch("[1-9][0-9]{0,6}", digits):
                continue
            if digits not in constants and len(constants) >= 12:
                continue
            constants.add(digits)
            line = (
                line[:pos]
                + machine_layout.fill("@P@mod_" + digits + "(")
                + line[begin:comma]
                + line[k:]
            )
        return line

    return "".join(patch(line) for line in block.splitlines(keepends=True))


def modulo_functions(machine_layout, constants):
    # Narrow the dividend only where the target has a full 32-bit unsigned
    # int. A negative input must keep the signed floor-modulo correction.
    piece = """#if (defined(__ARM_ARCH) || defined(__x86_64__) || defined(__aarch64__)) && defined(__SIZEOF_INT__) && __SIZEOF_INT__ == 4
    if ((PYFCSTM_GENERATED_UINT64)value <= 4294967295ul) {
        return (unsigned)value % (unsigned)@D@;
    }
#endif
    {
        @M@Int remainder = value % @D@;
        return remainder < 0 ? remainder + @D@ : remainder;
    }"""
    functions = ""
    for digits in sorted(constants):
        functions += machine_layout.fill(
            (
                """
static PYFCSTM_GENERATED_UNUSED @M@Int @P@mod_@D@(@M@Int value)
{
"""
                + piece
                + "\n}\n"
            ).replace("@D@", digits)
        )
    return functions

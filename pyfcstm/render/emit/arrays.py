"""Consecutive independent stores keep the public named fields and C99 alias rules."""

import re
from itertools import groupby

from pyfcstm.render.c_runtime import readonly_value_identifier
from pyfcstm.utils import to_c_identifier

from .dense import FIELD, STORE, data_column, offsets, simple_store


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
                "#if defined(__OPTIMIZE_SIZE__) || defined(__ARM_ARCH) || defined(PYFCSTM_LOOP_STORES) || (defined(__AVX2__) && defined(__OPTIMIZE__))",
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
    piece = """#if (defined(PYFCSTM_SMALL_READINGS) || defined(__ARM_ARCH)) && !defined(PYFCSTM_WIDE_MOD)
    if ((PYFCSTM_GENERATED_UINT64)value <= 4294967295ul) {
        return (unsigned)value % (unsigned)@D@;
    }
#endif
#if defined(PYFCSTM_POSITIVE_MOD)
    if (value >= 0) return (@M@Int)((PYFCSTM_GENERATED_UINT64)value % @D@u);
#endif
    {
        @M@Int remainder = value % @D@;
        return remainder < 0 ? remainder + @D@ : remainder;
    }"""
    piece = piece.replace(
        "(defined(PYFCSTM_SMALL_READINGS) || defined(__ARM_ARCH))",
        "(defined(PYFCSTM_SMALL_READINGS) || defined(__ARM_ARCH) || defined(__x86_64__) || defined(__aarch64__)) && defined(__SIZEOF_INT__) && __SIZEOF_INT__ == 4",
    )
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

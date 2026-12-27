"""Factor structurally identical region units by literal columns and typed field offsets."""

import re
from itertools import groupby

from pyfcstm.utils import to_c_identifier

from .dense import data_column, offsets
from .indexed import LITERAL

REAL = re.compile(
    r"(?<![.A-Za-z0-9_])(?:[0-9]+\.[0-9]+(?:[eE][+-]?[0-9]+)?)(?![.A-Za-z0-9_])"
)
VALID = re.compile(
    r"(?m)^([ ]+)if \(\([1-9][0-9]{0,7}\) == 0\) \{\n(?:\1    [^\n]*\n)+\1\}\n"
)
MEMBER = re.compile(r"fcx->ctx\.vars\.(\w+)")
CASE = re.compile(r"(?m)^    case (\d+):")
TEMP = re.compile(r"(?<!\.)\bfcx_v\d+\b")


def normal(machine_layout, i, raw):
    text = VALID.sub("", raw)
    if '"' in text or "#" in text:
        return None
    first = min(
        machine_layout.ids[s.path]
        for s in machine_layout.plan.regions[i].substates.values()
    )
    text = text.replace(f"goto finished_{i};", "continue;")
    text = text.replace(f"finished_{i}:;", "")
    text = text.replace(
        "slot->frames[0].state) {", f"(slot->frames[0].state - {first})) {{"
    )
    if not machine_layout.plain_columns:
        text = text.replace(
            "slot->frames[slot->size-1].state) {",
            f"(slot->frames[slot->size-1].state - {first})) {{",
        )
    text = CASE.sub(lambda m: f"    case {int(m[1]) - first}:", text)
    temps = {}
    text = TEMP.sub(
        lambda m: "fcx_temp_" + str(temps.setdefault(m[0], len(temps))), text
    )
    return text.rstrip()


def portable(columns, machine_layout, start):
    types = {
        to_c_identifier(n): ("@M@Int" if t.type == "int" else "double")
        for n, t in machine_layout.model.persistent_variables.items()
    }
    real_columns = []
    if not machine_layout.plain_columns:
        real_columns = list(zip(*(REAL.findall(text) for text in columns)))
        columns = [REAL.sub("@REAL@", text) for text in columns]
    chunks = [LITERAL.sub("@NUM@", MEMBER.sub("@FIELD@", text)) for text in columns]
    if len(set(chunks)) != 1:
        return None
    template = chunks[0]
    literals = zip(*[list(map(int, LITERAL.findall(text))) for text in columns])
    fields = zip(*[MEMBER.findall(text) for text in columns])
    definitions = []
    accesses = {}
    for j, values in enumerate(literals):
        if values not in accesses:
            from .motif import periodic

            generator = periodic if (not machine_layout.plain_columns) else data_column
            declaration, access = generator(values, "literal_" + str(j), "unit")
            if declaration:
                definitions.append(declaration)
            accesses[values] = access
        template = template.replace("@NUM@", accesses[values], 1)
    if real_columns:
        calibrations = {}
        for j, values in enumerate(real_columns):
            if values not in calibrations:
                if len(set(values)) == 1:
                    calibrations[values] = values[0]
                else:
                    name = "reading_" + str(j)
                    definitions.append(
                        "        static const double "
                        + name
                        + "[] = {"
                        + ", ".join(values)
                        + "};"
                    )
                    calibrations[values] = name + "[unit]"
            template = template.replace("@REAL@", calibrations[values], 1)
    if "@REAL@" in template:
        return None
    previous = {}
    for j, names in enumerate(fields):
        if len(set(names)) == 1:
            expr = "fcx->ctx.vars." + names[0]
        elif names in previous:
            expr = previous[names]
        else:
            if len(set(types.get(n) for n in names)) != 1 or names[0] not in types:
                return None
            if len(types) > 6000:
                return None
            label = "members_" + str(j)
            from .motif import quotient, repeats

            width = (
                repeats(names)
                if (not machine_layout.plain_columns) and len(names) >= 48
                else 1
            )
            definitions.append(offsets(names[::width], "@M@Vars", label))
            index = quotient(width, len(names), "unit") if width > 1 else "unit"
            expr = f"(*({types[names[0]]} *)(void *)((unsigned char *)&fcx->ctx.vars+{label}[{index}]))"
            previous[names] = expr
        template = template.replace("@FIELD@", expr, 1)
    if "@NUM@" in template or "@FIELD@" in template:
        raise ValueError("column shift")
    code = ["    {", "        int unit;"]
    if previous:
        code += [
            "        typedef char fields_fit[(sizeof(@M@Vars) < 65536u) ? 1 : -1];",
            "        (void)sizeof(fields_fit);",
        ]
    code.extend(x.strip("\n") for x in definitions)
    code += ["        for (unit = 0; unit < %d; ++unit) {" % len(columns)]
    code.extend("        " + row for row in template.splitlines())
    code += ["        }", "    }"]
    return "\n".join(code)


def factor(compiled, machine_layout, policy):
    marker = "    slot = &fcx->ctx.regions[0];"
    first = compiled.index(marker)
    begin = first
    groups = []
    for i in range(len(machine_layout.plan.regions)):
        label = f"finished_{i}:;"
        end = compiled.index(label, begin) + len(label)
        raw = compiled[begin:end].strip("\n")
        text = normal(machine_layout, i, raw)
        shape = (
            LITERAL.sub("@NUM@", MEMBER.sub("@FIELD@", text))
            if text is not None
            else None
        )
        if shape and (not machine_layout.plain_columns):
            shape = REAL.sub("@REAL@", shape)
        groups.append((i, raw, text, shape))
        begin = end
    woven = interleave(groups, machine_layout)
    if woven and len(woven) < 0.7 * (begin - first):
        return compiled[:first] + woven + compiled[begin:], len(groups)
    result = []
    count = 0
    for pattern, batch in groupby(groups, key=lambda p: p[3]):
        rows = list(batch)
        raw = "\n".join(t[1] for t in rows)
        compressed = None
        if pattern and len(rows) >= 4:
            compressed = portable([t[2] for t in rows], machine_layout, rows[0][0])
        if compressed is None:
            result.append(raw)
            continue
        count += len(rows)
        local = (
            policy in ("local_fields", "size")
            and len(raw) <= 96 * 1024
            and any(
                len(set(column)) == len(rows)
                for column in zip(*(MEMBER.findall(row[2]) for row in rows))
            )
        )
        if policy == "size" or local:
            # Default to the shared loop on microcontrollers. Even a modest
            # expansion of a live branch can exceed the remaining flash.
            condition = (
                "#if defined(__OPTIMIZE_SIZE__) || defined(PYFCSTM_UNIFORM_REGIONS)"
            )
            if local:
                condition += (
                    " || (defined(__ARM_ARCH_PROFILE) && __ARM_ARCH_PROFILE == 'M')"
                    " || defined(__AVR__) || defined(__MSP430__)"
                    " || (defined(__STDC_HOSTED__) && !__STDC_HOSTED__)"
                )
            result += [
                condition,
                compressed,
                "#else",
                raw,
                "#endif",
            ]
        else:
            result.append(compressed)
    return compiled[:first] + "\n".join(result) + compiled[begin:], count


def interleave(groups, machine_layout):
    """Pack repeating shapes in one ordered loop. Never sort the executed branches."""
    from collections import defaultdict

    if len(groups) < 8 or any(not row[3] for row in groups):
        return None
    by_shape = defaultdict(list)
    selectors = []
    indices = []
    patterns = {}
    for _, raw, txt, pattern in groups:
        selectors.append(patterns.setdefault(pattern, len(patterns)))
        indices.append(len(by_shape[pattern]))
        by_shape[pattern].append(txt)
    if not 2 <= len(by_shape) <= 12 or min(map(len, by_shape.values())) < 2:
        return None
    kind_decl, kind = data_column(selectors, "branch_kind", "visit")
    index_decl, index = data_column(indices, "branch_index", "visit")
    out = [
        "    {",
        "        int visit;",
        kind_decl,
        index_decl,
        "        for (visit = 0; visit < %d; ++visit) {" % len(groups),
        "            int unit = " + index + ";",
        "            switch (" + kind + ") {",
    ]
    for i, columns in enumerate(by_shape.values()):
        packed = portable(columns, machine_layout, 0)
        if not packed:
            return None
        rows = packed.splitlines()
        start = next(j for j, z in enumerate(rows) if "for (unit = 0;" in z)
        out.extend(
            [
                "            case %d: {" % i,
                *rows[2:start],
                *rows[start + 1 : -2],
                "                break;",
                "            }",
            ]
        )
    out.extend(
        ["            default: return 0;", "            }", "        }", "    }"]
    )
    return "\n".join(out)

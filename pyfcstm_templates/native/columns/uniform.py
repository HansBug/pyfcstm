"""Factor structurally identical region units by literal columns and typed field offsets."""

import re
from dataclasses import dataclass
from itertools import groupby
from typing import Tuple

from pyfcstm.utils import to_c_identifier

from .arrays import LITERAL, data_column, offsets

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


@dataclass(frozen=True)
class ColumnLoop:
    """Typed tables and one row, usable with either a loop or an existing index."""

    count: int
    declarations: Tuple[str, ...]
    body: Tuple[str, ...]

    def render(self, header=None):
        """Walk rows in order, optionally using a proven sparse iterator."""
        if header is None:
            header = f"for (unit = 0; unit < {self.count}; ++unit) {{"
        return "\n".join(
            [
                "    {",
                "        int unit;",
                *self.declarations,
                "        " + header,
                *self.body,
                "        }",
                "    }",
            ]
        )


def portable(columns, machine_layout):
    """Emit the ordered loop when all columns can share typed accesses."""
    loop = column_loop(columns, machine_layout)
    return loop.render() if loop else None


def column_loop(columns, machine_layout):
    """Plan matching rows or decline if any access cannot use one type."""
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
            from .arrays import periodic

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
            from .arrays import quotient, repeats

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
    declarations = []
    if previous:
        declarations += [
            "        typedef char fields_fit[(sizeof(@M@Vars) < 65536u) ? 1 : -1];",
            "        (void)sizeof(fields_fit);",
        ]
    declarations.extend(x.strip("\n") for x in definitions)
    return ColumnLoop(
        len(columns),
        tuple(declarations),
        tuple("        " + row for row in template.splitlines()),
    )


class RegionRows:
    """Keep the source order and boundaries supplied by a region emitter."""

    def __init__(self, lines):
        self.lines = lines
        self.start = len(lines)
        self.blocks = []
        self.scan = None

    def finish(self):
        """Seal the current region before the emitter starts a sibling or epilogue."""
        self.blocks.append("\n".join(self.lines[self.start :]))
        del self.lines[self.start :]

    def assemble(self, body):
        """Place the chosen rows between the original prologue and epilogue."""
        return "\n".join([*self.lines[: self.start], body, *self.lines[self.start :]])


def factor(regions, machine_layout, *, share=True, scan=None):
    """Share compatible row bodies without changing their visit order."""
    if len(regions.blocks) != len(machine_layout.plan.regions):
        raise ValueError("expected one block per region")
    groups = []
    for i, raw in enumerate(regions.blocks):
        text = normal(machine_layout, i, raw)
        shape = (
            LITERAL.sub("@NUM@", MEMBER.sub("@FIELD@", text))
            if text is not None
            else None
        )
        if shape and (not machine_layout.plain_columns):
            shape = REAL.sub("@REAL@", shape)
        groups.append((i, raw, text, shape))
    woven = interleave(groups, machine_layout)
    if woven and len(woven) < 0.7 * (sum(map(len, regions.blocks)) + len(groups) - 1):
        return regions.assemble(woven), len(groups)
    result = []
    count = 0
    for pattern, batch in groupby(groups, key=lambda p: p[3]):
        rows = list(batch)
        raw = "\n".join(t[1] for t in rows)
        loop = None
        if pattern and len(rows) >= 4:
            loop = column_loop([t[2] for t in rows], machine_layout)
        if loop is None:
            result.append(raw)
            continue
        # emitters supply the slot for region i as the first literal in
        # block i. Only one full, unconditional loop has unit == region.
        if share and scan is not None and loop.count == len(groups):
            regions.scan = scan
            # Source budgets are measured before replacing the prefix placeholder.
            header = machine_layout.sections.region.active(scan, "@P@")
            return regions.assemble(loop.render(header)), loop.count
        compressed = loop.render()
        count += len(rows)
        local = (
            not share
            and len(raw) <= 96 * 1024
            and any(
                len(set(column)) == len(rows)
                for column in zip(*(MEMBER.findall(row[2]) for row in rows))
            )
        )
        if not share:
            # Default to the shared loop on microcontrollers. Even a modest
            # expansion of a live branch can exceed the remaining flash.
            condition = "#if defined(__OPTIMIZE_SIZE__)"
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
    return regions.assemble("\n".join(result)), count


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
        packed = column_loop(columns, machine_layout)
        if not packed:
            return None
        out.extend(
            [
                "            case %d: {" % i,
                *packed.declarations,
                *packed.body,
                "                break;",
                "            }",
            ]
        )
    out.extend(
        ["            default: return 0;", "            }", "        }", "    }"]
    )
    return "\n".join(out)

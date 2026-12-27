"""Factor independent, pure table rows without changing the ordered candidate sequence."""

from collections import defaultdict

from .dense import data_column
from .indexed import LITERAL


def column(values, label, index):
    if len(values) < 2:
        return "", str(values[0])
    # Common for message groups of equal width, e.g. 8 consecutive lanes per source.
    first = values[0]
    width = next((k for k, v in enumerate(values) if v != first), None)
    if (
        width
        and width > 1
        and len(values) % width == 0
        and all(values[i] == values[i // width * width] for i in range(len(values)))
    ):
        return data_column(values[::width], label, f"(({index})/{width})")
    # Detect a short repeated vector. The modulo uses a nonnegative index.
    for period in (2, 3, 4, 5, 6, 7, 8, 10, 12, 16, 20, 24, 32, 48, 64, 96, 128, 256):
        if 3 * period <= len(values) and all(
            v == values[i % period] for i, v in enumerate(values)
        ):
            return data_column(values[:period], label, f"(({index})%{period})")
    return data_column(values, label, index)


def grouped(tests, bodies, targets):
    families = defaultdict(list)
    for k, (test, body) in enumerate(zip(tests, bodies)):
        if any(c in test + body for c in ['"', "#"]):
            return None
        families[(LITERAL.sub("@VALUE@", test), LITERAL.sub("@VALUE@", body))].append(k)
    if len(families) > 12 or len(tests) < 8:
        return None
    kinds = [0] * len(tests)
    positions = [0] * len(tests)
    groups = []
    affine = True
    for kind, rows in enumerate(families.values()):
        for i, k in enumerate(rows):
            kinds[k] = kind
            positions[k] = i
        step = rows[1] - rows[0] if len(rows) > 1 else 1
        regular = all(k == rows[0] + step * i for i, k in enumerate(rows))
        affine = affine and regular
        groups.append((kind, rows, step, regular))
    declarations = []
    branches = []
    if len(groups) > 1:
        decl, family = column(kinds, "action_type", "k")
        declarations.append(decl)
        if not affine:
            decl, rank = column(positions, "action_rank", "k")
            declarations.append(decl)
        branches.append(f"switch ({family}) {{")
    for kind, rows, step, regular in groups:
        if len(groups) > 1:
            branches.append(f"case {kind}: {{")
        else:
            branches.append("{")
        subscript = (
            "k" if len(groups) == 1 else f"((k-{rows[0]})/{step})" if regular else rank
        )
        columns = []

        def codes(items, label):
            strings = [items[i] for i in rows]
            shape = LITERAL.sub("@VALUE@", strings[0])
            for j, values in enumerate(
                zip(*(list(map(int, LITERAL.findall(s))) for s in strings))
            ):
                decl, access = column(values, label + str(j), "local_row")
                columns.append(decl)
                shape = shape.replace("@VALUE@", access, 1)
            return shape

        test = codes(tests, "condition")
        effect = codes(bodies, "effect")
        decl, dst = column([targets[k] for k in rows], "destination", "local_row")
        columns.append(decl)
        branches.extend(x for x in columns if x)
        if any("local_row" in v for v in (test, effect, dst)):
            branches.append(f"int local_row={subscript};")
        branches.append("int match = !!(" + test + ");\nif (match) {")
        branches.append(
            effect + f"\n    top->state = (short)({dst});\n    return 1;\n}}"
        )
        if len(groups) > 1:
            branches.append("break;")
        branches.append("}")
    if len(groups) > 1:
        branches.append("}")
    return "\n".join(declarations), "\n".join(branches)

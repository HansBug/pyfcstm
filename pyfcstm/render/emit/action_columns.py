"""Specialize action columns without changing action order or callback arguments."""

import re
from collections import defaultdict

from pyfcstm.utils import to_c_identifier

from .motif import periodic


def classify(name, functions, machine_layout, integers):
    if name == "NULL":
        return "empty", ()
    if name not in functions:
        return "function:" + name, ()
    body = functions[name]
    match = re.fullmatch(
        machine_layout.fill(
            r"    \(void\)scope;\n    if \(@P@hook\(@P@priv\(machine\), ([-\d, ]+)\) != @MM@_SUCCESS\) \{\n        return @MM@_FAILURE;\n    \}\n    return @MM@_SUCCESS;\n"
        ),
        body,
    )
    if match:
        ids = tuple(int(x) for x in match[1].split(", "))
        if len(ids) == 7 and min(ids) >= -1 and max(ids) < 32768:
            return "hook", ids
    # Exact identical side-effect-free names may differ even when bodies match.
    # Inline a sole, local, non-failing leaf action only to identify its shape.
    wrapper = re.fullmatch(
        machine_layout.fill(
            r"    \(void\)scope;\n    if \((@P@stage_\w+)\(machine, scope\) != @MM@_SUCCESS\) \{\n        return @MM@_FAILURE;\n    \}\n    return @MM@_SUCCESS;\n"
        ),
        body,
    )
    if wrapper and wrapper[1] in functions:
        body = functions[wrapper[1]]
    store = re.fullmatch(
        machine_layout.fill(
            r"    \(void\)machine;\n    \(void\)scope;\n    scope->(\w+) = (\d{1,5});\n    return @MM@_SUCCESS;\n"
        ),
        body,
    )
    if store and store[1] in integers and int(store[2]) <= 32767:
        return "store:" + store[1], (int(store[2]),)
    if len(body) < 4096 and all(
        x not in body for x in ['"', "#", "__func__", "static ", "/*", "//"]
    ):
        return "identical:" + body, ()
    return "function:" + name, ()


def action_shapes(layout, values, functions):
    """Return simple actions in row order, or decline a heterogeneous column."""
    if len(values) < 18 or sum(k != "NULL" for k in values) < 6:
        return None
    integers = {
        to_c_identifier(n)
        for n, v in layout.model.persistent_variables.items()
        if v.type == "int"
    }
    shapes = [classify(name, functions, layout, integers) for name in values]
    if len({shape for shape, _ in shapes}) > min(12, len(values) // 3):
        return None
    return shapes


def shrink_actions(text, layout, note, columns, functions):
    from .rom_tables import ATTR, stages

    p, t = layout.values["P"], layout.values["T"]
    # Dispatch is local to one column. Split only low-entropy columns with many
    # repeated actions, leave unique actions and indirect contexts unchanged.
    for symbol, values in columns:
        shapes = action_shapes(layout, values, functions)
        if shapes is None:
            continue
        original, expr = stages(symbol, values, t + "ActionFn")
        if text.count(original) != 1:
            continue
        groups = defaultdict(list)
        kinds = {}
        selectors = []
        indices = []
        fallback = {}
        for name, (shape, params) in zip(values, shapes):
            selectors.append(kinds.setdefault(shape, len(kinds)))
            indices.append(len(groups[shape]) if params else 0)
            groups[shape].append(params)
            fallback.setdefault(shape, name)
        reads = re.escape(expr).replace(re.escape("{}"), r"(\w+)")
        regex = p + r"run_action\(m,\s*c,\s*" + reads + r"\)"
        new, count = re.subn(
            regex,
            p + "apply_" + symbol[len(p) :] + r"(m, c, \1)",
            text.replace(original, "@ACTION_COLUMN@"),
        )
        if not count or symbol in new.replace(p + "apply_" + symbol[len(p) :], ""):
            continue
        code = [
            ATTR
            + "int "
            + p
            + "apply_"
            + symbol[len(p) :]
            + "("
            + t
            + "Priv *m, "
            + t
            + "Ctx *c, int index)",
            "{",
            "    (void)m; (void)c; (void)index;",
        ]
        kk, kind = periodic(selectors, "kind", "index", True)
        rr, rank = periodic(indices, "rank", "index", True)
        code.extend(
            [
                kk,
                rr,
                "    int pos = " + rank + ";",
                "    (void)pos;",
                "    switch (" + kind + ") {",
            ]
        )
        for shape, data in groups.items():
            code.append("    case %d: {" % kinds[shape])
            exprs = []
            for i, vector in enumerate(zip(*data)):
                decl, access = periodic(list(vector), "arg" + str(i), "pos", True)
                code.append(decl)
                exprs.append(access)
            if shape == "empty":
                code.append("        return 0;")
            elif shape == "hook":
                code.append(
                    layout.fill(
                        "        return @P@hook(m, "
                        + ", ".join(exprs)
                        + ") == @MM@_SUCCESS ? 0 : -1;"
                    )
                )
            elif shape.startswith("store:"):
                code.extend(
                    [
                        "        c->vars." + shape[6:] + " = " + exprs[0] + ";",
                        "        return 0;",
                    ]
                )
            else:
                code.append(
                    layout.fill(
                        "        return "
                        + fallback[shape]
                        + "(@P@pub(m), &c->vars) == @MM@_SUCCESS ? 0 : -1;"
                    )
                )
            code.append("    }")
        code.extend(["    default: return -1;", "    }", "}"])
        text = new.replace("@ACTION_COLUMN@", "\n".join(code) + "\n")
        note.setdefault("action_columns", {})[symbol] = [len(values), len(groups)]
    if "action_columns" in note:
        text = re.sub(
            r"(?m)^static int (" + p + r"effect_\d+\()", ATTR + r"int \1", text
        )
    return text

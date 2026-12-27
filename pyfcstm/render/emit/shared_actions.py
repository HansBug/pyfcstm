"""Share the exact emitted operations across equivalent action bodies.

Only generated expressions with integral fields are eligible. Preserve the
literal type, sequencing, checked writes and full diagnostic text. Offsets are
obtained from the complete object representation, with no pointer traversal
across adjacent C members.
"""

import re
from collections import defaultdict

from pyfcstm.utils import to_c_identifier

from .dense import offsets
from .motif import periodic
from .rom_tables import ATTR, SUBSCRIPT, stages


def compact_stages(text, machine_layout, note):

    p = machine_layout.values["P"]
    ty = machine_layout.values["T"] + "ActionFn"
    for key in ("aspect_before", "aspect_after", "plain_before", "plain_after"):
        name = p + key
        pattern = (
            r"(?m)^static (?:PYFCSTM_GENERATED_UNUSED )?const "
            + ty
            + " "
            + name
            + r"\[(\d+)\] = \{([\w, ]+)\};\n"
        )
        m = re.search(pattern, text)
        if not m:
            continue
        vals = m[2].split(", ")
        keep = [(i, item) for i, item in enumerate(vals) if item != "NULL"]
        if not (len(vals) == int(m[1]) and 0 < len(keep) <= min(8, len(vals) // 16)):
            continue
        if not all(fn.startswith(p + "stage_") for i, fn in keep):
            continue
        code = ATTR + ty + " " + name + "(int i)\n{\n    switch (i) {\n"
        for i, fn in keep:
            code += "    case %d: return %s;\n" % (i, fn)
        code += "    default: return NULL;\n    }\n}\n"
        test = text.replace(m[0], code)
        test, count = re.subn(
            name + r"\[" + SUBSCRIPT + r"\]", lambda x: name + "(" + x[1] + ")", test
        )
        if not count or name + "[" in test:
            continue
        note.setdefault("sparse_stages", {})[key] = len(keep)
        text = test
    return text


def inline_action(machine_layout, fn, defs, fields):
    raw = defs.get(fn)
    if not raw:
        return None
    single = re.fullmatch(
        machine_layout.fill(
            r"    \(void\)scope;\n    if \((@P@stage_\w+)\(machine, scope\) != @MM@_SUCCESS\) \{\n        return @MM@_FAILURE;\n    \}\n    return @MM@_SUCCESS;\n"
        ),
        raw,
    )
    if single:
        raw = defs.get(single[1], "")
    if not raw.startswith("    (void)machine;\n    (void)scope;\n") or not raw.endswith(
        "    return " + machine_layout.macro + "_SUCCESS;\n"
    ):
        return None
    if not raw.isascii() or any(
        x in raw
        for x in [
            "/*",
            "//",
            "\\",
            "__func__",
            "static ",
            "goto ",
            "_hook(",
            "#define",
            "#if defined",
            "##",
        ]
    ):
        return None
    # General macros can observe the lexical function name and are excluded by
    # the compact header on checked preflight paths.
    names = list(dict.fromkeys(re.findall(r"scope->(\w+)", raw)))
    if not names or not set(names) <= fields:
        return None
    labels = []

    def diagnostic(m):
        labels.append(m[2])
        return m[1] + "%s" + m[3] + ", @LABEL" + str(len(labels) - 1) + "@"

    body = re.sub(r'("[^"\n]*?\x27)([A-Za-z_0-9]+)(\x27[^"\n]*")', diagnostic, raw)
    captions = re.findall(r'"[^"\n]*"', body)
    if any(
        "scope->" in c
        or "__pyfcstm_value_" in c
        or "(" in c
        or c.count("%s") != 1
        or c.index("%") != c.index("%s")
        for c in captions
    ):
        return None
    if len(labels) != len(captions) or not all(t in fields for t in labels):
        return None
    if any(
        not line.lstrip().startswith(
            machine_layout.values["P"] + 'set_error(machine, "'
        )
        for line in raw.splitlines()
        if '"' in line
    ):
        return None
    body = re.sub(
        r"scope->(\w+)", lambda m: "@FIELD" + str(names.index(m[1])) + "@", body
    )
    temps = {}
    body = re.sub(
        r"\b__pyfcstm_value_\d+\b",
        lambda m: "fcx_value_" + str(temps.setdefault(m[0], len(temps))),
        body,
    )
    constants = []

    def constant(m):
        constants.append(int(m[1]))
        return "(@INTEGER" + str(len(constants) - 1) + "@)"

    body = re.sub(r"\((0|[1-9][0-9]{0,3})\)", constant, body)
    if len(names) > 8 or len(constants) > 36 or len(labels) > 8:
        return None
    return body, (names, constants, labels)


def shared(text, machine_layout, note, items, targets, defs):
    p = machine_layout.values["P"]
    ty = machine_layout.values["T"]
    text = compact_stages(text, machine_layout, note)
    fields = {
        to_c_identifier(k)
        for k, v in machine_layout.model.persistent_variables.items()
        if v.type == "int"
    }
    if len(machine_layout.plan.var_names) > 6000:
        return text
    for symbol, values in items:
        if len(values) < 40 or len(set(values)) < 10:
            continue
        decl, expr = stages(symbol, values, ty + "ActionFn")
        if text.count(decl) != 1:
            continue
        tests = {
            fn: inline_action(machine_layout, fn, defs, fields)
            for fn in set(values)
            if fn != "NULL"
        }
        if any(x is None for x in tests.values()):
            continue
        if (
            "PYFCSTM_EXPRESSION_ERROR" in "".join(x[0] for x in tests.values())
            and "preflight" not in note
        ):
            continue
        patterns = defaultdict(list)
        index = {}
        group = []
        ordinal = []
        for fn in values:
            if fn == "NULL":
                group.append(0)
                ordinal.append(0)
                continue
            body, data = tests[fn]
            ident = index.setdefault(body, len(index) + 1)
            group.append(ident)
            ordinal.append(len(patterns[body]))
            patterns[body].append(data)
        if len(patterns) > 6:
            continue
        reads = re.escape(expr).replace(re.escape("{}"), r"(\w+)")
        fname = p + "combined_" + symbol[len(p) :]
        candidate, count = re.subn(
            p + r"run_action\(m,\s*c,\s*" + reads + r"\)",
            fname + r"(m,c,\1)",
            text.replace(decl, "@COMBINED@"),
        )
        if not count or symbol in candidate:
            continue
        kind, k = periodic(group, "kind", "index", True)
        pos, r = periodic(ordinal, "rank", "index", True)
        common = [
            ATTR + "int " + fname + "(" + ty + "Priv *m, " + ty + "Ctx *c, int index)",
            "{",
            kind,
            pos,
            "    " + machine_layout.cls + " *machine = " + p + "pub(m);",
            "    " + machine_layout.cls + "Vars *scope = &c->vars;",
            "    typedef char offsets_fit[(sizeof("
            + machine_layout.cls
            + "Vars) < 65536u) ? 1 : -1];",
            "    int at = " + r + ";",
            "    (void)sizeof(offsets_fit); (void)at; (void)index;",
            "    switch (" + k + ") {",
            "    case 0: return 0;",
        ]
        for body, items_raw in patterns.items():
            names, constants, labels = zip(*items_raw)
            common.append("    case %d: {" % index[body])
            local = body
            for i, col in enumerate(zip(*names)):
                label = "offset_" + str(i)
                if len(set(col)) == 1:
                    use = "scope->" + col[0]
                else:
                    common.append(offsets(col, machine_layout.cls + "Vars", label))
                    use = (
                        "(*("
                        + machine_layout.cls
                        + "Int *)(void *)((unsigned char *)scope + "
                        + label
                        + "[at]))"
                    )
                local = local.replace("@FIELD" + str(i) + "@", use)
            for i, col in enumerate(zip(*constants)):
                definition, value = periodic(list(col), "integer_" + str(i), "at", True)
                if definition:
                    common.append(definition)
                local = local.replace("@INTEGER" + str(i) + "@", value)
            seen = {}
            for i, col in enumerate(zip(*labels)):
                if col not in seen:
                    label = "label_" + str(i)
                    common.append(
                        "        static const char *const "
                        + label
                        + "[] = {"
                        + ", ".join('"' + x + '"' for x in col)
                        + "};"
                    )
                    seen[col] = label + "[at]"
                local = local.replace("@LABEL" + str(i) + "@", seen[col])
            assert "@" not in local
            local = local.replace(
                "return " + machine_layout.macro + "_SUCCESS;", "return 0;"
            ).replace("return " + machine_layout.macro + "_FAILURE;", "return -1;")
            common.extend([local, "    }"])
        common.extend(["    default: return -1;", "    }", "}"])
        text = candidate.replace("@COMBINED@", "\n".join(common) + "\n")
        note.setdefault("shared_actions", {})[symbol] = [len(values), len(patterns)]
    return text

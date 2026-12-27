"""Trim private generated tables when the compact kernel owns dispatch.

No public type or DSL string changes. An unrecognized use of an original
array aborts the reduction. The original ordering is checked explicitly.
"""

import re

ATTR = "static PYFCSTM_GENERATED_UNUSED "
SUBSCRIPT = r"((?:[^\[\]\n;]|\[[^\[\]\n;]*\])+)"


def hook_offsets(text, layout):
    cls = layout.cls
    name = layout.values["P"]
    if len(layout.plan.hooks) < 6 or len(layout.plan.hooks) >= 4096:
        return text
    left = "    switch (hook_id) {\n"
    right = "    default:\n        break;\n    }\n    m->active_vars = saved;"
    if text.count(left) != 1 or text.count(right) != 1:
        return text
    start, end = text.index(left), text.index(right)
    block = text[start + len(left) : end]
    pattern = (
        r"    case (\d+):\n        if \(m->hooks->(\w+) != NULL\) \{\n"
        r"            m->hooks->\2\("
        + re.escape(name)
        + r"pub\(m\), &ctx, m->hook_user_data\);\n        \}\n        break;\n"
    )
    matches = re.findall(pattern, block)
    if re.sub(pattern, "", block) or [int(i) for i, _ in matches] != list(
        range(len(layout.plan.hooks))
    ):
        return text
    fields = ",\n".join(
        f"            offsetof({cls}Hooks, {field})" for _, field in matches
    )
    # offsetof follows ABI padding. Access with the actual member type, never
    # cast a function pointer to an object pointer or assume a packed struct.
    replacement = """    if ((unsigned)hook_id < %du) {
        typedef char offsets_fit[(sizeof(@M@Hooks) < 65536u) ? 1 : -1];
        static const unsigned short offsets[] = {
%s
        };
        @M@HookFn fn;
        (void)sizeof(offsets_fit);
        memcpy(&fn, (const unsigned char *)m->hooks + offsets[hook_id], sizeof(fn));
        if (fn != NULL) fn(@P@pub(m), &ctx, m->hook_user_data);
    }
    m->active_vars = saved;""" % (len(matches), fields)
    return text[:start] + layout.fill(replacement) + text[end + len(right) :]


def unsigned(maximum):
    return (
        "unsigned char"
        if maximum <= 255
        else "unsigned short"
        if maximum <= 65535
        else "unsigned int"
    )


def emit_column(type_name, symbol, values):
    parts = [", ".join(map(str, values[i : i + 16])) for i in range(0, len(values), 16)]
    return (
        ATTR
        + "const "
        + type_name
        + " "
        + symbol
        + "[] = {\n    "
        + ",\n    ".join(parts)
        + "\n};\n"
    )


def stages(symbol, values, ftype):
    """Return C declarations and the expression for an index, retaining types."""
    pool = dict.fromkeys(["NULL", *values])
    if len(pool) == 1:
        return (
            ATTR + ftype + " " + symbol + "(int i) { (void)i; return NULL; }\n",
            symbol + "({})",
        )
    if 4 * len(pool) + len(values) * (1 if len(pool) <= 256 else 2) < 3.5 * len(values):
        ids = {v: i for i, v in enumerate(pool)}
        code = emit_column(ftype, symbol, list(pool))
        code += emit_column(
            unsigned(len(pool) - 1), symbol + "_ids", [ids[x] for x in values]
        )
        return code, symbol + "[" + symbol + "_ids[{}]]"
    return emit_column(ftype, symbol, values), symbol + "[{}]"

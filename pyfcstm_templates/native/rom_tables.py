"""Trim private generated tables when the compact kernel owns dispatch.

No public type or DSL string changes. An unrecognized use of an original
array aborts the reduction. The original ordering is checked explicitly.
"""

from pyfcstm.render import c_kernel as kernel

ATTR = "static PYFCSTM_GENERATED_UNUSED "
SUBSCRIPT = r"((?:[^\[\]\n;]|\[[^\[\]\n;]*\])+)"


def hook_dispatch(layout, compact):
    """Plan either an ordinary switch or an offset for each public hook field."""
    rows = list(kernel.hook_rows(layout.model))
    ids = [layout.plan.hook_id(row["func_name"]) for row in rows]
    if (
        not compact
        or not 6 <= len(rows) < 4096
        or ids != list(range(len(layout.plan.hooks)))
    ):
        return kernel._hook_switch(layout.plan, rows)
    fields = ",\n".join(
        "            offsetof(@M@Hooks, %s)" % row["hook_field"] for row in rows
    )
    # offsetof follows ABI padding. Access with the actual member type, never
    # cast a function pointer to an object pointer or assume a packed struct.
    return """    if ((unsigned)hook_id < %du) {
        typedef char offsets_fit[(sizeof(@M@Hooks) < 65536u) ? 1 : -1];
        static const unsigned short offsets[] = {
%s
        };
        @M@HookFn fn;
        (void)sizeof(offsets_fit);
        memcpy(&fn, (const unsigned char *)m->hooks + offsets[hook_id], sizeof(fn));
        if (fn != NULL) fn(@P@pub(m), &ctx, m->hook_user_data);
    }
""" % (len(rows), fields)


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

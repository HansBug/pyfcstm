"""Store a parent link plus the leaf bit for a nonparallel hot start."""

from .dense import data_column
from .layout import replace_one


def flatten(src, machine_layout):
    if machine_layout.plan.regions or len(machine_layout.states) > 32760:
        return src
    values = []
    for s in machine_layout.states:
        parent = machine_layout.ids[s.parent.path] if s.parent else -1
        values.append(2 * (parent + 1) + int(not s.substates))
    declaration, index = data_column(values, "where", "s")
    # If a large controller repeats identical subtrees, the leaf and the
    # parent delta can be read from the repeated motif, including a root edge.
    if len(values) >= 64:
        for width in range(1, min(129, len(values) // 4)):
            if (len(values) - 1) % width:
                continue
            pattern = values[1 : width + 1]
            if any(
                val
                != (
                    pattern[(i - 1) % width]
                    + (
                        2 * ((i - 1) // width) * width
                        if pattern[(i - 1) % width] >= 4
                        else 0
                    )
                )
                for i, val in enumerate(values)
                if i
            ):
                continue
            declaration, expr = data_column(pattern, "where", f"((s-1)%{width})")
            declaration += (
                f"    int part;\n    if (!s) return {values[0]};\n    part={expr};\n"
            )
            index = f"part>=4 ? part+2*((s-1)/{width})*{width} : part"
            break
    code = (
        """static int @P@position_info(int s)
{
    (void)s;
"""
        + declaration
        + "    return "
        + index
        + ";\n}\n\n"
    )
    marker = machine_layout.fill("static void @P@place_chain(")
    src = replace_one(src, marker, machine_layout.fill(code) + marker)
    a = src.index(marker)
    b = src.index("\n}", a)
    chain = src[a:b]
    for var in ["k", "state"]:
        chain = replace_one(
            chain,
            machine_layout.fill(f"@P@scope_parent[{var}]"),
            machine_layout.fill(f"((@P@position_info({var})>>1)-1)"),
        )
    src = src[:a] + chain + src[b:]
    src = replace_one(
        src,
        machine_layout.fill(
            "!@M@_configuration_states[st.frames[*st.size-1].state].is_leaf"
        ),
        machine_layout.fill("!(@P@position_info(st.frames[*st.size-1].state)&1)"),
    )
    a = src.index(
        "{", src.index(machine_layout.fill("static void @P@configuration_of_state("))
    )
    b = src.index("\n}", a)
    src = (
        src[:a]
        + machine_layout.fill("""{
    memset(out, 0, sizeof(*out));
    out->at = (@M@StateId)state;""")
        + src[b:]
    )
    return src

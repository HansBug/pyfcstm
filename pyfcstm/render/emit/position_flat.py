"""Store a parent link plus the leaf bit for a nonparallel hot start."""

from .dense import data_column


def position_info(machine_layout):
    """Emit a leaf flag and parent lookup shared by both stack walks."""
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
    return (
        """static int @P@position_info(int s)
{
    (void)s;
"""
        + declaration
        + "    return "
        + index
        + ";\n}\n\n"
    )

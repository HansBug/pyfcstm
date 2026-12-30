"""Plan position tables and bounded hot starts for states and configurations."""

import re
from dataclasses import replace

from pyfcstm.render import c_kernel as kernel

from .columns.arrays import data_column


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
    return machine_layout.sections.positions.info(
        machine_layout.values, declaration, index
    )


def constant_chain(layout, *, flat):
    """Determine the depth first, then fill caller storage in reverse order."""
    prefix = position_info(layout) if flat else ""
    return prefix + layout.sections.positions.chain(layout.values, flat)


def _collect(bridge, machine_layout):
    # C numbering groups a parent's regions together, before their children.
    # Unused slots remain pending and can never name a nested (non-root) owner.
    indices = {r.path: i for i, r in enumerate(machine_layout.plan.regions)}
    for i, r in enumerate(machine_layout.plan.regions):
        for k in range(1, len(r.path)):
            if indices.get(r.path[:k], -1) >= i:
                return bridge
    text = machine_layout.sections.positions.collect(
        machine_layout.values, bool(indices)
    )
    return replace(bridge, branch="", collect=text)


def plan_bridge(layout, dispatch, hot):
    """Share private id columns only when all state and region indices fit."""
    parts, v = layout.sections.positions, layout.values
    flat = hot and not layout.plan.regions
    bridge = kernel._ConfigurationBridge(
        dispatch, place=constant_chain(layout, flat=flat)
    )
    if not hot:
        return bridge
    bridge = _collect(bridge, layout)
    if flat:
        return replace(bridge, top=parts.flat_top(v), single=parts.flat_position(v))

    # Only parallel owners appear in this diagnostic. Retain the general
    # path table for names outside the simple C literal subset.
    paths = [(layout.ids[s.path], ".".join(s.path)) for s in layout.states if s.regions]
    names = ""
    path = "@P@state_paths[%s]"
    if all(re.fullmatch("[a-zA-Z_0-9.]+", name) for _, name in paths):
        names = parts.owners(v, paths)
        path = "@P@owner_name(%s)"
    row = "@M@_configuration_states[state]."
    top = kernel._TOP_MODES.substitute(
        composite="(!" + row + "is_leaf && !" + row + "region_count)",
        parallel=row + "region_count > 0",
        count=row + "region_count",
        region="(" + row + "first_region + k)",
        path=path % "state",
    )
    return replace(
        bridge,
        owner_names=names,
        top=top,
        validate_owners=parts.reject(v, layout.fill(path % "owner")),
        single=parts.position(v),
    )

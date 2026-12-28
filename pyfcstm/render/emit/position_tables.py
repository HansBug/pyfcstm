"""Plan position tables and bounded hot starts for states and configurations."""

import json
import re
from dataclasses import replace
from string import Template

from pyfcstm.render import c_kernel as kernel

from .arrays import data_column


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


def constant_chain(layout, *, flat):
    """Determine the depth first, then fill caller storage in reverse order."""
    parent = "((@P@position_info(%s)>>1)-1)" if flat else "@P@scope_parent[%s]"
    prefix = position_info(layout) if flat else ""
    return (
        prefix
        + """static void @P@place_chain(@T@Frame *frames, int *size, int state)
{
    int k = state, i = *size;
    while (k >= 0 && k < @NS@) {
        ++i;
        k = %s;
    }
    *size = i;
    while (state >= 0 && state < @NS@) {
        --i;
        frames[i].state = (short)state;
        frames[i].mode = @MM@_K_ACTIVE;
        frames[i].plain_before_pending = 0;
        state = %s;
    }
}

"""
        % (parent % "k", parent % "state")
    )


def reject_completed(path):
    # Input validation has already checked all non-sentinel positions. Preserve
    # the exact first-error order used by the original set_top_modes calls.
    return Template("""    for (region = -1; region < @NR@; ++region) {
        int index, owner;
        if (region < 0) owner = (int)configuration->at;
        else {
            if (configuration->regions[region] == @MM@_REGION_SLOT_PENDING ||
                configuration->regions[region] == @MM@_REGION_SLOT_DONE) continue;
            owner = (int)configuration->regions[region];
        }
        if (!@M@_configuration_states[owner].region_count) continue;
        for (index = 0; index < @M@_configuration_states[owner].region_count; ++index) {
            if (configuration->regions[(@M@_configuration_states[owner].first_region + index)] != @MM@_REGION_SLOT_DONE) break;
        }
        if (index == @M@_configuration_states[owner].region_count) {
            @P@set_error(@P@pub(m), "All regions are Done at '%s'; a finished owner cannot be hot-started.", $path);
            return -1;
        }
    }
""").substitute(path=path)


# Every unmentioned slot waits, so no owner can have all regions Done.
SINGLE_POSITION = """static void @P@single_position(@T@Priv *p, int state)
{
    @T@Ctx *c = &p->ctx;
    @P@reset_ctx(c);
    for (;;) {
        int region = @M@_configuration_states[state].scope;
        if (region < 0) {
            c->main.size = 0;
            @P@place_chain(c->main.frames, &c->main.size, state);
            (void)@P@set_top_modes(p, c, -1);
            return;
        }
        c->regions[region].region_mode = @MM@_K_ACTIVE;
        @P@place_chain(c->regions[region].frames, &c->regions[region].size, state);
        (void)@P@set_top_modes(p, c, region);
        state = @M@_configuration_region_owners[region];
    }
}
"""


def _collect(bridge, machine_layout):
    # C numbering groups a parent's regions together, before their children.
    # Unused slots remain pending and can never name a nested (non-root) owner.
    indices = {r.path: i for i, r in enumerate(machine_layout.plan.regions)}
    for i, r in enumerate(machine_layout.plan.regions):
        for k in range(1, len(r.path)):
            if indices.get(r.path[:k], -1) >= i:
                return bridge
    text = """    out->at = (@M@StateId)c->main.frames[c->main.size - 1].state;"""
    if indices:
        text += """
    {
        int r;
        for (r=0; r<@NR@; ++r) {
            int owner = @M@_configuration_region_owners[r];
            int parent = @M@_configuration_states[owner].scope;
            int heading = (int)(parent < 0 ? out->at : out->regions[parent]);
            const @T@RegionStack *slot = &c->regions[r];
            if (heading != owner) continue;
            if (slot->size) out->regions[r] = (@M@StateId)slot->frames[slot->size - 1].state;
            else if (slot->region_mode == @MM@_K_POST_CHILD_EXIT) out->regions[r] = @MM@_REGION_SLOT_DONE;
        }
    }"""
    return replace(bridge, branch="", collect=text)


_FLAT_TOP = """static int @P@set_top_modes(@T@Priv *m, @T@Ctx *c, int stack)
{
    @T@Stack st = @P@stack_of(c, stack);
    (void)m;
    if (*st.size && !(@P@position_info(st.frames[*st.size-1].state)&1))
        st.frames[*st.size-1].mode = @MM@_K_INIT_WAIT;
    return 0;
}

"""
_FLAT_POSITION = """static void @P@configuration_of_state(int state, @M@Configuration *out)
{
    memset(out, 0, sizeof(*out));
    out->at = (@M@StateId)state;
}
"""


def plan_bridge(layout, dispatch, hot):
    """Share private id columns only when all state and region indices fit."""
    flat = hot and not layout.plan.regions
    bridge = kernel._ConfigurationBridge(
        dispatch, place=constant_chain(layout, flat=flat)
    )
    if not hot:
        return bridge
    bridge = _collect(bridge, layout)
    if flat:
        return replace(bridge, top=_FLAT_TOP, single=_FLAT_POSITION)

    # Only parallel owners appear in this diagnostic. Retain the general
    # path table for names outside the simple C literal subset.
    paths = [(layout.ids[s.path], ".".join(s.path)) for s in layout.states if s.regions]
    names = ""
    path = "@P@state_paths[%s]"
    if all(re.fullmatch("[a-zA-Z_0-9.]+", name) for _, name in paths):
        lines = [
            "static const char *@P@owner_name(int state)",
            "{",
            "    switch (state) {",
        ]
        lines.extend(
            "    case %d: return %s;" % (idx, json.dumps(name)) for idx, name in paths
        )
        lines.extend(['    default: return "";', "    }", "}"])
        names = "\n".join(lines) + "\n\n"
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
        validate_owners=reject_completed(path % "owner"),
        single=SINGLE_POSITION,
    )

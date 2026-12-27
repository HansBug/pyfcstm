"""Share configuration metadata between restore, snapshots and validation."""

import json
import re
from dataclasses import replace

from pyfcstm.render import c_kernel as kernel

from .hot_stack import SINGLE_POSITION, constant_chain, reject_completed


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

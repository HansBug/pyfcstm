"""Use a depth-free stack walk and a checked, two-phase hot start."""

from string import Template

from .position_flat import position_info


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

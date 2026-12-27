"""Use a depth-free stack walk and a checked, two-phase hot start."""

from .layout import replace_one


def constant_chain(src, machine_layout):
    start = src.index(
        "{", src.index(machine_layout.fill("static void @P@place_chain("))
    )
    end = src.index("\n}", start)
    body = """{
    int k = state, i = *size;
    while (k >= 0 && k < %d) {
        ++i;
        k = @P@scope_parent[k];
    }
    *size = i;
    while (state >= 0 && state < %d) {
        --i;
        frames[i].state = (short)state;
        frames[i].mode = @MM@_K_ACTIVE;
        frames[i].plain_before_pending = 0;
        state = @P@scope_parent[state];
    }""" % (len(machine_layout.states), len(machine_layout.states))
    return src[:start] + machine_layout.fill(body) + src[end:]


def reject_completed(src, machine_layout):
    if not machine_layout.plan.regions:
        return src
    anchor = machine_layout.fill("    @P@reset_ctx(c);\n    c->main.size = 0;")
    # Input validation has already checked all non-sentinel positions. Preserve
    # the exact first-error order used by the original set_top_modes calls.
    check = """    for (region = -1; region < @NR@; ++region) {
        int index, owner;
        if (region < 0) owner = (int)configuration->at;
        else {
            if (configuration->regions[region] == @MM@_REGION_SLOT_PENDING ||
                configuration->regions[region] == @MM@_REGION_SLOT_DONE) continue;
            owner = (int)configuration->regions[region];
        }
        if (@P@states[owner].kind != 2) continue;
        for (index = 0; index < @P@states[owner].region_count; ++index) {
            if (configuration->regions[@P@states[owner].regions[index]] != @MM@_REGION_SLOT_DONE) break;
        }
        if (index == @P@states[owner].region_count) {
            @P@set_error(@P@pub(m), "All regions are Done at '%s'; a finished owner cannot be hot-started.", @P@state_paths[owner]);
            return -1;
        }
    }
"""
    return replace_one(src, anchor, machine_layout.fill(check) + anchor)


def single_position(src, machine_layout):
    if not machine_layout.plan.regions:
        return src
    # Every unmentioned slot waits, so no owner can have all regions Done.
    a = src.index(machine_layout.fill("static void @P@configuration_of_state("))
    b = src.index("\n}", a) + 2
    src = (
        src[:a]
        + machine_layout.fill("""static void @P@single_position(@T@Priv *p, int state)
{
    @T@Ctx *c = &p->ctx;
    @P@reset_ctx(c);
    for (;;) {
        int region = @P@enclosing_region[state];
        if (region < 0) {
            c->main.size = 0;
            @P@place_chain(c->main.frames, &c->main.size, state);
            (void)@P@set_top_modes(p, c, -1);
            return;
        }
        c->regions[region].region_mode = @MM@_K_ACTIVE;
        @P@place_chain(c->regions[region].frames, &c->regions[region].size, state);
        (void)@P@set_top_modes(p, c, region);
        state = @P@regions_info[region].owner;
    }
}""")
        + src[b:]
    )
    return src

"""Flat region aspects, with a shared root and owner and a single visit to each live region."""

from pyfcstm.render.c_kernel import iter_action_items


def extra_scopes(machine_layout, owner):
    if not machine_layout.aspects:
        return False
    shared = [
        (s.path, g)
        for s, g, a in iter_action_items(machine_layout.model)
        if g.startswith("aspect_")
    ]
    return (
        len(machine_layout.root.substates) > 1
        or any(path != owner.path for path, g in shared)
        or sum(group == "aspect_before" for _, group in shared) != 1
        or not any(group == "aspect_after" for _, group in shared)
    )


def leaf_actions(machine_layout, owner):
    # Branch-local after stages flush before the next branch's first guard.
    # There is only one leaf during per region. The root and owner share a
    # first-during flag and are flushed inside-out on completion of the pass.
    return """static int @P@run_leaf_during(@T@Priv *m, @T@Ctx *c, int state)
{
    int scope = @P@scope_parent[state];
    if (scope == @ROOT_ID@) {
        if (@P@run_action(m,c,@P@aspect_before[@ROOT_ID@]) < 0) return -1;
        if (@P@run_action(m,c,@P@states[state].during) < 0) return -1;
        return @P@run_action(m,c,@P@aspect_after[@ROOT_ID@]);
    }
    if (!c->before_done[0]) {
        c->before_done[0] = 1;
        if (@P@run_action(m,c,@P@aspect_before[@ROOT_ID@]) < 0) return -1;
        if (@P@run_action(m,c,@P@aspect_before[@OWNER@]) < 0) return -1;
    }
    if (@P@run_action(m,c,@P@aspect_before[scope]) < 0) return -1;
    if (@P@run_action(m,c,@P@states[state].during) < 0) return -1;
    return @P@run_action(m,c,@P@aspect_after[scope]);
}

static int @P@flush_after(@T@Priv *m, @T@Ctx *c, int prefix_scope)
{
    (void)prefix_scope;
    if (!c->before_done[0]) return 0;
    if (@P@run_action(m,c,@P@aspect_after[@OWNER@]) < 0) return -1;
    return @P@run_action(m,c,@P@aspect_after[@ROOT_ID@]);
}""".replace("@OWNER@", str(machine_layout.ids[owner.path]))

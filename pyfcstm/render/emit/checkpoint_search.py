"""Reduce redundant comparison and scope scans in the existing checked interpreter."""

from dataclasses import replace

from pyfcstm.render.c_kernel_engine import _SCOPED_ACTIONS, _scoped_actions


def _ledger_flush(machine_layout):
    # Only enclosing scopes can ever have a pending flag. Keep the reference
    # order and include empty actions as they still participate in trail equality.
    paths = [s.path for s in machine_layout.states] + [
        r.path for r in machine_layout.plan.regions
    ]
    parents = {p[:-1] for p in paths}
    order = sorted(
        (i for i, p in enumerate(paths) if p in parents),
        key=lambda i: (-len(paths[i]), paths[i]),
    )
    regions = {s.path: i for i, s in enumerate(machine_layout.plan.regions)}
    sections = [[] for _ in regions]
    for i in order:
        p = paths[i]
        for length in range(1, len(p) + 1):
            key = p[:length]
            if key in regions:
                sections[regions[key]].append(i)
    offsets = []
    flat = []
    for section in sections:
        offsets.append(len(flat))
        flat += section
    offsets.append(len(flat))
    if len(flat) > 32000 or len(paths) > 32760:
        return None
    return """static int @P@flush_after(@T@Priv *m, @T@Ctx *c, int prefix_scope)
{
    static const unsigned short boundaries[] = {%s};
    static const unsigned short local[] = {%s};
    static const unsigned short global_order[] = {%s};
    int section = prefix_scope - @NS@;
    int k = prefix_scope < 0 ? 0 : boundaries[section];
    int stop = prefix_scope < 0 ? %d : boundaries[section+1];
    const unsigned short *order = prefix_scope < 0 ? global_order : local;
    for (; k < stop; ++k) {
        int scope = order[k];
        if (c->after_pending[scope]) {
            c->after_pending[scope] = 0;
            if (@P@run_action(m,c,@P@aspect_after[scope]) != 0) return -1;
        }
    }
    return 0;
}

""" % (
        ",".join(map(str, offsets)),
        ",".join(map(str, flat)),
        ",".join(map(str, order)),
        len(order),
    )


def ledgers(machine_layout):
    """Use indexed scope order when the region boundaries fit in the table."""
    flush = _ledger_flush(machine_layout)
    return _scoped_actions(flush) if flush is not None else _scoped_actions()


_ADVANCE_WINDOW = """    if (stack != run->recent) {
        run->begin = stack > run->highest ? m->arena_top : run->base;
        if (stack > run->highest) run->highest = stack;
        run->recent = stack;
    }
"""

_SAVE_REGION = """    if (stack >= 0 && m->arena_top < @MM@_ARENA_CAPACITY) {
        @T@Node *seen;
        k = m->arena_top++;
        seen = &m->arena[k];
        seen->stack = (short)stack;
        seen->ctx.vars = c->vars;
        seen->ctx.regions[stack] = c->regions[stack];
        seen->hashed = 0;
    } else {
        k = @P@arena_alloc(m, c, stack);
    }
"""


def plan_search(plan, machine_layout, features):
    """Choose the search window and signature before assembling any C code."""
    if not machine_layout.plan.regions:
        return plan
    if machine_layout.aspects:
        flush = _ledger_flush(machine_layout)
        if flush is not None:
            features.append("indexed_pending_scopes")
            plan = replace(plan, aspects=_SCOPED_ACTIONS + flush)
    # A stack higher than all previous stacks cannot have a matching entry.
    # A return to a lower stack still examines the entire run. The logical
    # count of arena slots and the lifetime of a nested run are unchanged.
    plan = replace(plan, advance_window=_ADVANCE_WINDOW)
    features.append("monotonic_stack_filter")
    if all(
        not any(
            s.regions and s.path[: len(r.path)] == r.path for s in machine_layout.states
        )
        for r in machine_layout.plan.regions
    ):
        # A branch without child regions compares only variables and its own
        # stack. Main and DFS arena allocations still copy the full context.
        plan = replace(plan, save_signature=_SAVE_REGION)
        features.append("regional_run_signature")
    return plan

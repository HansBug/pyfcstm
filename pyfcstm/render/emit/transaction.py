"""Specialize the checked engine with ordered trials and aspect ledgers."""

from dataclasses import replace

from pyfcstm.render.c_kernel import iter_action_items
from pyfcstm.render.c_kernel_engine import _SCOPED_ACTIONS, _scoped_actions

from .classify import can_raise, enabled, region_owner, rows
from .speculative import TRIAL, specialize

REGIONS = r"""static int @P@flat_group(@T@Priv *m)
{
    int region;
    @T@Ctx *c = &m->ctx;
    @OWNER@
    for (region = 0; region < @NR@; ++region) {
        @T@RegionStack *slot = &c->regions[region];
        int tid, i;
        if (slot->region_mode == @MM@_K_POST_CHILD_EXIT) continue;
        if (slot->size == 0) {
            tid = @P@regions_info[region].initial[0];
            if (@P@execute_initial(m, c, region, tid) < 0) return @MM@_K_O_ERR;
        } else {
            int s = slot->frames[0].state;
            const @T@StateInfo *row = &@P@states[s];
            tid = -1;
            for (i = 0; i < row->outgoing_count; ++i) {
                int result = @P@check_candidate(m, c, region, row->outgoing[i], @MM@_K_V_NONE);
                if (result == @MM@_K_B_FALSE) continue;
                if (result != @MM@_K_B_TRUE) return @MM@_K_O_ERR;
                tid = row->outgoing[i];
                break;
            }
            if (tid < 0) {
                if (@P@run_leaf_during(m, c, s) < 0) return @MM@_K_O_ERR;
                continue;
            }
            if (@P@execute_transition(m, c, region, tid) < 0) return @MM@_K_O_ERR;
        }
        slot->frames[0].mode = @MM@_K_ACTIVE;
    }
    return @MM@_K_O_STABLE;
}"""


def region_function(machine_layout, owner):
    lines = [f"c->main.size = {len(owner.path)};"]
    for i in range(len(owner.path)):
        frame = f"c->main.frames[{i}]"
        lines += [
            f"{frame}.state = {machine_layout.ids[owner.path[: i + 1]]};",
            f"{frame}.mode = @MM@_K_ACTIVE;",
            f"{frame}.plain_before_pending = 0;",
        ]
    return REGIONS.replace("@OWNER@", "\n    ".join(lines))


STABLE = r"""static int @P@stable_step(@T@Priv *m, int s)
{
    int tid = -1, ok = 0;
    @T@Ctx *c = &m->ctx;
    (void)ok;
    @SELECTION@
    if (tid < 0) {
        if (@P@run_leaf_during(m, c, s) != 0) return @MM@_K_O_ERR;
    } else {
        @EXECUTE@
    }
    if (c->ended) return @MM@_K_O_ENDED;
    return @P@flush_after(m, c, -1) == 0 ? @MM@_K_O_STABLE : @MM@_K_O_ERR;
}"""


def selector(machine_layout, ranked, budget):
    # Guards are called in source order. Only a first step with a guaranteed
    # immediate destination is allowed to skip the arena. Failed trials resume.
    stable = rows(machine_layout)
    any_trial = any(not direct for trans in stable.values() for _, _, direct in trans)
    if any_trial and machine_layout.plan.hooks:
        return None, False
    if len(machine_layout.ordered) > budget and not ranked:
        return None, False
    code = ["switch (s) {"]
    for sid, trans in stable.items():
        code.append(f"case {sid}:")
        if ranked and ranked[0] == sid:
            code.append("    tid = m->events.ids[0];")
        else:
            for tid, t, direct in trans:
                code.append("    {")
                if t.event is not None:
                    code.append(
                        f"        if (@P@event_active(m, c, {machine_layout.plan.event_id(t.event)})) {{"
                    )
                if t.guard is not None:
                    code.append(
                        f"        if (@P@transitions[{tid}].guard(@P@pub(m), &c->vars, &ok) != @MM@_SUCCESS) return @MM@_K_O_ERR;"
                    )
                    code.append("        if (ok) {")
                if direct:
                    code.append(f"            tid = {tid}; break;")
                else:
                    code.append(f"            ok = @P@try_branch(m, {tid});")
                    code.append(
                        "            if (ok == @MM@_K_B_ERR) return @MM@_K_O_ERR;"
                    )
                    code.append("            if (ok == @MM@_K_B_TRUE) {")
                    code.append("                if (c->ended) return @MM@_K_O_ENDED;")
                    code.append(
                        "                return @P@flush_after(m, c, -1) == 0 ? @MM@_K_O_STABLE : @MM@_K_O_ERR;"
                    )
                    code.append("            }")
                if t.guard is not None:
                    code.append("        }")
                if t.event is not None:
                    code.append("        }")
                code.append("    }")
        code.append("    break;")
    code.append("default: return @MM@_K_O_ERR;")
    code.append("}")
    return "\n    ".join(code), any_trial


def stable_function(machine_layout, ranking, budget):
    selection, trial = selector(machine_layout, ranking, budget)
    if not selection:
        return None, False
    groups = {
        group
        for s, group, item in iter_action_items(machine_layout.model)
        if s.path in machine_layout.ids and s.is_stoppable
    }
    body = [
        "@T@Frame *top = &c->main.frames[c->main.size - 1];",
        "const @T@Transition *t = &@P@transitions[tid];",
    ]
    if "exit" in groups:
        body.append(
            "if (@P@run_action(m, c, @P@states[s].exit) != 0) return @MM@_K_O_ERR;"
        )
    if any(t.effects for _, _, t in machine_layout.ordered):
        body.append("if (@P@run_action(m, c, t->effect) != 0) return @MM@_K_O_ERR;")
    body.append("top->state = (short)t->to;")
    if "enter" in groups:
        body.append(
            "if (@P@run_action(m, c, @P@states[t->to].enter) != 0) return @MM@_K_O_ERR;"
        )
    if "during" in groups or machine_layout.aspects:
        body.append("if (@P@run_leaf_during(m, c, t->to) != 0) return @MM@_K_O_ERR;")
    return STABLE.replace("@SELECTION@", selection).replace(
        "@EXECUTE@", "\n        ".join(body)
    ), trial


def transaction(machine_layout, poll, ranking, budget=192):
    owner = region_owner(machine_layout)
    if owner is not None:
        if can_raise(machine_layout) or (poll and machine_layout.plan.events):
            return specialize(machine_layout, stable_dispatch=True)
        plan, note = specialize(machine_layout, stable_dispatch=False)
        function = region_function(machine_layout, owner)
        test = "1"
        call = "@P@flat_group(m)"
        trial = False
        note.append("flat_region_pass")
    elif machine_layout.within_limits:
        function, trial = stable_function(machine_layout, ranking, budget)
        if not function:
            plan, note = specialize(machine_layout, stable_dispatch=True)
            if (
                not machine_layout.plan.hooks
                and "stable_dispatch" in note
                and not can_raise(machine_layout)
            ):
                # A single steady pass never mutates committed state before a
                # terminal edge or a successful arena node. A failed trial is inert.
                fast = (
                    enabled()
                    + """
    if (m->started && m->ctx.main.size > 0 && @P@is_stoppable(m->ctx.main.frames[m->ctx.main.size - 1].state)) {
        int outcome = @P@one_pass(m, 0);
        return outcome == @MM@_K_O_STABLE || outcome == @MM@_K_O_ENDED;
    }
#endif
"""
                )
                plan = replace(plan, before_snapshot=fast)
                note.append("lazy_checkpoint")
            return plan, note
        plan, note = specialize(machine_layout, stable_dispatch=False)
        test = "m->started && m->ctx.main.size > 0 && @P@is_stoppable(m->ctx.main.frames[m->ctx.main.size - 1].state)"
        call = "@P@stable_step(m, m->ctx.main.frames[m->ctx.main.size - 1].state)"
        note.append("static_guard_references")
    else:
        return specialize(machine_layout, stable_dispatch=True)
    functions = (TRIAL if trial else "") + enabled() + "\n" + function + "\n#endif\n"
    if trial:
        note.append("trial_commit")
    plan = replace(plan, helpers=functions)
    if can_raise(machine_layout):
        plan = replace(
            plan,
            before_initial=enabled() + f"\n    if ({test}) return {call};\n#endif\n",
        )
        note.append("rollback_snapshot")
    else:
        lines = [enabled(), f"    if ({test}) {{", "        int answer;"]
        if machine_layout.aspects:
            lines += [
                "        memset(m->ctx.before_done, 0, sizeof(m->ctx.before_done));",
                "        memset(m->ctx.after_pending, 0, sizeof(m->ctx.after_pending));",
            ]
        if machine_layout.plan.hooks:
            lines.append("        m->hooks_live = 1;")
        lines.append(f"        answer = {call};")
        if machine_layout.plan.hooks:
            lines.append("        m->hooks_live = 0;")
        if owner is not None:
            lines.append("        m->started = 1;")
        lines += [
            "        return answer == @MM@_K_O_STABLE || answer == @MM@_K_O_ENDED;",
            "    }",
            "#endif",
            "",
        ]
        plan = replace(plan, before_snapshot="\n".join(lines))
        note.append("lazy_checkpoint")
    return plan, note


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

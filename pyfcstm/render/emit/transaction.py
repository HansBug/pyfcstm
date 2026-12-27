"""Retain dynamic candidate search and rollback. Specialize the ordinary stable step."""

from pyfcstm.render.c_kernel import iter_action_items

from .classify import can_raise, enabled, region_owner, rows
from .layout import replace_one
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
    code, note = specialize(machine_layout, stable_dispatch=False)
    owner = region_owner(machine_layout)
    if owner is not None:
        if can_raise(machine_layout) or (poll and machine_layout.plan.events):
            return specialize(machine_layout, stable_dispatch=True)
        function = region_function(machine_layout, owner)
        test = "1"
        call = "@P@flat_group(m)"
        trial = False
        note.append("flat_region_pass")
    elif machine_layout.within_limits:
        function, trial = stable_function(machine_layout, ranking, budget)
        if not function:
            code, note = specialize(machine_layout, stable_dispatch=True)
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
                marker = machine_layout.fill("    m->snapshot = m->ctx;")
                code = replace_one(code, marker, machine_layout.fill(fast) + marker)
                note.append("lazy_checkpoint")
            return code, note
        test = "m->started && m->ctx.main.size > 0 && @P@is_stoppable(m->ctx.main.frames[m->ctx.main.size - 1].state)"
        call = "@P@stable_step(m, m->ctx.main.frames[m->ctx.main.size - 1].state)"
        note.append("static_guard_references")
    else:
        return specialize(machine_layout, stable_dispatch=True)
    start = "/* _run_cycle_on_context, with _initialize_context on a cold start. */"
    functions = (TRIAL if trial else "") + enabled() + "\n" + function + "\n#endif\n"
    if trial:
        note.append("trial_commit")
    code = replace_one(code, start, machine_layout.fill(functions) + start)
    can_fail = can_raise(machine_layout)
    if can_fail:
        marker = "    if (!m->started) {"
        code = replace_one(
            code,
            marker,
            machine_layout.fill(
                enabled() + f"\n    if ({test}) return {call};\n#endif\n"
            )
            + marker,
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
        marker = "    m->snapshot = m->ctx;"
        code = replace_one(code, marker, machine_layout.fill("\n".join(lines)) + marker)
        note.append("lazy_checkpoint")
    return code, note

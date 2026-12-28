"""Plan the checked engine's optional shortcuts while retaining cycle rollback."""

from dataclasses import replace

from pyfcstm.render.c_kernel_engine import _EnginePlan

NO_ASPECTS = r"""static int @P@run_leaf_during(@T@Priv *m, @T@Ctx *c, int state)
{
    return @P@run_action(m, c, @P@states[state].during);
}

static int @P@flush_after(@T@Priv *m, @T@Ctx *c, int prefix_scope)
{
    (void)m; (void)c; (void)prefix_scope;
    return 0;
}"""

DIRECT = r"""    /* The entered leaf ends the pass. Any error still aborts the transaction. */
#if !defined(PYFCSTM_OBSERVE_TRANSITION) && @MM@_ARENA_CAPACITY >= @ARENA_CAP@ && @MM@_TRAIL_CAPACITY >= @TRAIL_CAP@
    if (m->trail_size == 0 && t->to >= 0 && @P@is_stoppable(t->to)) {
        return @MM@_K_B_TRUE;
    }
#endif
"""

# A main-stack trial already has a frame and can never start at an empty
# region. Select the row by state, without passing a negative region index
# through the general stack lookup when the compiler inlines the trial.
STATE_CANDIDATES = r"""static void @P@state_candidates(int state, int initial, const int **ids, int *count)
{
    const @T@StateInfo *row = &@P@states[state];
    *ids = initial ? row->initial : row->outgoing;
    *count = initial ? row->initial_count : row->outgoing_count;
}

"""

# A search bounded by the model's acyclic graph still performs trial actions in arena
# copies, including all sibling probes in reverse order. It owns exactly one worklist.
TRIAL = (
    r"""
#if !defined(PYFCSTM_OBSERVE_TRANSITION) && @MM@_ARENA_CAPACITY >= @ARENA_CAP@ && @MM@_TRAIL_CAPACITY >= @TRAIL_CAP@
"""
    + STATE_CANDIDATES
    + r"""static int @P@try_branch(@T@Priv *m, int tid)
{
    int root, answer = @MM@_K_B_FALSE;
    ++m->speculation;
    root = @P@arena_alloc(m, &m->ctx, -1);
    if (root < 0 || @P@execute_transition(m, &m->arena[root].ctx, -1, tid) < 0 || @P@push_work(m, root) != 0) {
        answer = @MM@_K_B_ERR;
        goto done;
    }
    while (m->work_size) {
        int k = m->work[--m->work_size];
        @T@Ctx *candidate = &m->arena[k].ctx;
        @T@Frame *top;
        int s, initial, i, n;
        const int *ids;
        if (candidate->ended) {
            m->ctx = *candidate;
            answer = @MM@_K_B_TRUE;
            goto done;
        }
        top = &candidate->main.frames[candidate->main.size - 1];
        s = top->state;
        if (top->mode == @MM@_K_AFTER_ENTRY) {
            top->mode = @MM@_K_ACTIVE;
            if (@P@is_stoppable(s)) {
                m->ctx = *candidate;
                answer = @MM@_K_B_TRUE;
                goto done;
            }
        }
        initial = top->mode == @MM@_K_INIT_WAIT;
        @P@state_candidates(s, initial, &ids, &n);
        for (i = n - 1; i >= 0; --i) {
            int child, result;
            int ok = @P@check_candidate(m, candidate, -1, ids[i], @MM@_K_V_NONE);
            if (ok == @MM@_K_B_FALSE) continue;
            if (ok != @MM@_K_B_TRUE) {
                answer = @MM@_K_B_ERR;
                goto done;
            }
            /* No sibling needs this node after the last candidate. */
            child = i == 0 ? k : @P@arena_alloc(m, candidate, -1);
            if (child < 0) {
                answer = @MM@_K_B_ERR;
                goto done;
            }
            result = initial ? @P@execute_initial(m, &m->arena[child].ctx, -1, ids[i])
                             : @P@execute_transition(m, &m->arena[child].ctx, -1, ids[i]);
            if (result < 0 || @P@push_work(m, child) != 0) {
                answer = @MM@_K_B_ERR;
                goto done;
            }
        }
    }
done:
    --m->speculation;
    m->arena_top = 0;
    m->work_size = 0;
    return answer;
}
#endif
"""
)

LEAF = r"""
#if !defined(PYFCSTM_OBSERVE_TRANSITION) && @MM@_ARENA_CAPACITY >= @ARENA_CAP@ && @MM@_TRAIL_CAPACITY >= @TRAIL_CAP@
    if (m->started && m->ctx.main.size > 0) {
        int s = m->ctx.main.frames[m->ctx.main.size - 1].state;
        if (@P@is_stoppable(s)) {
            int i;
            const @T@StateInfo *row = &@P@states[s];
            for (i = 0; i < row->outgoing_count; ++i) {
                int tid = row->outgoing[i];
                int ok = @P@check_candidate(m, &m->ctx, -1, tid, @MM@_K_V_NONE);
                int dst = @P@transitions[tid].to;
                if (ok == @MM@_K_B_FALSE) continue;
                if (ok != @MM@_K_B_TRUE) return @MM@_K_O_ERR;
                if (dst >= 0 && @P@is_stoppable(dst)) {
                    if (@P@execute_transition(m, &m->ctx, -1, tid) < 0) return @MM@_K_O_ERR;
                    m->ctx.main.frames[m->ctx.main.size - 1].mode = @MM@_K_ACTIVE;
                } else {
                    @TRIAL_CALL@
                }
                if (m->ctx.ended) return @MM@_K_O_ENDED;
                return @P@flush_after(m, &m->ctx, -1) == 0 ? @MM@_K_O_STABLE : @MM@_K_O_ERR;
            }
            if (@P@run_leaf_during(m, &m->ctx, s) != 0) return @MM@_K_O_ERR;
            return @P@flush_after(m, &m->ctx, -1) == 0 ? @MM@_K_O_STABLE : @MM@_K_O_ERR;
        }
    }
#endif
"""


_UNMOUNTED = """#if !defined(PYFCSTM_OBSERVE_TRANSITION)
    if (!m->hooks) { m->started = 1; return 1; }
#endif
"""


def specialize(layout, *, stable_dispatch):
    plan = _EnginePlan()
    note = []
    if not layout.aspects:
        plan = replace(plan, aspects=NO_ASPECTS + "\n\n", clear_ledger="")
        note.append("empty_aspects")
    if max(layout.plan.main_depth, layout.plan.region_depth + 1) <= 64:
        plan = replace(plan, direct=DIRECT)
        note.append("direct")
    if layout.plan.hooks:
        plan = replace(plan, unmounted=_UNMOUNTED)
        note.append("unmounted_hooks")
    if not stable_dispatch:
        return plan, note
    simple = all(s.is_stoppable or s is layout.root for s in layout.states)
    # With abstract handlers, no trial context can be committed silently if callbacks
    # might run during a continuation. Flat direct edges need no such commit.
    if layout.within_limits and (not layout.plan.hooks or simple):
        if simple and all(
            t.to_state is not None and isinstance(t.to_state, str)
            for _, _, t in layout.ordered
        ):
            call = "return @MM@_K_O_ERR; /* unreachable: no continuation target */"
        elif layout.plan.hooks:
            return plan, note
        else:
            call = """ok = @P@try_branch(m, tid);
                    if (ok == @MM@_K_B_ERR) return @MM@_K_O_ERR;
                    if (ok == @MM@_K_B_FALSE) continue;"""
            plan = replace(plan, helpers=TRIAL)
            note.append("trial_commit")
        plan = replace(plan, before_initial=LEAF.replace("@TRIAL_CALL@", call))
        note.append("stable_dispatch")
    return plan, note

"""A graph-bounded dynamic worklist for the transactional path.

The worklist keeps a copy only at a choice point. Single-child chains mutate one
trial. If probes have visible effects or can fail, all siblings must still be
examined eagerly in reverse order, as in the reference depth-first search.
"""

from string import Template

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import iter_action_items
from pyfcstm.render.c_kernel_engine import _bounded_helpers, _scoped_actions

from .classify import can_raise, region_owner
from .dense import table_integer
from .entry_key import Index, find
from .layout import Unsupported
from .selective import REPLAY, plan_trial
from .speculative import NO_ASPECTS, STATE_CANDIDATES
from .transaction import region_function, stable_function


def helpers(machine_layout, stages, predicate, *, aspects=None):
    """Select only the helper functions required by a bounded traversal."""
    if not stages:
        return _bounded_helpers(None, False)
    if aspects is None:
        aspects = _scoped_actions() if machine_layout.aspects else NO_ASPECTS + "\n\n"
    return _bounded_helpers(aspects, predicate)


def peak_slots(machine_layout, eager):
    edges = {}
    possible = []
    for s, initial, t in machine_layout.ordered:
        if s is machine_layout.root and not initial and not s.is_stoppable:
            continue
        owner = s if initial else s.parent
        target = None
        if t.to_state is EXIT_STATE:
            if s.parent is not None and s.parent is not machine_layout.root:
                target = (s.parent.path, False)
        else:
            dst = owner.substates[t.to_state]
            if dst.is_stoppable:
                edges.setdefault((s.path, initial), []).append(None)
                continue
            target = (dst.path, not dst.is_leaf_state)
        possible.append(target)
        edges.setdefault((s.path, initial), []).append(target)
    sizes = {None: 0}

    def visit(key):
        if key not in sizes:
            group = edges.get(key, [])
            added = (len(group) if eager else 1) if len(group) > 1 else 0
            sizes[key] = added + max(map(visit, group), default=0)
        return sizes[key]

    return max((1 + visit(node) for node in possible), default=0)


_TRIAL = Template(r"""static int @P@try_edge(@T@Priv *m, int tid, int first_initial)
{
    int k = 0, status$history;
    $checkpoint
    m->work[0] = 0;
    ${begin}status = first_initial ? @P@execute_initial(m, &m->arena[0].ctx, -1, tid)
                           : @P@execute_transition(m, &m->arena[0].ctx, -1, tid);
    ${end}if (status < 0) return @MM@_K_B_ERR;
    while (k >= 0) {
        @T@Ctx *candidate = &m->arena[k].ctx;
        @T@Frame *top;
        int state, initial, i, n;
        const int *ids;
        if (candidate->ended) {
            $finish
        }
        top = &candidate->main.frames[candidate->main.size - 1];
        state = top->state;
        if (top->mode == @MM@_K_AFTER_ENTRY) {
            top->mode = @MM@_K_ACTIVE;
            if (@P@is_stoppable(state)) {
                $stable
            }
        }
        initial = top->mode == @MM@_K_INIT_WAIT;
        @P@state_candidates(state, initial, &ids, &n);
        $advance
    }
    return @MM@_K_B_FALSE;
}

static PYFCSTM_GENERATED_UNUSED int @P@try_branch(@T@Priv *m, int tid)
{
    return @P@try_edge(m, tid, 0);
}
""")

_EAGER = Template(r"""if (m->work[k]) { --k; continue; }
        m->work[k] = 1;
        for (i = n - 1; i >= 0; --i) {
            int child, result = @P@check_candidate(m, candidate, -1, ids[i], @MM@_K_V_NONE);
            if (result == @MM@_K_B_FALSE) continue;
            if (result != @MM@_K_B_TRUE) return @MM@_K_B_ERR;
            if (n == 1) {
                child = k;
            } else {
                if (k + 1 >= $slots) return @MM@_K_B_ERR;
                child = ++k;
                m->arena[child].ctx = *candidate;
            }
            m->work[child] = 0;
            result = initial ? @P@execute_initial(m, &m->arena[child].ctx, -1, ids[i])
                             : @P@execute_transition(m, &m->arena[child].ctx, -1, ids[i]);
            if (result < 0) return @MM@_K_B_ERR;
        }""")

_LAZY = Template(r"""for (i = m->work[k]; i < n; ++i) {
            int result = @P@check_candidate(m, candidate, -1, ids[i], @MM@_K_V_NONE);
            if (result == @MM@_K_B_FALSE) continue;
            if (result != @MM@_K_B_TRUE) return @MM@_K_B_ERR;
            if (i + 1 < n) {
                if (k + 1 >= $slots) return @MM@_K_B_ERR;
                m->work[k] = i + 1;
                ++k;
                m->arena[k].ctx = *candidate;
            }
            m->work[k] = 0;
            ${record}result = initial ? @P@execute_initial(m, &m->arena[k].ctx, -1, ids[i])
                             : @P@execute_transition(m, &m->arena[k].ctx, -1, ids[i]);
            ${end}if (result < 0) return @MM@_K_B_ERR;
            break;
        }
        if (i == n) --k;""")


def _trial_body(plan, slots, eager):
    """Fill explicit checkpoints and callback boundaries before emitting a trial."""
    history = record = prefix = ""
    if plan.history:
        history = f", steps[{plan.history}], count = 1;\n    steps[0] = tid"
        prefix = REPLAY
        record = (
            f"if (count >= {plan.history}) return @MM@_K_B_ERR;\n"
            "            steps[count++] = ids[i];\n"
            "            ++m->speculation;\n            "
        )
    advance = (
        _EAGER.substitute(slots=slots)
        if eager
        else _LAZY.substitute(
            slots=slots,
            record=record,
            end="--m->speculation;\n            " if plan.history else "",
        )
    )
    return prefix + _TRIAL.substitute(
        history=history,
        checkpoint=plan.checkpoint(),
        finish=plan.commit(12),
        stable=plan.commit(16),
        begin="++m->speculation;\n    " if plan.history else "",
        end="--m->speculation;\n    " if plan.history else "",
        advance=advance,
    )


_STABLE = Template(r"""static int @P@stable_step(@T@Priv *m, int s)
{
    int i;
    const @T@StateInfo *info = &@P@states[s];
${loop}    if (@P@run_leaf_during(m, &m->ctx, s) != 0) return @MM@_K_O_ERR;
    return @P@flush_after(m, &m->ctx, -1) == 0 ? @MM@_K_O_STABLE : @MM@_K_O_ERR;
}""")

_ROW = Template(r"""        int tid = info->outgoing[i];
        int ok = @P@check_candidate(m, &m->ctx, -1, tid, @MM@_K_V_NONE);
        int dst = @P@transitions[tid].to;
        if (ok == @MM@_K_B_FALSE) continue;
        if (ok != @MM@_K_B_TRUE) return @MM@_K_O_ERR;
        if (dst >= 0 && @P@is_stoppable(dst)) {
            if (@P@execute_transition(m, &m->ctx, -1, tid) < 0) return @MM@_K_O_ERR;
            m->ctx.main.frames[m->ctx.main.size - 1].mode = @MM@_K_ACTIVE;
        } else {
            $attempt
        }
        if (m->ctx.ended) return @MM@_K_O_ENDED;
        return @P@flush_after(m, &m->ctx, -1) == 0 ? @MM@_K_O_STABLE : @MM@_K_O_ERR;
    }
""")


def _stable_loop(index, attempt):
    """Keep a single body for linear, contiguous and partitioned searches."""
    row = _ROW.substitute(attempt=attempt)
    full = "for (i = 0; i < info->outgoing_count; ++i) {\n" + row
    if index is None:
        return "    " + full
    if isinstance(index, Index):
        last = index.first + index.count - 1
        word = table_integer((index.first, last))
        key = index.key.c_expression("@P@pub(m)")
        return f"""    int end = info->outgoing_count;
    i = 0;
    if (s == {index.source}) {{
        @M@Int key = {key};
        if (key < {index.first} || key > {last}) end = 0;
        else {{ i = ({word})key - {index.first}; end = i + 1; }}
    }}
    for (; i < end; ++i) {{
{row}"""
    from .entry_intervals import iterator

    table = iterator(index, "@P@pub(m)").replace("\n", "\n        ")
    return f"""    if (s == {index.source}) {{
        {table}
{row}    }} else {full}"""


START = r"""static int @P@resume_entry(@T@Priv *m)
{
    @T@Ctx *c = &m->ctx;
    @T@Frame *top;
    int i, count, initial;
    const int *ids;
    if (!m->started) {
        c->main.size = 0;
        if (@P@enter_state(m, c, -1, @ROOT_ID@) < 0) return @MM@_K_O_ERR;
    }
    top = &c->main.frames[c->main.size - 1];
    if (top->mode == @MM@_K_AFTER_ENTRY) {
        top->mode = @MM@_K_ACTIVE;
        if (@P@is_stoppable(top->state)) {
            return @P@flush_after(m, c, -1) == 0 ? @MM@_K_O_STABLE : @MM@_K_O_ERR;
        }
    }
    initial = top->mode == @MM@_K_INIT_WAIT;
    @P@state_candidates(top->state, initial, &ids, &count);
    for (i = 0; i < count; ++i) {
        int tid = ids[i];
        int dst = @P@transitions[tid].to;
        int ok = @P@check_candidate(m, c, -1, tid, @MM@_K_V_NONE);
        if (ok == @MM@_K_B_FALSE) continue;
        if (ok != @MM@_K_B_TRUE) return @MM@_K_O_ERR;
        if (dst >= 0 && @P@is_stoppable(dst)) {
            int e = initial ? @P@execute_initial(m, c, -1, tid) : @P@execute_transition(m, c, -1, tid);
            if (e < 0) return @MM@_K_O_ERR;
            c->main.frames[c->main.size - 1].mode = @MM@_K_ACTIVE;
        } else {
            @TRIAL_CALL@
        }
        if (c->ended) return @MM@_K_O_ENDED;
        return @P@flush_after(m, c, -1) == 0 ? @MM@_K_O_STABLE : @MM@_K_O_ERR;
    }
    return @MM@_K_O_FAILED;
}"""

TRIAL_CALL = """ok = @P@try_edge(m, tid, @INIT@);
            if (ok == @MM@_K_B_ERR) return @MM@_K_O_ERR;
            if (ok == @MM@_K_B_FALSE) continue;"""


def dynamic(machine_layout, poll, ranking, budget):
    """Emit a bounded traversal or decline a proof that cannot preserve observations."""
    owner = region_owner(machine_layout)
    if owner is None and not machine_layout.within_limits:
        raise Unsupported("graph budget")
    fallible = can_raise(machine_layout)
    if owner is not None:
        if fallible or (poll and machine_layout.plan.events):
            raise Unsupported("observable group probe")
        code = (
            helpers(machine_layout, True, True)
            + region_function(machine_layout, owner)
            + """\nstatic int @P@run_cycle(@T@Priv *m)
{
    if (@P@flat_group(m) != @MM@_K_O_STABLE) return 0;
    m->started = 1;
    return 1;
}"""
        )
        return machine_layout.fill(code), dict(
            slots=0, snapshot=False, transition_rows=True, features=["flat_region_pass"]
        )
    polling = bool(poll and machine_layout.plan.events)
    eager = fallible or polling
    slots = peak_slots(machine_layout, eager)
    if slots > machine_layout.plan.arena_capacity:
        raise Unsupported("worklist bound")
    root_writes = any(
        s is machine_layout.root and group == "enter"
        for s, group, item in iter_action_items(machine_layout.model)
    )
    if machine_layout.plan.hooks and (fallible or root_writes):
        raise Unsupported("hooks need silent pass")
    snapshot = fallible or root_writes
    code = helpers(machine_layout, True, True) + STATE_CANDIDATES
    features = ["lazy_checkpoint", "acyclic_search"]
    if slots:
        trial = plan_trial(machine_layout, slots, polling, features)
        code += _trial_body(trial, slots, eager)
        features.append("eager_probes" if eager else "ordered_trials")

    def on_attempt(init):
        return (
            TRIAL_CALL.replace("@INIT@", init)
            if slots
            else "return @MM@_K_O_ERR; /* no transient destinations */"
        )

    key = find(machine_layout) if slots else None
    stable, trial = (
        stable_function(machine_layout, ranking, budget) if not key else (None, True)
    )
    if stable is None:
        stable = _STABLE.substitute(loop=_stable_loop(key, on_attempt("0")))
        features.append("table")
        if key:
            features.append("entry_precondition")
    else:
        features.append("static_guard_references")
        assert not trial or slots
    code += stable + "\n" + START.replace("@TRIAL_CALL@", on_attempt("initial")) + "\n"
    lines = [
        "static int @P@run_cycle(@T@Priv *m)",
        "{",
        "    int result;",
        "    int s = m->ctx.main.frames[m->ctx.main.size - 1].state;",
        "    int steady = m->started && @P@is_stoppable(s);",
    ]
    if snapshot:
        lines.append(
            "    " + ("" if fallible else "if (!steady) ") + "m->snapshot = m->ctx;"
        )
    if machine_layout.aspects:
        lines += [
            "    memset(m->ctx.before_done, 0, sizeof(m->ctx.before_done));",
            "    memset(m->ctx.after_pending, 0, sizeof(m->ctx.after_pending));",
        ]
    if machine_layout.plan.hooks:
        lines += ["    m->hooks_live = 1;"]
    lines += ["    result = steady ? @P@stable_step(m, s) : @P@resume_entry(m);"]
    if machine_layout.plan.hooks:
        lines += ["    m->hooks_live = 0;"]
    lines += ["    if (result < 0 || result == @MM@_K_O_FAILED) {"]
    if snapshot:
        lines.append(
            "        " + ("" if fallible else "if (!steady) ") + "m->ctx = m->snapshot;"
        )
    lines += [
        "        if (result < 0) return 0;",
        "        m->delta = 1; return 1;",
        "    }",
        "    m->started = 1;",
        "    return 1;",
        "}",
    ]
    return machine_layout.fill(code + "\n".join(lines)), dict(
        slots=slots,
        snapshot=snapshot,
        features=features,
        fallible=fallible,
        transition_rows=True,
    )

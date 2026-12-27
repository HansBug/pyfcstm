"""Single-owner ordered regions, including guarded completion and shared aspects."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import iter_action_items

from .bounded import helpers
from .classify import can_raise
from .indexed import require
from .scoped_rows import extra_scopes, leaf_actions


def supported(machine_layout, poll):
    owners = [s for s in machine_layout.states if s.regions]
    from .expansion_bounds import simple_parallel

    require(
        len(owners) == 1 and len(machine_layout.plan.regions) > 0,
        "region nesting or count",
    )
    owner = owners[0]
    require(owner.parent is machine_layout.root, "owner position")
    require(
        (
            len(machine_layout.plan.regions) <= 256
            and len(machine_layout.ordered) <= 4096
        )
        or simple_parallel(machine_layout, owner),
        "flat group work",
    )
    from .region_pull import accept

    accept(machine_layout, poll)
    require(not can_raise(machine_layout), "parallel failure path")
    require(
        all(
            s is owner or s.is_stoppable for s in machine_layout.root.substates.values()
        ),
        "top-level nesting",
    )
    init = machine_layout.root.init_transitions
    require(
        len(init) == 1
        and init[0].event is None
        and init[0].guard is None
        and init[0].to_state is not EXIT_STATE,
        "cold predicate",
    )
    for state, group, item in iter_action_items(machine_layout.model):
        if (
            state is machine_layout.root or state.path not in machine_layout.ids
        ) and group in (
            "aspect_before",
            "aspect_after",
        ):
            continue
        if state is owner:
            require(group in ("aspect_before", "aspect_after"), "owner lifecycle")
        else:
            require(
                state is not machine_layout.root
                and state.path in machine_layout.ids
                and state.is_stoppable
                and group in ("enter", "during", "exit"),
                "nonlocal lifecycle",
            )
    for s in machine_layout.root.substates.values():
        for t in s.transitions_from:
            require(
                t.to_state is not EXIT_STATE
                and not (s is owner and t.to_state == s.name),
                "main continuation",
            )
    for r in machine_layout.plan.regions:
        require(all(s.is_stoppable for s in r.substates.values()), "region nesting")
        require(
            len(r.init_transitions) == 1
            and r.init_transitions[0].guard is None
            and r.init_transitions[0].event is None
            and r.init_transitions[0].to_state is not EXIT_STATE,
            "region entry test",
        )
    done = any(
        t.to_state is EXIT_STATE and s is not machine_layout.root
        for s, _, t in machine_layout.ordered
    )
    require(
        max(len(s.transitions_from) for s in machine_layout.states) < 96,
        "outgoing budget",
    )
    require(
        not (
            machine_layout.aspects and done and len(machine_layout.root.substates) > 1
        ),
        "joint shared stages and owner handoff",
    )
    return owner, done


_SHARED = """static int @P@run_leaf_during(@T@Priv *m, @T@Ctx *c, int state)
{
@SKIP@    if (!c->before_done[0]) {
        c->before_done[0] = 1;
        if (@P@run_action(m, c, @P@aspect_before[@OWNER@]) != 0) return -1;
    }
    return @P@run_action(m, c, @P@states[state].during);
}

static int @P@flush_after(@T@Priv *m, @T@Ctx *c, int prefix_scope)
{
    (void)prefix_scope;
    return c->before_done[0] ? @P@run_action(m, c, @P@aspect_after[@OWNER@]) : 0;
}"""


def shared_actions(owner, *, top_level=False, pseudo=False):
    """Run a common owner's aspects once, excluding unrelated main leaves."""
    skip = ""
    if pseudo:
        skip += "    if (@P@is_pseudo[state]) return 0;\n"
    if top_level:
        skip += "    if (@P@scope_parent[state] == @ROOT_ID@) return @P@run_action(m,c,@P@states[state].during);\n"
    return _SHARED.replace("@OWNER@", str(owner)).replace("@SKIP@", skip) + "\n"


def common(machine_layout, owner, dynamic):
    needs = dynamic or bool(machine_layout.plan.hooks)
    aspects = None
    if machine_layout.aspects and needs:
        if extra_scopes(machine_layout, owner):
            aspects = leaf_actions(machine_layout, owner) + "\n"
        else:
            aspects = shared_actions(machine_layout.ids[owner.path])
    return helpers(machine_layout, needs, dynamic, aspects=aspects)


CANDIDATES = """static int @P@choose_candidate(@T@Priv *m, @T@Ctx *c, int s)
{
    const @T@StateInfo *row = &@P@states[s];
    int i;
    for (i = 0; i < row->outgoing_count; ++i) {
        int tid = row->outgoing[i];
        int matched = @P@check_candidate(m, c, -1, tid, @MM@_K_V_NONE);
        if (matched == @MM@_K_B_TRUE) return tid;
        if (matched != @MM@_K_B_FALSE) return -2;
    }
    return -1;
}
"""


FLAT_CYCLE = """static int @P@advance_flat(@T@Priv *m)
{
    @T@Ctx *c = &m->ctx;
    int state = c->main.frames[c->main.size-1].state, region;
    @COUNT@
    if (state == @ROOT_ID@) {
        int tid = @P@states[@ROOT_ID@].initial[0];
        if (@P@execute_initial(m, c, -1, tid) < 0) return 0;
        if (@P@transitions[tid].to != @OWNER@) {
            c->main.frames[1].mode = @MM@_K_ACTIVE;
            return 1;
        }
    } else if (state != @OWNER@) {
        int tid = @P@choose_candidate(m, c, state);
        if (tid == -2) return 0;
        if (tid == -1) return @P@run_leaf_during(m,c,state) == 0;
        if (@P@execute_transition(m,c,-1,tid) < 0) return 0;
        if (@P@transitions[tid].to != @OWNER@) {
            c->main.frames[1].mode = @MM@_K_ACTIVE;
            return 1;
        }
    }
    c->main.frames[1].mode = @MM@_K_ACTIVE;
    c->main.frames[1].plain_before_pending = 0;
    @PREPARE@
    for (region = 0; region < @NR@; ++region) {
        @T@RegionStack *slot = &c->regions[region];
        if (slot->region_mode == @MM@_K_POST_CHILD_EXIT) continue;
        if (slot->size == 0) {
            int tid = @P@regions_info[region].initial[0];
            if (@P@execute_initial(m,c,region,tid) < 0) return 0;
        } else {
            int s = slot->frames[0].state;
            @SELECT@
        }
        if (slot->size) slot->frames[0].mode = @MM@_K_ACTIVE;
    }
    return @P@flush_after(m,c,-1) == 0;
}

static int @P@run_cycle(@T@Priv *m)
{
    int ok;
    m->ctx.before_done[0] = 0;
    m->hooks_live = 1;
    ok = @P@advance_flat(m);
    m->hooks_live = 0;
    if (ok) m->started = 1;
    return ok;
}"""


PLAIN_SELECT = """int tid = @P@choose_candidate(m, c, s);
            if (tid == -2) return 0;
            if (tid < 0) {
                if (@P@run_leaf_during(m,c,s) < 0) return 0;
            } else if (@P@execute_transition(m,c,region,tid) < 0) return 0;"""


COMPLETING_SELECT = """const @T@StateInfo *row = &@P@states[s];
            int i;
            for (i = 0; i < row->outgoing_count; ++i) {
                int tid = row->outgoing[i];
                const @T@Transition *t = &@P@transitions[tid];
                int test = @P@check_candidate(m, c, region, tid, @MM@_K_V_NONE);
                if (test == @MM@_K_B_FALSE) continue;
                if (test != @MM@_K_B_TRUE) return 0;
                if (t->to == -2) {
                    if (remaining == 1) {
                        /* Only the last accepted exit needs a continuation. */
                        @T@Ctx *probe = &m->arena[0].ctx;
                        int viable, next;
                        probe->vars = c->vars;
                        ++m->speculation;
                        viable = @P@run_action(m, probe, row->exit) == 0 && @P@run_action(m, probe, t->effect) == 0;
                        --m->speculation;
                        if (!viable) return 0;
                        next = @P@choose_candidate(m,probe,@OWNER@);
                        if (next == -2) return 0;
                        if (next == -1) continue;
                        if (@P@execute_transition(m,c,region,tid) < 0) return 0;
                        if (@P@execute_transition(m,c,-1,next) < 0) return 0;
                        c->main.frames[1].mode = @MM@_K_ACTIVE;
                        return 1;
                    }
                    --remaining;
                }
                if (@P@execute_transition(m,c,region,tid) < 0) return 0;
                break;
            }
            if (i == row->outgoing_count && @P@run_leaf_during(m,c,s) < 0) return 0;"""


def transactional_group(machine_layout, owner, done):
    code = (
        common(machine_layout, owner, True)
        + CANDIDATES
        + FLAT_CYCLE.replace("@SELECT@", COMPLETING_SELECT if done else PLAIN_SELECT)
    )
    code = code.replace("@COUNT@", "int remaining = 0;" if done else "")
    code = code.replace(
        "@PREPARE@",
        "for (region = 0; region < @NR@; ++region) remaining += c->regions[region].region_mode != @MM@_K_POST_CHILD_EXIT;"
        if done
        else "",
    )
    code = code.replace("@OWNER@", str(machine_layout.ids[owner.path]))
    return machine_layout.fill(code), dict(
        slots=int(done),
        snapshot=False,
        features=["ordered_rows", "last_exit_probe" if done else "immediate_commit"],
        single_scope=True,
    )


def lower_group(machine_layout, poll):
    owner, done = supported(machine_layout, poll)
    from .live_stages import Stages, eligible

    if eligible(machine_layout, owner, done):
        return Stages(machine_layout, owner).compile_rows()
    return transactional_group(machine_layout, owner, done)

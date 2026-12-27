"""Keep a checkpoint around the guarded entry of a parallel state."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import iter_action_items

from .bounded import helpers
from .classify import can_raise
from .forest import unconditional
from .indexed import require
from .ordered import (
    CANDIDATES,
    COMPLETING_SELECT,
    FLAT_CYCLE,
    PLAIN_SELECT,
)


def shape(machine_layout, poll):
    owners = [s for s in machine_layout.states if s.regions]
    require(
        len(owners) == 1
        and owners[0].parent is machine_layout.root
        and 1 <= len(machine_layout.plan.regions) <= 256,
        "single top-level group",
    )
    require(
        not machine_layout.plan.hooks
        and not machine_layout.aspects
        and not can_raise(machine_layout),
        "visible stages or failures",
    )
    require(not (poll and machine_layout.plan.events), "poll order")
    owner = owners[0]
    require(
        len(machine_layout.ordered) <= 4096
        and max(len(s.transitions_from) for s in machine_layout.states) < 96,
        "group limit",
    )
    require(
        all(
            s is owner or s.is_stoppable for s in machine_layout.root.substates.values()
        ),
        "top-level nesting",
    )
    for s, g, item in iter_action_items(machine_layout.model):
        require(
            s is not machine_layout.root
            and s.path in machine_layout.ids
            and (g in ("enter", "exit") or (s.is_stoppable and g == "during")),
            "lifecycle",
        )
    unconditional(machine_layout.root)
    for s in machine_layout.root.substates.values():
        for t in s.transitions_from:
            require(t.to_state is not EXIT_STATE, "main termination")
            if t.to_state == owner.name:
                require(
                    s is not owner and len(s.transitions_from) == 1,
                    "retry with multiple destinations",
                )
    for r in machine_layout.plan.regions:
        require(all(s.is_stoppable for s in r.substates.values()), "local composite")
        require(
            1 <= len(r.init_transitions) <= 16
            and all(t.to_state is not EXIT_STATE for t in r.init_transitions),
            "non-leaf start",
        )
    return owner, any(
        t.to_state is EXIT_STATE and s is not machine_layout.root
        for s, _, t in machine_layout.ordered
    )


DYNAMIC = """static int @P@run_cycle(@T@Priv *m)
{
    int state = m->ctx.main.frames[m->ctx.main.size-1].state;
    int need = state != @OWNER@;
    int result;
    if (!need) {
        int r;
        for (r=0; r<@NR@; ++r) if (@P@region_pending(&m->ctx,r)) { need=1; break; }
    }
    if (need) m->snapshot = m->ctx;
    result = @P@advance_flat(m);
    if (result > 0) { m->started=1; return 1; }
    if (!need) return 0;
    m->ctx=m->snapshot;
    if (result==0) return 0;
    if (state==@ROOT_ID@ || state==@OWNER@) { m->delta=1; return 1; }
    return @P@run_leaf_during(m,&m->ctx,state)==0;
}"""

ENTRY = """const @T@RegionInfo *info = &@P@regions_info[region];
            int i;
            for (i=0; i<info->initial_count; ++i) {
                int ok = @P@check_candidate(m,c,region,info->initial[i],@MM@_K_V_NONE);
                if (ok == @MM@_K_B_FALSE) continue;
                if (ok != @MM@_K_B_TRUE) return 0;
                if (@P@execute_initial(m,c,region,info->initial[i]) < 0) return 0;
                break;
            }
            if (i==info->initial_count) return -1;"""


def trial(machine_layout, owner, done):
    core = FLAT_CYCLE[: FLAT_CYCLE.index("static int @P@run_cycle(")] + DYNAMIC
    core = core.replace("@SELECT@", COMPLETING_SELECT if done else PLAIN_SELECT)
    core = core.replace("@COUNT@", "int remaining=0;" if done else "")
    core = core.replace(
        "@PREPARE@",
        "for (region=0;region<@NR@;++region) remaining+= !@P@region_done(c,region);"
        if done
        else "",
    )
    start = core.index("int tid = @P@regions_info[region].initial[0];")
    end = core.index("\n        } else", start)
    core = core[:start] + ENTRY + core[end:]
    code = (
        helpers(machine_layout, True, True)
        + CANDIDATES
        + core.replace("@OWNER@", str(machine_layout.ids[owner.path]))
    )
    return machine_layout.fill(code), dict(
        snapshot=True,
        slots=int(done),
        features=["guarded_regions", "pending_checkpoint"],
    )


def lower(machine_layout, poll):
    owner, done = shape(machine_layout, poll)
    return trial(machine_layout, owner, done)

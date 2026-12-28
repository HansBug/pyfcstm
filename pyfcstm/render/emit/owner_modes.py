"""Handle guarded entry and mode changes across ordered parallel regions."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.utils import to_c_identifier

from .bounded import helpers
from .classify import FIELD, can_raise
from .forest import RegionTraversal, unconditional
from .indexed import LITERAL, guard_body
from .layout import require
from .ordered import flat_cycle
from .uniform import MEMBER, normal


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
    code = helpers(machine_layout, True, True) + flat_cycle(
        machine_layout.ids[owner.path], done, guarded_entry=(ENTRY, DYNAMIC)
    )
    return machine_layout.fill(code), dict(
        snapshot=True,
        slots=int(done),
        transition_rows=True,
        features=["guarded_regions", "pending_checkpoint"],
    )


def lower(machine_layout, poll):
    owner, done = shape(machine_layout, poll)
    return trial(machine_layout, owner, done)


class Modes:
    def __init__(self, machine_layout, poll, *, parent_probes=False):
        self.l = machine_layout
        require(
            not machine_layout.root.regions
            and not machine_layout.aspects
            and not machine_layout.plan.hooks
            and not can_raise(machine_layout),
            "lifecycle or failure",
        )
        from .region_exit import accept

        accept(machine_layout, poll, parent_probes)
        require(
            0 < len(machine_layout.plan.regions) <= 320
            and len(machine_layout.ordered) < 4096
            and len(machine_layout.states) < 4096,
            "group expansion budget",
        )
        require(
            all(len(s.transitions_from) <= 96 for s in machine_layout.states),
            "wide root",
        )
        unconditional(machine_layout.root)
        self.owners = [s for s in machine_layout.states if s.regions]
        require(
            all(s.parent is machine_layout.root for s in self.owners), "indirect owner"
        )

        self.gates = gates(machine_layout)
        self.indices = {r.path: i for i, r in enumerate(machine_layout.plan.regions)}
        self.done = False
        for s, g, a in iter_action_items(machine_layout.model):
            require(
                s is not machine_layout.root
                and s.path in machine_layout.ids
                and (g in ("enter", "exit") or (s.is_stoppable and g == "during")),
                "shared owner action",
            )
        for s in machine_layout.root.substates.values():
            for t in s.transitions_from:
                require(
                    t.to_state is not EXIT_STATE
                    and (
                        not s.regions
                        or machine_layout.root.substates[t.to_state].is_stoppable
                        or t.to_state in self.gates
                    ),
                    "main continuation",
                )
        for r in machine_layout.plan.regions:
            unconditional(r)
            require(
                all(s.is_stoppable for s in r.substates.values()), "compound branch"
            )
            if any(
                t.to_state is EXIT_STATE
                for s in r.substates.values()
                for t in s.transitions_from
            ):
                self.done = True
        for s in self.owners:
            require(
                2 * len(s.regions) + 8 < min(machine_layout.plan.arena_capacity, 1000),
                "owner work limit",
            )


def transaction(modes):
    machine_layout = modes.l
    code = helpers(machine_layout, True, True) + flat_cycle(
        None, modes.done, gates=bool(modes.gates)
    )
    return machine_layout.fill(code), dict(
        features=["active_group", "owner_probe"],
        slots=int(modes.done),
        snapshot=False,
        transition_rows=True,
    )


def lower_modes(machine_layout, poll):
    return transaction(Modes(machine_layout, poll))


def gates(machine_layout):
    from pyfcstm.model.model import Operation

    result = {}
    for s in machine_layout.root.substates.values():
        if s.is_stoppable or s.regions:
            continue
        require(
            s.is_pseudo and len(s.transitions_from) == 1,
            "complex transient destination",
        )
        t = s.transitions_from[0]
        require(
            t.event is None
            and not t.effects
            and t.to_state is not EXIT_STATE
            and machine_layout.root.substates[t.to_state].is_stoppable,
            "gate must resolve to a terminal leaf",
        )
        require(
            not any(a is s for a, _, _ in iter_action_items(machine_layout.model)),
            "gate action",
        )
        require(
            machine_layout.root.init_transitions[0].to_state != s.name,
            "transient on cold start",
        )
        test = guard_body(machine_layout, t.guard)
        reads = set(FIELD.findall(test))
        for src in machine_layout.root.substates.values():
            for outgoing in src.transitions_from:
                if outgoing.to_state != s.name:
                    continue
                require(src.regions, "transient from an ordinary state")
                require(
                    all(isinstance(op, Operation) for op in outgoing.effects),
                    "conditional gate action",
                )
                writes = {to_c_identifier(op.var_name) for op in outgoing.effects}
                for a, g, fn in iter_action_items(machine_layout.model):
                    if a is src and g == "exit":
                        require(
                            all(
                                isinstance(op, Operation)
                                for op in _resolve(fn).operations
                            ),
                            "conditional owner exit",
                        )
                        writes.update(
                            to_c_identifier(op.var_name)
                            for op in _resolve(fn).operations
                        )
                require(not (reads & writes), "gate depends on earlier actions")
        result[s.name] = (
            test,
            machine_layout.ids[machine_layout.root.substates[t.to_state].path],
        )
    return result


# The proof above makes the second guard independent of the owner actions.
# Probe it before committing the exit. An unresolved restored gate waits for
# a later cycle, while an accepted one is followed in the current cycle.
MATCH = """{
            int dest = @P@transitions[tid].to;
            if (dest < 0 || !@P@is_pseudo[dest]) return tid;
            matched = @P@check_candidate(m, c, -1, @P@states[dest].outgoing[0], @MM@_K_V_NONE);
            if (matched == @MM@_K_B_TRUE) return tid;
        }"""

WAIT = "if (tid == -1 && @P@is_pseudo[state]) { m->delta = 1; return 1; }\n        "

FOLLOW = """
                        if ((unsigned)@P@transitions[next].to >= (unsigned)@NS@) return 0;
                        if (@P@is_pseudo[@P@transitions[next].to]) {
                            int gate = @P@transitions[next].to;
                            if (@P@execute_transition(m,c,-1,@P@states[gate].outgoing[0]) < 0) return 0;
                        }"""


def compile_modes(rows):
    machine_layout = rows.l
    modes = rows.modes
    put = rows.put
    rows.chunks = []
    rows.folded = 0
    put(
        0,
        """static int @P@run_cycle(@T@Priv *fcx)
{
    @M@ *machine = @P@pub(fcx);
    @T@RegionStack *slot;
    int entering=0;
    int source=fcx->ctx.main.frames[fcx->ctx.main.size-1].state;""",
    )
    if modes.done:
        put(1, "int remaining=0;")
    put(1, "(void)machine;")
    put(1, "switch (source) {")
    put(1, "case @ROOT_ID@:")
    rows.main_move(2, machine_layout.root, machine_layout.root.init_transitions[0])
    for state in machine_layout.root.substates.values():
        sid = machine_layout.ids[state.path]
        put(1, f"case {sid}:")
        if state.regions:
            put(2, f"goto group_{sid};")
            continue
        for edge in state.transitions_from:
            put(2, "if (" + rows.test(edge) + ") {")
            rows.main_move(3, state, edge)
            put(2, "}")
        if state.is_pseudo:
            put(2, "fcx->delta=1; return 1;")
        else:
            rows.during(2, state)
            rows.accept(2)
    put(1, "default: return 0;")
    put(1, "}")
    for owner in modes.owners:
        rows.owner = owner
        ids = [modes.indices[r.path] for r in owner.regions.values()]
        put(0, f"group_{machine_layout.ids[owner.path]}:")
        put(1, "fcx->ctx.main.frames[1].mode=@MM@_K_ACTIVE;")
        if modes.done:
            put(1, f"if (entering) remaining={len(ids)};")
            put(1, "else {")
            if ids == list(range(ids[0], ids[0] + len(ids))):
                put(
                    2,
                    f"int r; for (r={ids[0]};r<={ids[-1]};++r) remaining+=fcx->ctx.regions[r].region_mode!=@MM@_K_POST_CHILD_EXIT;",
                )
            else:
                for i in ids:
                    put(
                        2,
                        f"remaining+=fcx->ctx.regions[{i}].region_mode!=@MM@_K_POST_CHILD_EXIT;",
                    )
            put(1, "}")
        for i in ids:
            start = len(rows.output)
            region = machine_layout.plan.regions[i]
            put(1, f"slot = &fcx->ctx.regions[{i}];")
            put(
                1,
                f"if (!entering && slot->region_mode == @MM@_K_POST_CHILD_EXIT) goto finished_{i};",
            )
            put(1, "switch (entering || !slot->size ? -1 : slot->frames[0].state) {")
            put(1, "case -1:")
            rows.row(i, region, None)
            for state in region.substates.values():
                put(1, f"case {machine_layout.ids[state.path]}:")
                rows.row(i, region, state)
            put(1, "default: return 0;")
            put(1, "}")
            put(0, f"finished_{i}:;")
            raw = "\n".join(rows.output[start:])
            del rows.output[start:]
            text = normal(machine_layout, i, raw)
            shape = LITERAL.sub("@NUM@", MEMBER.sub("@FIELD@", text)) if text else None
            rows.chunks.append((i, raw, text, shape))
        RegionTraversal.flush(rows)
        rows.accept(1)
    put(0, "accepted:")
    put(1, "fcx->started=1; return 1;")
    put(0, "}")
    body = "\n".join(rows.output)
    require(len(body) < 360000, "multi-owner code budget")
    features = ["active_group", "specialized_transition_rows"]
    if modes.done:
        features.append("last_exit_undo")
    return machine_layout.fill(helpers(machine_layout, False, False) + body), dict(
        features=features,
        poll_probe="parent" if rows.parent_probe else "",
        slots=0,
        snapshot=False,
        factored=rows.folded,
        undo_fields=rows.peak_undo,
        direct_chars=len(body),
    )

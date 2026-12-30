"""Handle guarded entry and mode changes across ordered parallel regions."""

from ...analysis.layout import require
from ...analysis.owners import Modes, shape
from ..columns.arrays import LITERAL
from ..columns.uniform import MEMBER, normal
from ..requirements import RegionWalk, Requirements
from ..search.bounded import helpers
from .forest import RegionTraversal


def trial(machine_layout, owner, done):
    group = RegionWalk.of(
        machine_layout, owner=machine_layout.ids[owner.path], done=done, guarded=True
    )
    return machine_layout.fill(helpers(machine_layout, True, True)), Requirements(
        snapshot=True, slots=int(done), transition_rows=True, group=group
    )


def lower(machine_layout, poll):
    owner, done = shape(machine_layout, poll)
    return trial(machine_layout, owner, done)


def transaction(modes):
    machine_layout = modes.l
    group = RegionWalk.of(machine_layout, done=modes.done, gates=bool(modes.gates))
    return machine_layout.fill(helpers(machine_layout, True, True)), Requirements(
        slots=int(modes.done), transition_rows=True, group=group
    )


def lower_modes(machine_layout, poll):
    return transaction(Modes(machine_layout, poll))


def compile_modes(rows):
    machine_layout = rows.l
    modes = rows.modes
    put = rows.put
    rows.chunks = []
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
    return machine_layout.fill(
        helpers(machine_layout, False, False) + body
    ), Requirements(
        poll_probe="parent" if rows.parent_probe else "",
    )

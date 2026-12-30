"""Select event storage, polling order and priority among enabled candidates."""

from dataclasses import dataclass

from pyfcstm.dsl import EXIT_STATE


def unique(machine_layout):
    # Called exclusively inside the indexed stable-source case. Each execution
    # runs exactly one of these lists. Reject duplicates within that list.
    for s in machine_layout.states:
        if not s.is_stoppable:
            continue
        ids = [
            machine_layout.plan.event_id(t.event)
            for t in s.transitions_from
            if t.event is not None
        ]
        if len(ids) != len(set(ids)):
            return False
    return bool(machine_layout.plan.events)


def stable_target(owner, t):
    return (
        t.to_state is not EXIT_STATE
        and owner.parent is not None
        and owner.parent.substates[t.to_state].is_stoppable
    )


def ranked_source(layout):
    if layout.plan.regions:
        return None
    rows = [
        (i, s, init, t)
        for i, (s, init, t) in enumerate(layout.ordered)
        if t.event is not None
    ]
    if len(rows) < 4:
        return None
    source = rows[0][1]
    if not source.is_stoppable or len(source.transitions_from) != len(rows):
        return None
    ranks = [-1] * len(layout.plan.events)
    if source.parent is None:
        return None
    for tid, s, initial, t in rows:
        if s is not source or initial or t.guard is not None or not stable_target(s, t):
            return None
        eid = layout.plan.event_id(t.event)
        if ranks[eid] < 0:
            ranks[eid] = tid
    return (layout.ids[source.path], ranks)


@dataclass(frozen=True)
class Packet:
    """One ordered event lookup. Tuples preserve dispatch and diagnostic order."""

    mode: str
    base: int = 0
    ranks: tuple = ()
    sources: tuple = ()
    bounds: tuple = ()
    runs: tuple = ()
    linear: bool = False
    first_only: bool = False
    power_of_two: bool = False


def tune_events(machine_layout, poll, ranking):
    if poll:
        return None, "poll-ordered"
    n = len(machine_layout.plan.events)
    if not n:
        return None, "no-events"
    if ranking:
        ranks = tuple(ranking[1])
        base = min(i for i in ranks if i >= 0)
        if all(e == i + base for i, e in enumerate(ranks)):
            return Packet("rank-linear", base=base), "rank-linear"
        return Packet("rank-table", ranks=ranks), "rank-table"
    mode = "word" if n <= 32 else "singleton-or-bitset"
    return Packet(mode), mode

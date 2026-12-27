"""Event-keyed composite entry. Retain all pull observations on the source."""

from dataclasses import dataclass

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean

from .classify import can_raise


@dataclass
class Key:
    source: int
    first: int
    pairs: list
    rank: object = None


def identify(machine_layout):
    if (
        not machine_layout.within_limits
        or machine_layout.aspects
        or machine_layout.plan.hooks
        or machine_layout.plan.regions
    ):
        return None
    if not (16 <= len(machine_layout.plan.events) <= 4096):
        return None
    wide = [
        s
        for s in machine_layout.states
        if s.is_stoppable and len(s.transitions_from) >= 16
    ]
    if len(wide) != 1:
        return None
    s = wide[0]
    if not 16 <= len(s.transitions_from) <= 512 or can_raise(machine_layout):
        return None
    if any(
        t.event is not None and (initial or a is not s)
        for a, initial, t in machine_layout.ordered
    ):
        return None
    ids = []
    pairs = []
    tids = {id(t): i for i, (_, _, t) in enumerate(machine_layout.ordered)}
    for t in s.transitions_from:
        if t.event is None or t.to_state is EXIT_STATE or isinstance(t.guard, Boolean):
            return None
        ids.append(machine_layout.plan.event_id(t.event))
        owner = s.parent.substates[t.to_state]
        edges = [tids[id(t)]]
        if owner.is_pseudo:
            if len(owner.transitions_from) != 1:
                return None
            onward = owner.transitions_from[0]
            if (
                onward.event is not None
                or onward.to_state is EXIT_STATE
                or isinstance(onward.guard, Boolean)
            ):
                return None
            owner = s.parent.substates[onward.to_state]
            edges.append(tids[id(onward)])
        if owner.is_leaf_state or len(owner.init_transitions) != 1:
            return None
        init = owner.init_transitions[0]
        if (
            init.to_state is EXIT_STATE
            or not owner.substates[init.to_state].is_stoppable
            or isinstance(init.guard, Boolean)
        ):
            return None
        pairs.append(tuple(edges + [tids[id(init)]]))
    rank = None
    if ids != list(range(ids[0], ids[0] + len(ids))):
        if len(ids) != len(set(ids)):
            return None
        rank = [-1] * len(machine_layout.plan.events)
        for k, idx in enumerate(ids):
            rank[idx] = k
    return Key(machine_layout.ids[s.path], ids[0], pairs, rank)


def loop(key, poll):
    n = len(key.pairs)
    first = key.first
    if poll:
        return "for (i=0; i<%d; ++i) {" % n
    if key.rank is not None:
        if len(key.rank) <= 32:
            return "for (i=0; i<%d; ++i) {" % n
        return (
            """static const short ranks[] = {"""
            + ",".join(map(str, key.rank))
            + """};
        int last = %d;
        i=0;
        if (fcx->events.count <= 1u) {
            int event=fcx->events.ids[0];
            if (event < 0 || ranks[event]<0) last=0;
            else { i=ranks[event]; last=i+1; }
        }
        for (; i<last; ++i) {"""
            % n
        )
    return (
        """int last = %d;
        i=0;
        if (fcx->events.count <= 1u) {
            int found=fcx->events.ids[0];
            if (found >= %d && found < %d) { i=found-%d; last=i+1; }
            else last=0;
        }
        for (; i<last; ++i) {"""
        % (n, first, first + n, first)
        if first + n > 32
        else "for (i=0; i<%d; ++i) {" % n
    )

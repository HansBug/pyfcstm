"""One shared event gates many guarded entries. Probe once before the shortlist."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import iter_action_items

from .entry_intervals import analyze
from .layout import Unsupported


def identify(machine_layout):
    if not machine_layout.plan.events or machine_layout.plan.regions:
        return None
    wide = [
        s
        for s in machine_layout.states
        if s.is_pseudo and 7 <= len(s.transitions_from) <= 512
    ]
    if len(wide) != 1:
        return None
    node = wide[0]
    if node.parent is not machine_layout.root or any(
        s is node for s, g, a in iter_action_items(machine_layout.model)
    ):
        return None
    incoming = [
        (tid, s, initial, t)
        for tid, (s, initial, t) in enumerate(machine_layout.ordered)
        if t.to_state == node.name and (s if initial else s.parent) is node.parent
    ]
    if len(incoming) != 1:
        return None
    tid, host, initial, t = incoming[0]
    if (
        initial
        or not host.is_stoppable
        or t.event is None
        or t.guard is not None
        or t.effects
    ):
        return None
    if any(
        s is not host and edge.event is not None
        for s, _, edge in machine_layout.ordered
    ):
        return None
    if any(
        edge is not t
        and (
            edge.to_state is EXIT_STATE
            or not host.parent.substates[edge.to_state].is_stoppable
        )
        for edge in host.transitions_from
    ):
        return None
    try:
        plan = analyze(machine_layout, node)
    except Unsupported:
        # Other continuations retain their full list and eager event semantics.
        return None
    plan.host = machine_layout.ids[host.path]
    plan.prefix = tid
    plan.event = machine_layout.plan.event_id(t.event)
    return plan

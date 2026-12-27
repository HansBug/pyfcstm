"""Eager parent event probes. Model-specific proof prevents exposing live writes."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.render.c_kernel import _resolve, iter_action_items

from .indexed import require


def accept(machine_layout, poll, parent_probes):
    if not (poll and machine_layout.plan.events):
        return
    require(not machine_layout.plan.hooks, "callbacks inside parent search")
    for s, initial, t in machine_layout.ordered:
        if t.event is None:
            continue
        require(
            not initial and not isinstance(t.guard, Boolean),
            "initial poll or dropped guard",
        )
        if s.is_stoppable:
            continue
        require(
            parent_probes and s.regions and s.parent is machine_layout.root,
            "nonlocal poll",
        )
    owners = [
        s
        for s in machine_layout.states
        if s.regions and any(t.event is not None for t in s.transitions_from)
    ]
    if not owners:
        return
    require(len(machine_layout.plan.var_names) <= 12, "trial variable copy budget")
    exits = {
        s.path
        for s, stage, fn in iter_action_items(machine_layout.model)
        if stage == "exit" and _resolve(fn).operations
    }
    for owner in owners:
        needed = {
            machine_layout.plan.event_id(t.event)
            for t in owner.transitions_from
            if t.event is not None
        }
        for r in owner.regions.values():
            for child in r.substates.values():
                for edge in child.transitions_from:
                    if edge.to_state is not EXIT_STATE:
                        continue
                    # If this exit can change variables, only already cached
                    # parent events can be inspected without a second snapshot.
                    if edge.effects or child.path in exits:
                        require(
                            edge.event is not None
                            and needed == {machine_layout.plan.event_id(edge.event)},
                            "parent poll observes trial writes",
                        )


def emit(comp, d):
    if not comp.poll:
        return
    machine_layout = comp.l
    for t in reversed(comp.owner.transitions_from):
        if t.event is not None:
            comp.parent_probe = True
            comp.emit(
                d, "@P@probe_parent(fcx, %d);" % machine_layout.plan.event_id(t.event)
            )

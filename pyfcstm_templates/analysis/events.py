"""Scan local event words in region order for quiet flat banks, without a per-instance worklist."""

from collections import Counter
from dataclasses import dataclass
from typing import Tuple

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import iter_action_items


def ranges(machine_layout):
    if (
        machine_layout.aspects
        or machine_layout.plan.hooks
        or len(machine_layout.root.substates) != 1
    ):
        return
    owner = next(iter(machine_layout.root.substates.values()))
    if len(owner.regions) != len(machine_layout.plan.regions) or owner.transitions_from:
        return
    if any(
        kind not in ("enter", "exit")
        for state, kind, item in iter_action_items(machine_layout.model)
    ):
        return
    used = []
    count = Counter()
    for reg in machine_layout.plan.regions:
        if len(reg.init_transitions) != 1:
            return
        initial = reg.init_transitions[0]
        if (
            initial.guard is not None
            or initial.event is not None
            or initial.to_state is EXIT_STATE
        ):
            return
        if (
            initial.to_state not in reg.substates
            or not reg.substates[initial.to_state].is_stoppable
        ):
            return
        slots = set()
        for state in reg.substates.values():
            if state.is_pseudo:
                if len(state.transitions_from) != 1:
                    return
                edge = state.transitions_from[0]
                if edge.event is not None or edge.to_state is EXIT_STATE:
                    return
                if (
                    edge.to_state not in reg.substates
                    or not reg.substates[edge.to_state].is_stoppable
                ):
                    return
                continue
            if not state.is_stoppable:
                return
            for t in state.transitions_from:
                if t.to_state is EXIT_STATE or t.event is None:
                    return
                slots.add(machine_layout.plan.event_id(t.event))
        used.append(slots)
        count.update(slots)
    private = [sorted(k for k in row if count[k] == 1) for row in used]
    if not private[0] or len(private[0]) > 16:
        return
    width = len(private[0])
    start = private[0][0]
    for i, keys in enumerate(private):
        if keys != list(range(start + i * width, start + (i + 1) * width)):
            return
    common = sorted(k for k, c in count.items() if c >= 2)
    if len(common) > 6:
        return
    return start, width, common


@dataclass(frozen=True)
class RegionScan:
    """One event interval per region, plus any events shared by several regions."""

    first: int
    stride: int
    shared: Tuple[int, ...]
    count: int
    singleton: bool
    guarded: bool
    metered: bool

    @property
    def span(self):
        return self.count * self.stride

    @property
    def cutoff(self):
        return max(7, self.count // 4)

    @property
    def packet_limit(self):
        """One step per slot plus at most two per private event."""
        return (999 - self.count) // 2


def plan_scan(machine_layout, events, *, guarded=False, metered=False):
    """Prove a stable event-to-region mapping for non-polling event sets."""
    n = len(machine_layout.plan.regions)
    if not 8 <= n <= 990 or events not in ("word", "singleton-or-bitset"):
        return None
    model = ranges(machine_layout)
    if model is None:
        return None
    first, width, common = model
    return RegionScan(
        first,
        width,
        tuple(common),
        n,
        events == "singleton-or-bitset",
        guarded,
        metered,
    )

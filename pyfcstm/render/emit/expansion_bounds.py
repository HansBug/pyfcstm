"""Use path and traversal bounds where the raw number of edges overestimates actual work."""

from collections import defaultdict
from functools import lru_cache

from pyfcstm.dsl import EXIT_STATE


def simple_parallel(machine_layout, owner):
    # Called after the flat-owner check. An active region consumes one
    # transition or one during step. The next visit stops at AFTER_ENTRY.
    # Group initialization starts an independent run per region. Reserve
    # headroom for the main stack and any single trial. No owner hand-off.
    branches = len(machine_layout.plan.regions)
    return (
        machine_layout.native_proof
        and not owner.transitions_from
        and not machine_layout.plan.hooks
        and len(machine_layout.states) <= 4096
        and len(machine_layout.ordered) <= 8192
        and branches + 8 < 1000
        and 3 * branches + 12 < machine_layout.plan.arena_capacity
        and all(
            t.to_state is not EXIT_STATE
            for s, initial, t in machine_layout.ordered
            if s is not machine_layout.root
        )
    )


def sequential(machine_layout):
    # Bound the number of possible paths through transient choices. Only unobserved,
    # bounded, ordinary hierarchies qualify for the larger text budget.
    if (
        (not machine_layout.native_proof)
        or not machine_layout.within_limits
        or machine_layout.plan.regions
        or machine_layout.plan.hooks
        or machine_layout.aspects
        or len(machine_layout.ordered) > 12288
        or len(machine_layout.states) > 4096
        or machine_layout.max_work > 64
    ):
        return False
    graph = defaultdict(list)
    for src, initial, t in machine_layout.ordered:
        dest = None
        if t.to_state is EXIT_STATE:
            if src.parent and src.parent is not machine_layout.root:
                dest = (src.parent.path, False)
        else:
            owner = src if initial else src.parent
            if owner is None:
                return False
            target = owner.substates[t.to_state]
            if not target.is_stoppable:
                dest = (target.path, not target.is_leaf_state)
        graph[src.path, initial].append(dest)

    # The separate transient-graph test above has already excluded cycles.
    @lru_cache(None)
    def leaves(node):
        if node is None or node not in graph:
            return 1
        return min(257, sum(leaves(x) for x in graph[node]))

    counts = [leaves(k) for k in graph]
    total = len(machine_layout.states) + 1 + sum(counts)
    return max(counts, default=0) < 256 and total <= 16384


def shallow_dispatch(machine_layout):
    """Admit at most one wide stable source and retain all run-time limits."""
    if (
        not machine_layout.within_limits
        or machine_layout.plan.regions
        or machine_layout.aspects
        or machine_layout.max_work > 12
    ):
        return False
    if (
        len(machine_layout.states) > 2200
        or len(machine_layout.ordered) > 5400
        or machine_layout.plan.main_depth > 6
    ):
        return False
    if any(t.event is not None for s, first, t in machine_layout.ordered):
        return False
    wide = [s for s in machine_layout.states if len(s.transitions_from) > 4]
    return (
        len(wide) == 1
        and wide[0].is_stoppable
        and 7 <= len(wide[0].transitions_from) <= 1025
        and all(len(s.init_transitions) <= 2 for s in machine_layout.states)
    )

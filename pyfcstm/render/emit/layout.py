"""Index states and ordered transitions and bound the work of a cycle."""

from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render import c_kernel as kernel
from pyfcstm.utils import to_c_public_identifier, to_c_public_macro_identifier

from .bank_steps import BankSteps


@dataclass(frozen=True)
class Requirements:
    """Workspace and dispatch constraints proved by one native emitter.

    Each bounded emitter declares its scratch space. Full search keeps the
    ordinary capacity macros. Table and callback choices must be made before
    either translation unit is emitted.
    """

    slots: int = 0
    snapshot: bool = False
    exit_workspace: bool = False
    single_scope: bool = False
    guard_restart: bool = False
    track_region_stack: bool = False
    preflight: bool = False
    transition_rows: bool = False
    share_actions: bool = False
    event_mode: str = ""
    event_words: int = 0
    unique_polls: bool = False
    poll_probe: str = ""
    runtime_steps: bool = False
    bank: Optional[BankSteps] = None


class Unsupported(ValueError):
    """An optimization precondition could not be established."""


def require(test, explanation):
    if not test:
        raise Unsupported(explanation)


class Layout:
    """Number scopes and transitions in template order for a single model."""

    def __init__(self, model, *, walk_regions=False, class_name=None, macro_name=None):
        # A data table can trade flash for a faster lookup. The Python
        # selector uses the narrower topology proof for its hook paths.
        self.plain_columns = False
        self.native_proof = True
        self.model = model
        self.cls = class_name or to_c_public_identifier(
            model.root_state.name, "Machine"
        )
        self.macro = macro_name or to_c_public_macro_identifier(
            model.root_state.name, "_MACHINE"
        )
        self.plan = kernel._Plan(model)
        if walk_regions and self.plan.regions:
            # Python follows the region walk. Native tables place all
            # regions of an owner together, before their nested owners.
            self.plan.regions = list(model.walk_regions())
            self.plan.region_index = {
                r.path: i for i, r in enumerate(self.plan.regions)
            }
        self.values = kernel._fill_values(self.plan, self.cls, self.macro)
        self.states = self.plan.states
        self.root = self.states[0]
        self.ids = self.plan.state_index
        self.ordered = []
        self.aspects = any(
            list(s.list_on_during_aspects(aspect=kind))
            for s in [*self.states, *self.plan.regions]
            for kind in ("before", "after")
        )
        for s in [*self.states, *self.plan.regions]:
            groups = [(True, s.init_transitions)]
            if s.path in self.ids:
                groups.append((False, s.transitions_from))
            for init, group in groups:
                self.ordered.extend((s, init, t) for t in group)
        self.acyclic, self.max_work = self.bound_transient_search()
        self.within_limits = (
            self.acyclic
            and self.plan.main_depth <= 64
            and len(self.states) <= 4096
            and self.max_work + 5 <= self.plan.arena_capacity
            and self.max_work + 5 < 1000
        )

    def fill(self, text):
        return kernel._fill(text, self.values)

    def bound_transient_search(self):
        """Conservative upper bound. Stop at a stable leaf, distinguish enter and exit."""
        if self.plan.regions or len(self.states) > 4096:
            return False, 1001
        # A restored pseudo state can run its own during action and retry
        # without taking an edge. The graph alone cannot bound such a cycle.
        if any(s.is_pseudo and s.on_durings for s in self.states):
            return False, 1001
        edges = {}
        for s, init, t in self.ordered:
            node = (s.path, init)
            dest = None
            if t.to_state is EXIT_STATE:
                if s.parent is not None and s.parent is not self.root:
                    dest = (s.parent.path, False)
            else:
                owner = s if init else s.parent
                if owner is None:
                    return False, 1001
                out = owner.substates[t.to_state]
                if not out.is_stoppable:
                    dest = (out.path, not out.is_leaf_state)
            edges.setdefault(node, []).append(dest)
        cost = {}
        visiting = set()

        def visit(node):
            if node is None:
                return 1
            if node in visiting or len(visiting) > 160:
                raise Unsupported("transient cycle")
            if node in cost:
                return cost[node]
            visiting.add(node)
            # A pseudo-state has both an after-entry and an active position.
            size = 2 + sum(visit(child) for child in edges.get(node, ()))
            visiting.remove(node)
            cost[node] = min(size, 10**9)
            return cost[node]

        try:
            # Only one root candidate is explored at a time; siblings below it can coexist.
            most = max((visit(d) for v in edges.values() for d in v), default=1)
        except Unsupported:
            # visit() found a back-edge: retain the original loop detector.
            return False, 1001
        return True, most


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

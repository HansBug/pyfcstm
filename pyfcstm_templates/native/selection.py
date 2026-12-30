"""Choose a bounded implementation without changing transition priority.

An optimization must prove all its preconditions before returning an engine.
Only ``Unsupported`` declines a candidate. A programming error in an emitter
must propagate when that emitter is used, including for compact headers.
"""

from dataclasses import dataclass, replace
from typing import Optional, Tuple

from ..analysis.classify import can_inline
from ..analysis.event_plan import Packet, ranked_source, tune_events
from ..analysis.layout import Unsupported
from .requirements import Requirements
from .search.bounded import Walk, dynamic
from .search.transaction import transaction


@dataclass(frozen=True)
class Selection:
    """Decision shared by the event emitter, cycle implementation and storage planner."""

    implementation: str
    rejected: Tuple[Tuple[str, str], ...]
    events: Optional[Packet]
    engine: str
    requirements: Requirements
    walk: Optional[Walk] = None

    @property
    def checked(self):
        """Return whether unbounded search requires the complete runtime layout."""
        return self.implementation == "checked"


def _regional_candidates(layout, compact, events):
    from .regions.conditional_errors import lower as checked_rows
    from .regions.forest import lower_forest
    from .regions.live_stages import lower_group
    from .regions.local_graph import lower as local_graph
    from .regions.local_rows import BranchRows
    from .regions.mixed_units import lower as local_groups
    from .regions.owner_modes import lower as guarded_entry
    from .regions.owner_modes import lower_modes
    from .regions.rack_units import lower as nested_groups
    from .regions.regional_dispatch import lower as regional

    # Constant ownership permits one walk even with nested branches. A group
    # under a controller may instead need atomic entry or a final exit probe.
    if layout.root.regions:
        yield "fixed owners", lower_forest
    else:
        yield "branch rows", lambda model, poll: BranchRows(model, poll).compile(events)
    yield "ordered group", lower_group
    if not layout.root.regions:
        yield "controller modes", lower_modes
    yield "guarded entry", guarded_entry
    if not layout.root.regions:
        yield "fixed subtrees", lower_forest
    yield "fallible rows", checked_rows
    yield "local groups", local_groups
    yield "branch graph", lambda model, poll: local_graph(model, poll, events, compact)
    yield "nested groups", nested_groups
    yield "regional dispatch", lambda model, poll: regional(model, poll, compact)


def _sequential_candidates(layout, poll, ranking):
    from .sequential.ordered_poll import ProjectedRows, allowed
    from .sequential.ordered_poll import lower as poll_rows
    from .sequential.sequential_rows import Rows

    if poll or not ranking:
        yield "ordered rows", lambda model, polling: Rows(model, polling).compile()
    if poll and layout.plan.events:
        yield "poll probes", lambda model, polling: poll_rows(model)
    if not poll and not ranking and layout.plan.hooks:

        def projected(model, polling):
            allowed(model)
            return ProjectedRows(model, polling).compile()

        yield "observed rows", projected


def choose(layout, poll, compact):
    """Try eligible engines in priority order and retain the first proven one.

    The indexed form owns its event representation. Later forms share the
    normal ordered event plan. A rejected shape never skips a runtime guard.
    A model whose search cannot be bounded retains the standard capacity,
    loop and depth checks even if compact storage was requested.
    """
    from .search.transaction import plan_search
    from .sequential.indexed import lower

    walk = None
    rejected = []
    inline = can_inline(layout)
    try:
        if not inline:
            raise Unsupported("block-local action binding")
        event_code, engine, facts = lower(layout, poll)
    except Unsupported as error:
        # The indexed emitter needs one bounded input or event domain.
        rejected.append(("indexed rows", str(error)))
    else:
        return Selection("indexed rows", (), event_code, engine, facts, walk)

    ranking = ranked_source(layout)
    event_code, events = tune_events(layout, poll, ranking)
    candidates = (
        _regional_candidates(layout, compact, events)
        if layout.plan.regions
        else _sequential_candidates(layout, poll, ranking)
    )
    for name, emit in candidates if inline else ():
        try:
            engine, facts = emit(layout, poll)
            if facts.runtime_steps and events != "singleton-or-bitset":
                raise Unsupported("counted packet required for step metering")
        except Unsupported as error:
            # A failed topology, effect, callback or size proof needs another engine.
            rejected.append((name, str(error)))
            continue
        break
    else:
        # Try a bounded transactional walk before retaining the full search.
        priority = None if poll else ranking
        name = "bounded search"
        try:
            engine, facts, walk = dynamic(layout, poll, priority, 192)
        except Unsupported as error:
            # Cyclic, deep or observably fallible continuations require checks.
            rejected.append((name, str(error)))
            name = "checked"
            plan = plan_search(transaction(layout, poll, priority), layout)
            engine = layout.fill(plan.emit())
            facts = Requirements(track_region_stack=bool(plan.advance_window))
    facts = replace(facts, event_mode=events)
    return Selection(name, tuple(rejected), event_code, engine, facts, walk)

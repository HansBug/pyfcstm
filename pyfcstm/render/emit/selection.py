"""Choose a bounded implementation without changing transition priority.

An optimization must prove all its preconditions before returning an engine.
Only ``Unsupported`` declines a candidate. A programming error in an emitter
must propagate to the caller, including when rendering just the header.
"""

from dataclasses import dataclass
from typing import Optional, Tuple

from .bank_steps import BankSteps
from .bounded import dynamic
from .event_plan import ranked_source, tune_events
from .layout import Unsupported
from .transaction import transaction


@dataclass(frozen=True)
class Selection:
    """Decision shared by the event emitter, cycle implementation and storage planner."""

    implementation: str
    rejected: Tuple[Tuple[str, str], ...]
    events: str
    engine: str
    requirements: dict
    bank: Optional[BankSteps] = None

    @property
    def checked(self):
        """Return whether unbounded search requires the complete runtime layout."""
        return self.implementation == "checked"


def _regional_candidates(layout, compact, events):
    from .conditional_errors import lower as checked_rows
    from .forest import lower_forest
    from .gated import lower as guarded_entry
    from .local_graph import lower as local_graph
    from .local_rows import BranchRows
    from .mixed_units import lower as local_groups
    from .ordered import lower_group
    from .owner_modes import lower_modes
    from .rack_units import lower as nested_groups
    from .regional_dispatch import lower as regional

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
    from .ordered_poll import ProjectedRows, allowed
    from .ordered_poll import lower as poll_rows
    from .sequential_rows import Rows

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
    from .checkpoint_search import plan_search
    from .indexed import lower

    rejected = []
    try:
        event_code, engine, facts = lower(layout, poll)
    except Unsupported as error:
        # The indexed emitter needs one bounded input or event domain.
        rejected.append(("indexed rows", str(error)))
    else:
        facts["indexed"] = True
        return Selection("indexed rows", (), event_code, engine, facts)

    ranking = ranked_source(layout)
    event_code, events = tune_events(layout, poll, ranking)
    candidates = (
        _regional_candidates(layout, compact, events)
        if layout.plan.regions
        else _sequential_candidates(layout, poll, ranking)
    )
    for name, emit in candidates:
        try:
            engine, facts = emit(layout, poll)
            if facts.get("runtime_steps") and events != "singleton-or-bitset":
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
            engine, facts = dynamic(layout, poll, priority, 192)
        except Unsupported as error:
            # Cyclic, deep or observably fallible continuations require checks.
            rejected.append((name, str(error)))
            name = "checked"
            plan, features = transaction(layout, poll, priority)
            plan = plan_search(plan, layout, features)
            engine = layout.fill(plan.emit())
            facts = dict(
                features=features,
                checked_reason=str(error),
                track_region_stack=bool(plan.advance_window),
            )
    facts.update(events=events, compact=False)
    bank = facts.pop("bank", None)
    return Selection(name, tuple(rejected), event_code, engine, facts, bank)

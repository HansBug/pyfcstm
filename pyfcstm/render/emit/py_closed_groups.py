"""Bound local continuations in non-completing regions with composite children."""

from pyfcstm.dsl import EXIT_STATE

from .typed_operations import all_integer


def closed_regions(layout):
    """A leaf takes one edge, climbs ancestors, then enters one initial path.

    A region never exits and siblings are visited in declaration order. Exclude
    a branching initial path, partial expressions, observations and pseudo states.
    Ordinary leaf guards are validated independently by the predicate emitter.
    """
    if (
        not layout.plan.regions
        or layout.aspects
        or layout.plan.hooks
        or layout.mod_guard
        or len(layout.ordered) + 2 * len(layout.plan.regions) + 8 >= 960
        or not all_integer(layout)
        or any(s.is_pseudo or len(s.path) >= 48 for s in layout.states)
    ):
        return False
    owners = [s for s in layout.states if s.regions]
    if (
        len(owners) != 1
        or owners[0].parent is not layout.root
        or owners[0].transitions_from
    ):
        return False
    owner = owners[0]
    if owner.list_on_durings(aspect="before", with_ids=True):
        return False
    regions = {r.path for r in layout.plan.regions}
    nested = False
    for s in layout.states:
        if s is layout.root or s is owner or s.is_leaf_state:
            continue
        if (
            s.parent is layout.root
            or len(s.init_transitions) != 1
            or len(s.transitions_from) > 1
        ):
            return False
        nested = True
    for s, init, t in layout.ordered:
        # The active owner never exits. The implicit root exit is unreachable.
        if s is layout.root or s.parent is layout.root:
            continue
        if t.to_state is EXIT_STATE:
            if (
                init
                or s.parent is None
                or s.parent.path in regions
                or s.parent is layout.root
            ):
                return False
            if len(s.parent.transitions_from) != 1:
                return False
        if (init or not s.is_leaf_state) and (
            t.guard is not None or t.event is not None
        ):
            return False
    return nested


CLOSED_ENTRY = """        if not self._entered_root or not self._stack or not self._stack[-1].branches:
            return self._checked_cycle(events)
        for branch in self._stack[-1].branches:
            if (
                not branch.stack
                or branch.stack[-1].mode != _ACTIVE
                or not _IS_STOPPABLE[branch.stack[-1].state]
            ):
                return self._checked_cycle(events)
"""

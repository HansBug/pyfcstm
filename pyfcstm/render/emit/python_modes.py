"""Bounded stable-mode programs with local rollback for failed transient paths."""

from .indexed import require
from .layout import Unsupported
from .py_divisor import predicates
from .regional_dispatch import ModeGraph
from .typed_operations import all_integer


def accept_modes(layout):
    # An ordinary cycle begins in a leaf or an ordered group with independent
    # stacks. A completed local frame stays inert. Only the last completing
    # branch can affect the enclosing mode. Its continuation must resolve to
    # a leaf, possibly through one statically checked transient gate.
    if not layout.plan.regions or len(layout.ordered) >= 2400:
        return False
    previous, native_proof = layout.mod_guard, layout.native_proof
    confirmed = False
    try:
        layout.native_proof = True
        layout.mod_guard = predicates(layout, True)
        require(all_integer(layout, True), "action preconditions")
        graph = ModeGraph(layout, False)
        require(not graph.links and graph.max_steps < 860, "nonlocal work")
        require(not layout.root.is_pseudo and not layout.root.is_stoppable, "root type")
        confirmed = True
    except Unsupported as problem:
        # Unsupported is raised for conditional entries, side effects on
        # rejected pseudo prefixes and unbounded or dynamic continuations.
        layout.rejected_modes = str(problem)
    finally:
        layout.native_proof = native_proof
        if not confirmed:
            layout.mod_guard = previous
    if confirmed:
        layout.full_local = True
        layout.py_join = any(s.transitions_from for s in graph.owners)
        layout.py_waiting = ()
        layout.checked_modes = True
    return confirmed


ACTIVE_MODE = """        if self._entered_root and self._stack:
            current = self._stack[-1]
            if _IS_PSEUDO[current.state]:
                return self._checked_cycle(events)
            if current.branches:
                for branch in current.branches:
                    if branch.stack and _IS_PSEUDO[branch.stack[-1].state]:
                        return self._checked_cycle(events)
"""

"""Require a proof that a rejected candidate cannot emit an observable callback."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _resolve, iter_action_items

from .indexed import require
from .layout import Unsupported
from .mixed_units import Groups
from .ordered import supported
from .typed_operations import all_integer


def prepare(machine_layout):
    from .py_divisor import predicates

    initial = machine_layout.mod_guard
    try:
        machine_layout.mod_guard = predicates(machine_layout, True)
        ready = prepare_live(machine_layout)
    finally:
        if not getattr(machine_layout, "py_mixed_guard", False):
            machine_layout.mod_guard = initial
    return ready


def prepare_live(machine_layout):
    if not machine_layout.plan.regions or len(machine_layout.ordered) >= 2400:
        return False
    if not all_integer(machine_layout, True):
        return False
    if not machine_layout.plan.hooks and not any(
        s.is_pseudo
        or (not s.is_stoppable and not s.regions and s is not machine_layout.root)
        for s in machine_layout.states
    ):
        return False
    try:
        try:
            owner, done = supported(machine_layout, False)
            if done:
                require(
                    not machine_layout.aspects
                    and owner.transitions_from
                    and all(
                        t.to_state is not EXIT_STATE
                        and machine_layout.root.substates[t.to_state].is_stoppable
                        for t in owner.transitions_from
                    ),
                    "nonlocal continuation",
                )
                machine_layout.py_join = True
                return True
            waiting = ()
        except Unsupported:
            # A nested branch may include read-only entry guards and literal event combinations.
            proof = Groups(machine_layout, False)
            require(
                not proof.fallible or machine_layout.mod_guard,
                "late errors are observable",
            )
            owner = proof.owner
            waiting = tuple(
                machine_layout.ids[s.path]
                for group in proof.region_states
                for s in group
                if not s.is_stoppable
            )
        require(not owner.transitions_from, "completion path")
        for s, g, item in iter_action_items(machine_layout.model):
            if _resolve(item).is_abstract:
                require(
                    s.is_stoppable and g in ("enter", "during"),
                    "observable candidate prefix",
                )
        for src, init, t in machine_layout.ordered:
            if t.to_state is EXIT_STATE and src is not machine_layout.root:
                require(
                    src.parent.path in machine_layout.ids
                    and src.parent is not machine_layout.root,
                    "group exit",
                )
    except Unsupported:
        # Other hooks keep the established validation-before-notification order.
        return False
    machine_layout.py_mixed_guard = True
    machine_layout.py_waiting = waiting
    return True


def entry_checks(layout):
    """Return only the preconditions for the selected cycle and its restore paths."""
    from .py_closed_groups import CLOSED_ENTRY
    from .python_modes import ACTIVE_MODE

    checks = list(layout.mod_guard) + [
        "self._DFS_STRUCTURAL_DEPTH_LIMIT != 64",
        "self._DFS_STEP_LIMIT != 1000",
    ]
    if layout.mod_guard:
        condition = "(\n            " + "\n            or ".join(checks) + "\n        )"
    else:
        condition = " or ".join(checks)
    parts = [
        f"        if {condition}:\n            return self._checked_cycle(events)\n"
    ]
    if layout.row_observers:
        parts.append("""        if not self._entered_root or not _IS_STOPPABLE[self._stack[-1].state]:
            return self._checked_cycle(events)
""")
    if layout.enclosed:
        parts.append(CLOSED_ENTRY)
    if getattr(layout, "guard_entry", False):
        # Initial entry and restored waiting regions must first be validated silently.
        parts.append("""        if (
            not self._entered_root
            or not self._stack
            or not self._stack[-1].branches
            or any(
                not b.stack or len(b.stack) == 1 and b.stack[0].mode != _POST_CHILD_EXIT
                for b in self._stack[-1].branches
            )
        ):
            return self._checked_cycle(events)
""")
    ids = getattr(layout, "py_waiting", ())
    if ids:
        if getattr(layout, "full_local", False):
            parts.append(f"""        if self._entered_root and self._stack and self._stack[-1].state in {ids!r}:
            return self._checked_cycle(events)
""")
        parts.append(f"""        if self._entered_root and self._stack and self._stack[-1].branches:
            for branch in self._stack[-1].branches:
                if branch.stack and branch.stack[-1].state in {ids!r}:
                    return self._checked_cycle(events)
""")
    if getattr(layout, "checked_modes", False):
        parts.append(ACTIVE_MODE)
    return "".join(parts)

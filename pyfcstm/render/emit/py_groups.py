"""Generate bounded Python per-region programs using the original action helpers."""

from .indexed import require
from .layout import Unsupported
from .typed_operations import all_integer


def validate_regions(rows):
    from .forest import Forest
    from .gated import shape
    from .ordered import supported
    from .owner_modes import Modes

    machine_layout = rows.l
    require(
        machine_layout.plan.regions
        and (machine_layout.live_program or all_integer(machine_layout)),
        "typed parallel operations",
    )
    require(len(machine_layout.ordered) < 2600, "parallel selector budget")
    for _, _, t in machine_layout.ordered:
        if t.guard is not None:
            rows.expr(t.guard)
    rows.gates = {}
    rows.checkpoints = False
    rows.done = False
    if getattr(machine_layout, "py_join", False):
        rows.done = True
    elif (
        machine_layout.enclosed
        or machine_layout.live_program
        or getattr(machine_layout, "mod_guard", ())
    ):
        rows.checkpoints = False
    elif machine_layout.root.regions or (
        len(machine_layout.root.substates) == 1
        and any(
            s.regions and not s.transitions_from
            for s in machine_layout.root.substates.values()
        )
        and not machine_layout.aspects
        and any(
            not child.is_stoppable
            for r in machine_layout.plan.regions
            for child in r.substates.values()
        )
    ):
        Forest(machine_layout, False)
    else:
        try:
            _, rows.done = supported(machine_layout, False)
        except Unsupported:
            # A guarded entry can cancel the whole branch pass.
            try:
                _, rows.done = shape(machine_layout, False)
                rows.checkpoints = True
            except Unsupported:
                # Alternative modes allow lifecycle actions and a pure join gate.
                modes = Modes(machine_layout, False)
                rows.gates = modes.gates
                rows.done = modes.done
    rows.owners = {s.path: s for s in machine_layout.states if s.regions}


CYCLE = """    def _cycle(self, events=None):
@CHECKS@        self._last_cycle_was_delta = False
        active = set(events) if events else ()
        values = self._vars.copy()
        stack = _clone_stack(self._stack)
        self._root_stack = stack
        self._ledger = {}
        if not self._entered_root:
            self._initialize_context(stack, values, active)
        outcome = self._try_rows(stack, values, active)
        if not outcome:
            stack = self._stack
            self._root_stack = stack
            self._ledger = {}
            if self._entered_root and _IS_STOPPABLE[stack[-1].state]:
                values = self._vars.copy()
                self._DURING[stack[-1].state](self, values, False)
            else:
                self._last_cycle_was_delta = True
                self.cycle_count += 1
                return None
        if self._ledger:
            self._flush_after_aspects(values, False)
        self._stack = stack
        self._root_stack = stack
        self._vars = values
        self._entered_root = True
        self._ended = not stack
        self.cycle_count += 1
        return None

    def _finish_branch(self, number, values):
        item = self._ledger.pop(number, None)
        if item and item[1]:
            flush = self._ASPECT_AFTER[number]
            if flush is not None:
                flush(self, values, False)
"""

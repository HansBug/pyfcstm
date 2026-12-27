"""Use the local topology proof for Python hook-bearing hierarchies."""

from pyfcstm.render.c_kernel import iter_action_items

from .indexed import require
from .layout import Unsupported
from .typed_operations import all_integer


def accept(machine_layout):
    if (
        not machine_layout.plan.regions
        or not all_integer(machine_layout, True)
        or machine_layout.mod_guard
        or len(machine_layout.ordered) > 2300
    ):
        return False
    from .local_graph import BranchGraph

    try:
        if len([s for s in machine_layout.states if s.regions]) > 1:
            from .rack_units import OrderedSubtrees

            graph = OrderedSubtrees(machine_layout, False)
            require(len(machine_layout.plan.regions) < 200, "nested work budget")
            machine_layout.full_local = True
            machine_layout.py_waiting = ()
            return True
        graph = BranchGraph(machine_layout, False)
        entry = (
            graph.main is not machine_layout.root
            or graph.conditional
            or bool(graph.stages[graph.owner.path, "during_before"])
        )
        # Region and owner/root scopes are flushed by _finish_branch and
        # _flush_after_aspects respectively. Other scoped epilogues are opaque.
        require(
            not any(
                g.startswith("aspect")
                and s.path in machine_layout.ids
                and s is not graph.owner
                and s is not machine_layout.root
                for s, g, _ in iter_action_items(machine_layout.model)
            ),
            "nonlocal after stages",
        )
        steps = 8
        for i, r in enumerate(machine_layout.plan.regions):
            lengths = []
            for s in [r] + graph.units[i]:
                for path, done in graph.rows(r, s):
                    lengths.append(2 * len(path) + 2)
                    require(not done or s.is_stoppable, "pending exit")
            steps += max(lengths)
        require(steps < 850, "shared work bound")
    except Unsupported:
        # Fallible, cyclic or nonlocal branches keep the reference checked kernel.
        return False
    machine_layout.full_local = True
    machine_layout.guard_entry = entry
    machine_layout.py_join = graph.join is not None
    machine_layout.py_waiting = tuple(
        machine_layout.ids[s.path]
        for s in machine_layout.states
        if not s.is_stoppable and s is not graph.owner and s is not machine_layout.root
    )
    return True


# Trial frames never publish a hook. After a successful choice, replay
# the accepted transition ids in order, with root and local position visible.
PROBE = """    def _finish_local_path(self, stack, values, events, tid, selected, left, parent):
        self._TAKE[tid](self, stack, values, True)
        selected.append(tid)
        frame = stack[-1]
        if _IS_REGION[frame.state] and frame.mode == _POST_CHILD_EXIT:
            if left != 1:
                return (2, ())
            owner = [_Frame(parent[-1].state, _POST_CHILD_EXIT)]
            for test, edge, kind in self._ORDINARY[owner[0].state]:
                if test is not None and not test(self, values, events):
                    continue
                if kind == 0:
                    return (3, (edge,))
                tail = []
                if self._finish_local_path(
                    _clone_stack(owner), values.copy(), events, edge, tail, 0, None
                ):
                    return (3, tuple(tail))
            selected.pop()
            return None
        if frame.mode == _AFTER_ENTRY:
            frame.mode = _ACTIVE
            if _IS_STOPPABLE[frame.state]:
                return (1, ())
        table = self._INITIALS if frame.mode == _INIT_WAIT else self._ORDINARY
        for test, edge, kind in table[frame.state]:
            if test is not None and not test(self, values, events):
                continue
            if kind == 0:
                selected.append(edge)
                return (1, ())
            chosen = self._finish_local_path(
                _clone_stack(stack), values.copy(), events, edge, selected, left, parent
            )
            if chosen is not None:
                return chosen
        selected.pop()
        return None
"""


RESOLVE = """            selected = []
            before = self._ledger
            self._ledger = self._copy_ledger(before) if before else {}
            try:
                chosen = self._finish_local_path(
                    _clone_stack(stack), values.copy(), events, tid, selected, left, parent
                )
            finally:
                self._ledger = before
            if chosen is not None:
                status, onward = chosen
                for edge in selected:
                    self._TAKE[edge](self, stack, values, False)
                    if stack[-1].mode == _AFTER_ENTRY:
                        stack[-1].mode = _ACTIVE
                if status == 3:
                    parent[-1].mode = _POST_CHILD_EXIT
                    for edge in onward:
                        self._TAKE[edge](self, parent, values, False)
                    parent[-1].mode = _ACTIVE
                return status
"""

"""Emit ordered leaf steps for active nested regions without completion edges."""

from pyfcstm.dsl import EXIT_STATE


def leaf_choices(layout):
    """Fold pure event prefixes only. A guard must see the same preceding actions."""
    import json

    def enabled(state, j, edge):
        predicates = []
        if edge.event is not None:
            predicates.append(json.dumps(edge.event.path_name) + " in events")
        if edge.guard is not None:
            predicates.append(
                f"self._guard_transition_state_{layout.ids[state.path]}_{j}(values)"
            )
        return " and ".join(predicates) or "True"

    def stable(s):
        return s.is_stoppable and s.is_leaf_state

    tids = {
        id(t): i for i, (src, initial, t) in enumerate(layout.ordered) if not initial
    }
    reached = []
    programs = []
    dispatch = []
    for sid, s in enumerate(layout.states):
        if not stable(s) or s.parent is None:
            continue
        method = f"_leaf_choice_{sid}"
        lines = [f"    def {method}(self, local, values, events):"]
        folded = 0
        for j, t in enumerate(s.transitions_from, 1):
            if t.to_state is EXIT_STATE:
                break
            child = s.parent.substates[t.to_state]
            gate = enabled(s, j, t)
            if stable(child):
                lines.extend(
                    [f"        if {gate}:", f"            return {tids[id(t)]}, None"]
                )
                continue
            if (
                not child.is_pseudo
                or not child.is_leaf_state
                or t.effects
                or s.list_on_exits()
                or child.list_on_enters()
                or child.list_on_durings()
                or child.list_on_exits()
                or len(child.transitions_from) != 1
                or len(layout.plan.regions) > 235
            ):
                break
            step = child.transitions_from[0]
            if step.to_state is EXIT_STATE or not stable(
                s.parent.substates[step.to_state]
            ):
                break
            choice = f"return {tids[id(t)]}, {tids[id(step)]}"
            folded += 1
            lines.extend(
                [
                    f"        if {gate}:",
                    f"            if self._PICK_OUT[{layout.ids[child.path]}](self, local, values, events, None) is not None:",
                    f"                {choice}",
                ]
            )
        else:
            reached.append(sid)
            if folded:
                lines.append("        return None, None")
                programs.append("\n".join(lines))
                dispatch.append(f"        {sid}: {method},")
    dispatch = ["    _LEAF_PAIRS = {", *dispatch, "    }"]
    return reached, len(programs), "\n\n".join(programs + ["\n".join(dispatch)]) + "\n"


def active_leaves(layout):
    """Each active region executes one leaf step or one bounded child group.

    Even a self transition enters AFTER_ENTRY and stops. Validation of arithmetic
    is retained before a hook can be called. A late expression failure cannot
    publish a new stack, partial variable values or callbacks.
    """
    if (
        not layout.plan.regions
        or len(layout.plan.regions) > 360
        or layout.aspects
        or any(len(s.path) > 40 for s in layout.states)
    ):
        return "", {}
    leaves, pairs, decisions = leaf_choices(layout)
    if not leaves or len(leaves) > 4000:
        return "", {}
    before = ""
    if layout.plan.hooks:
        before = """        self._step_group(stack, values, active, True)
        stack = _clone_stack(self._stack)
        values = self._vars.copy()
        self._ledger = {}
"""
    indices = repr(tuple(leaves))
    if len(indices) > 80:
        indices = "(\n" + "".join(f"            {i},\n" for i in leaves) + "        )"
    if len(indices) + len("    _LOCAL_LEAVES = frozenset()") > 88:
        indices = "\n        " + indices + "\n    "
    program = BODY.replace("@LEAVES@", indices).replace("@PREVIEW@", before)
    if pairs:
        program = decisions + "\n" + program
    else:
        program = "    _LEAF_PAIRS = {}\n\n" + program
    return program, dict(
        conditional_leaves=pairs,
        mode="active_leaves",
        terminal_count=len(leaves),
        checked_entry=True,
        silent_validation=bool(layout.plan.hooks),
        shared_terminal=not pairs,
    )


BODY = """    _LOCAL_LEAVES = frozenset(@LEAVES@)

    def _local_group(self, frame):
        if frame.mode != _ACTIVE or not frame.branches:
            return False
        for branch in frame.branches:
            if not branch.stack:
                return False
            top = branch.stack[-1]
            if top.branches is not None:
                if not self._local_group(top):
                    return False
            elif top.mode != _ACTIVE or top.state not in self._LOCAL_LEAVES:
                return False
        return True

    def _step_group(self, stack, values, events, silent):
        for branch in stack[-1].branches:
            local = branch.stack
            frame = local[-1]
            if frame.branches is not None:
                self._step_group(local, values, events, silent)
                continue
            state = frame.state
            pick = self._LEAF_PAIRS.get(state)
            if pick is None:
                tid = self._PICK_OUT[state](self, local, values, events, None)
                final = None
            else:
                tid, final = pick(self, local, values, events)
            if tid is None:
                self._DURING[state](self, values, silent)
            else:
                self._TAKE[tid](self, local, values, silent)
                local[-1].mode = _ACTIVE
                if final is not None:
                    self._TAKE[final](self, local, values, silent)
                    local[-1].mode = _ACTIVE

    def _cycle(self, events=None):
        if (
            not self._entered_root
            or not self._stack
            or not self._normal_limits()
            or not self._local_group(self._stack[-1])
        ):
            return self._checked_cycle(events)
        self._last_cycle_was_delta = False
        active = set(events) if events else ()
        self._ledger = {}
        stack = _clone_stack(self._stack)
        values = self._vars.copy()
@PREVIEW@        self._root_stack = stack
        self._step_group(stack, values, active, False)
        self._stack = stack
        self._vars = values
        self.cycle_count += 1
        return None
"""

"""Only accepted transition ids are replayed with live abstract actions."""

LOCAL_EXIT = """            if kind == 2:
                trial = values.copy()
                self._TAKE[tid](self, _clone_stack(stack), trial, True)
                for test, onward, _ in self._ORDINARY[parent[-1].state]:
                    if test is None or test(self, trial, events):
                        self._TAKE[tid](self, stack, values, False)
                        parent[-1].mode = _POST_CHILD_EXIT
                        self._TAKE[onward](self, parent, values, False)
                        parent[-1].mode = _ACTIVE
                        return 3
                continue
"""


SEARCH = """    def _decide_transient(self, stack, values, events, tid, result):
        self._TAKE[tid](self, stack, values, True)
        result.append(tid)
        if not stack:
            return True
        frame = stack[-1]
        if frame.mode == _AFTER_ENTRY:
            frame.mode = _ACTIVE
            if _IS_STOPPABLE[frame.state]:
                return True
        candidates = self._INITIALS if frame.mode == _INIT_WAIT else self._ORDINARY
        for guard, child, kind in candidates[frame.state]:
            if guard and not guard(self, values, events):
                continue
            if kind == 0:
                result.append(child)
                return True
            if self._decide_transient(
                _clone_stack(stack), values.copy(), events, child, result
            ):
                return True
        result.pop()
        return False
"""


CHOOSE = """            selected = []
            if self._decide_transient(
                _clone_stack(stack), values.copy(), events, tid, selected
            ):
                for chosen in selected:
                    self._TAKE[chosen](self, stack, values, False)
                    if stack and stack[-1].mode == _AFTER_ENTRY:
                        stack[-1].mode = _ACTIVE
                return 1
"""

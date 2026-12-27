"""Specialize dynamic transition candidates. Checkpoint only a fallible continuation."""

from collections import defaultdict
from json import dumps

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.model.expr import BinaryOp, Integer, UnaryOp, Variable

from .indexed import require
from .py_groups import CYCLE, validate_regions
from .python_predicates import emit_guard
from .typed_operations import all_integer


class Rows:
    def expr(self, x):
        if isinstance(x, (Integer, Boolean)):
            return repr(x.value)
        if isinstance(x, UnaryOp) and isinstance(x.x, Integer) and x.op in ("+", "-"):
            return x.op + str(x.x.value)
        if isinstance(x, Variable):
            require(x.name.isidentifier(), "input name requires escaping")
            if x.name in self.l.model.inputs:
                return f"self.get_input_{x.name}()"
            if x.name in self.l.model.parameters:
                return f"self.get_param_{x.name}()"
            require(x.name in self.l.model.persistent_variables, "temporary binding")
            return f'values["{x.name}"]'
        require(isinstance(x, BinaryOp), "compound or fallible expression")
        require(
            x.op
            in (
                "+",
                "-",
                "*",
                "==",
                "!=",
                "<",
                "<=",
                ">",
                ">=",
                "&&",
                "||",
                "&",
                "|",
                "^",
            )
            or x.op == "%"
            and (
                (isinstance(x.y, Integer) and x.y.value > 0)
                or bool(getattr(self.l, "mod_guard", ()))
            ),
            "fallible operator",
        )
        lhs = self.expr(x.x)
        rhs = self.expr(x.y)
        require(len(lhs) + len(rhs) < 3600, "scalar dependency budget")
        op = {"&&": "and", "||": "or"}.get(x.op, x.op)
        return "(" + lhs + " " + op + " " + rhs + ")"

    def predicate(self, node, conjunction=False):
        """Preserve short-circuit order, including disjunctions inside a conjunction."""
        if isinstance(node, BinaryOp) and node.op in ("&&", "||"):
            joint = node.op == "&&"
            lhs = self.predicate(node.x, joint)
            rhs = self.predicate(node.y, joint)
            require(len(lhs) + len(rhs) < 3600, "predicate expression budget")
            text = lhs + (" and " if joint else " or ") + rhs
            return "(" + text + ")" if conjunction and not joint else text
        text = self.expr(node)
        # Every binary root is wrapped by expr(). The children retain their
        # own parentheses, including bitwise operands and comparisons.
        return text[1:-1] if isinstance(node, BinaryOp) else text

    def __init__(self, machine_layout):
        self.l = machine_layout
        machine_layout.row_observers = bool(
            machine_layout.plan.hooks
            and not machine_layout.plan.regions
            and machine_layout.max_work <= 90
            and all_integer(machine_layout, True)
        )
        require(
            machine_layout.live_program
            or machine_layout.row_observers
            or all_integer(machine_layout),
            "observable or non-integer execution",
        )
        if machine_layout.plan.regions:
            validate_regions(self)
        else:
            require(
                machine_layout.within_limits
                and machine_layout.max_work < 900
                and not machine_layout.aspects,
                "cyclic or non-local choices",
            )
            require(
                not machine_layout.root.is_stoppable
                and (
                    len(machine_layout.ordered) <= 2600 or machine_layout.long_program
                ),
                "entry or table bound",
            )
        self.choices = defaultdict(list)
        self.calls = 0

    def table(self):
        machine_layout = self.l
        states = list(machine_layout.states) + list(machine_layout.plan.regions)
        indices = {s.path: i for i, s in enumerate(states)}
        tests = []
        for tid, (s, init, t) in enumerate(machine_layout.ordered):
            require(not (t.to_state is EXIT_STATE and init), "initial termination")
            kind = 0
            if t.to_state is EXIT_STATE:
                if s.parent and s.parent.path not in machine_layout.ids:
                    kind = 2
                else:
                    kind = 1
            else:
                owner = s if init else s.parent
                target = owner.substates[t.to_state]
                if not target.is_stoppable:
                    kind = (
                        3
                        if target.regions and not getattr(self, "checkpoints", False)
                        else 1
                    )
            factors = []
            if t.event is not None:
                factors.append(dumps(t.event.path_name) + " in events")
            if t.guard is not None:
                factors.append(self.predicate(t.guard, conjunction=bool(factors)))
            if factors:
                test = "_candidate_" + str(tid)
                tests.append(
                    "    def "
                    + test
                    + "(self, values, events):\n"
                    + emit_guard(factors)
                )
            else:
                test = "None"
            self.choices[indices[s.path], bool(init)].append(
                "(%s, %d, %d)" % (test, tid, kind)
            )
            self.calls += 1

        def section(initial):
            rows = []
            for i in range(len(states)):
                entries = self.choices[i, initial]
                if not entries:
                    rows.append("        (),")
                elif len(entries) == 1:
                    rows.append("        (" + entries[0] + ",),")
                else:
                    rows.append(
                        "        (\n"
                        + "".join("            " + item + ",\n" for item in entries)
                        + "        ),"
                    )
            return "(\n" + "\n".join(rows) + "\n    )"

        tests.append(
            "    _ORDINARY = " + section(False) + "\n    _INITIALS = " + section(True)
        )
        return "\n\n".join(tests)

    def compile(self):
        machine_layout = self.l
        from .py_index import ordered_prefilter

        from .py_local_paths import PROBE, RESOLVE
        from .py_probe_callbacks import CHOOSE, LOCAL_EXIT, SEARCH
        from .py_regions_live import entry_checks

        tables, pre = ordered_prefilter(self)
        probe = ""
        continuation = CHECKPOINT
        if getattr(machine_layout, "full_local", False):
            probe, continuation = PROBE, RESOLVE
        elif machine_layout.row_observers:
            probe, continuation = SEARCH, CHOOSE
        elif getattr(machine_layout, "py_join", False):
            continuation = LOCAL_EXIT + CHECKPOINT
        dynamic = DYNAMIC.replace("@PREFILTER@", pre + "\n" if pre else "").replace(
            "@CONTINUATION@", continuation
        )
        cycle = CYCLE.replace("@CHECKS@", entry_checks(machine_layout))
        sections = (probe, self.table(), tables, dynamic, cycle)
        body = "\n\n".join(section.rstrip() for section in sections if section)
        require(
            len(body) < (2200000 if self.l.long_program else 700000),
            "large candidate program",
        )
        return body, dict(mode="checkpoint_rows", indexed=bool(pre), edges=self.calls)


DYNAMIC = """    def _try_rows(self, stack, values, events, left=0, parent=None):
        if not stack:
            return 1
        frame = stack[-1]
        sid = frame.state
        if frame.mode == _AFTER_ENTRY:
            frame.mode = _ACTIVE
            if _IS_STOPPABLE[sid]:
                return 1
        if frame.branches is not None and frame.mode != _POST_CHILD_EXIT:
            frame.mode = _ACTIVE
            frame.plain_before_pending = False
            count = sum(branch.status != "done" for branch in frame.branches)
            for branch in frame.branches:
                local = branch.stack
                if local and len(local) == 1 and local[0].mode == _POST_CHILD_EXIT:
                    continue
                if not local:
                    local.append(_Frame(branch.region, _INIT_WAIT))
                result = self._try_rows(local, values, events, count, stack)
                if result == 3:
                    return 1
                if result == 2:
                    count -= 1
                if not result:
                    return 0
                if self._ledger:
                    self._finish_branch(branch.region, values)
            return 1
        initial = frame.mode == _INIT_WAIT
        options = self._INITIALS[sid] if initial else self._ORDINARY[sid]
@PREFILTER@        for guard, tid, kind in options:
            if guard and not guard(self, values, events):
                continue
            if kind == 0:
                self._TAKE[tid](self, stack, values, False)
                stack[-1].mode = _ACTIVE
                return 1
            if kind == 3:
                self._TAKE[tid](self, stack, values, False)
                return self._try_rows(stack, values, events)
            if kind == 2 and left > 1:
                self._TAKE[tid](self, stack, values, False)
                return 2
@CONTINUATION@        if _IS_STOPPABLE[sid]:
            self._DURING[sid](self, values, False)
            return 1
        return 0
"""


CHECKPOINT = """            prior = _clone_stack(stack)
            old_values = values.copy()
            before = self._copy_ledger(self._ledger) if self._ledger else {}
            self._TAKE[tid](self, stack, values, False)
            if kind == 2:
                previous_mode = parent[-1].mode
                parent[-1].mode = _POST_CHILD_EXIT
                if self._try_rows(parent, values, events):
                    return 3
                parent[-1].mode = previous_mode
            elif self._try_rows(stack, values, events, left, parent):
                return 1
            stack[:] = prior
            values.clear()
            values.update(old_values)
            self._ledger = before
"""

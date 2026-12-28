"""Describe Python candidate rows, continuation checks and active leaf pairs."""

from json import dumps
from typing import NamedTuple

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.model.expr import BinaryOp, Integer, UnaryOp, Variable

from .classify import all_integer
from .layout import Unsupported, require
from .python_index import ordered_prefilter
from .python_predicates import if_statement


class LeafPlan(NamedTuple):
    """The literal set of eligible states and any two-step choices by state."""

    indices: str
    pairs: dict


def leaf_choices(layout):
    """Fold pure event prefixes only. A guard must see the same preceding actions."""

    def enabled(state, j, edge):
        predicates = []
        if edge.event is not None:
            predicates.append(dumps(edge.event.path_name) + " in events")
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
    pairs = {}
    for sid, s in enumerate(layout.states):
        if not stable(s) or s.parent is None:
            continue
        choices = []
        for j, t in enumerate(s.transitions_from, 1):
            if t.to_state is EXIT_STATE:
                break
            child = s.parent.substates[t.to_state]
            gate = enabled(s, j, t)
            if stable(child):
                choices.append((gate, tids[id(t)], None, None))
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
            choices.append((gate, tids[id(t)], layout.ids[child.path], tids[id(step)]))
        else:
            reached.append(sid)
            if any(step is not None for _, _, _, step in choices):
                pairs[sid] = choices
    return reached, pairs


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
        return None
    leaves, pairs = leaf_choices(layout)
    if not leaves or len(leaves) > 4000:
        return None
    indices = repr(tuple(leaves))
    if len(indices) > 80:
        indices = "(\n" + "".join(f"            {i},\n" for i in leaves) + "        )"
    if len(indices) + len("    _LOCAL_LEAVES = frozenset()") > 88:
        indices = "\n        " + indices + "\n    "
    return LeafPlan(indices, pairs)


def needs_checkpoint(machine_layout):
    """Require a checkpoint if guarded entry can cancel an entire branch pass."""
    from .forest import Forest
    from .ordered import supported
    from .owner_modes import Modes, shape

    require(
        machine_layout.plan.regions
        and (machine_layout.live_program or all_integer(machine_layout)),
        "typed parallel operations",
    )
    require(len(machine_layout.ordered) < 2600, "parallel selector budget")
    if (
        getattr(machine_layout, "py_join", False)
        or machine_layout.enclosed
        or machine_layout.live_program
        or machine_layout.mod_guard
    ):
        return False
    if machine_layout.root.regions or (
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
        return False
    try:
        supported(machine_layout, False)
    except Unsupported:
        # A guarded entry can cancel the whole branch pass.
        try:
            shape(machine_layout, False)
        except Unsupported:
            # Modes validates lifecycle actions and the final join gate.
            Modes(machine_layout, False)
        else:
            return True
    return False


class Rows:
    """Ordered transition and guard data consumed by the Python components."""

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
        self.checkpoints = False
        if machine_layout.plan.regions:
            self.checkpoints = needs_checkpoint(machine_layout)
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
        self.tables, self.prefilter = ordered_prefilter(self)
        self.mod_guard = machine_layout.mod_guard
        self.enclosed = machine_layout.enclosed
        self.local = getattr(machine_layout, "full_local", False)
        self.observers = machine_layout.row_observers
        self.join = getattr(machine_layout, "py_join", False)
        self.waiting = getattr(machine_layout, "py_waiting", ())
        self.checked_modes = getattr(machine_layout, "checked_modes", False)
        self.guard_entry = getattr(machine_layout, "guard_entry", False)
        self.guards = []
        self._build_tables()

    def _build_tables(self):
        machine_layout = self.l
        states = list(machine_layout.states) + list(machine_layout.plan.regions)
        indices = {s.path: i for i, s in enumerate(states)}
        self.initial = [[] for _ in states]
        self.ordinary = [[] for _ in states]
        # Bound the variable part before rendering. Include indentation and
        # method signatures, and reserve room for both continuation helpers.
        size = 16384 + len(self.tables) + len(self.prefilter) + 48 * len(states)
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
                    kind = 3 if target.regions and not self.checkpoints else 1
            factors = []
            if t.event is not None:
                factors.append(dumps(t.event.path_name) + " in events")
            if t.guard is not None:
                if machine_layout.plan.regions:
                    # Validate the whole expression budget before splitting predicates.
                    self.expr(t.guard)
                factors.append(self.predicate(t.guard, conjunction=bool(factors)))
            if factors:
                test = "_candidate_" + str(tid)
                condition = if_statement(" and ".join(factors), 8)
                self.guards.append((tid, condition))
                size += len(condition) + 112
            else:
                test = "None"
            table = self.initial if init else self.ordinary
            table[indices[s.path]].append((test, tid, kind))
            size += 48
        require(
            size < (2200000 if machine_layout.long_program else 700000),
            "large candidate program",
        )

"""Test action effects, integer operations and region shapes for safe specialization."""

import re

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean, Operation
from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.model.model import IfBlock
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import render_c_action_body, render_c_condition_body

from .event_plan import stable_target
from .layout import require

FIELD = re.compile(r"\bscope->([A-Za-z_0-9]+)")
ASSIGN = re.compile(r"\bscope->([A-Za-z_0-9]+) = (?!=)")


def may_fail(body):
    # Literal shifts in range and positive decimal divisors cannot trigger
    # the renderer's checks. Leave those checks intact in the emitted C.
    body = re.sub(
        r"(?m)^([ ]+)if \(\((?:[0-9]|[1-5][0-9]|6[0-3])\) < 0\) \{\n(?:\1    [^\n]*\n)+\1\}$",
        "",
        body,
    )
    body = re.sub(
        r"(?m)^([ ]+)if \(\([1-9][0-9]{0,7}\) == 0\) \{\n(?:\1    [^\n]*\n)+\1\}$",
        "",
        body,
    )
    return "_FAILURE;" in body


def touched(ops):
    for op in ops:
        if isinstance(op, IfBlock):
            for branch in op.branches:
                yield from touched(branch.statements)
        else:
            require(isinstance(op, Operation), "unrecognized exit action")
            yield op.var_name


def can_inline(layout):
    """Keep actions with local bindings in their own C function scope."""
    fields = layout.model.persistent_variables
    for scope, stage, item in iter_action_items(layout.model):
        action = _resolve(item)
        if not action.is_abstract and any(
            name not in fields for name in touched(action.operations)
        ):
            return False
    return all(
        name in fields for _, _, t in layout.ordered for name in touched(t.effects)
    )


def can_raise(machine_layout):
    def fallible(ops):
        return bool(ops) and may_fail(
            render_c_action_body(
                ops,
                machine_layout.model.defines,
                machine_layout.cls,
                machine_layout.macro,
            )
        )

    for s, g, a in iter_action_items(machine_layout.model):
        item = _resolve(a)
        if not item.is_abstract and fallible(item.operations):
            return True
    for _, _, t in machine_layout.ordered:
        if t.guard is not None and may_fail(
            render_c_condition_body(
                t.guard,
                machine_layout.model.defines,
                machine_layout.cls,
                machine_layout.macro,
                "transition guard",
            )
        ):
            return True
        if fallible(t.effects):
            return True
    return False


def region_owner(machine_layout):
    owners = [s for s in machine_layout.states if s.regions]
    if (
        len(owners) != 1
        or machine_layout.plan.hooks
        or machine_layout.aspects
        or not 1 <= len(machine_layout.plan.regions) <= 256
    ):
        return None
    owner = owners[0]
    if owner is not machine_layout.root:
        if (
            owner.parent is not machine_layout.root
            or len(machine_layout.root.substates) != 1
        ):
            return None
        its = machine_layout.root.init_transitions
        if (
            len(its) != 1
            or its[0].guard is not None
            or its[0].effects
            or its[0].event is not None
            or its[0].to_state != owner.name
        ):
            return None
    if any(
        s is owner or s is machine_layout.root
        for s, g, a in iter_action_items(machine_layout.model)
    ):
        return None
    for r in machine_layout.plan.regions:
        if any(not s.is_stoppable for s in r.substates.values()):
            return None
        its = r.init_transitions
        if len(its) != 1 or its[0].event is not None or its[0].guard is not None:
            return None
    if any(
        t.to_state is EXIT_STATE and s is not machine_layout.root
        for s, _, t in machine_layout.ordered
    ):
        return None
    return owner


def rows(machine_layout):
    stable = {
        machine_layout.ids[s.path]: [] for s in machine_layout.states if s.is_stoppable
    }
    for tid, (s, init, t) in enumerate(machine_layout.ordered):
        if not init and s.is_stoppable:
            stable[machine_layout.ids[s.path]].append((tid, t, stable_target(s, t)))
    return stable


def enabled():
    return "#if !defined(PYFCSTM_OBSERVE_TRANSITION) && @MM@_ARENA_CAPACITY >= @ARENA_CAP@ && @MM@_TRAIL_CAPACITY >= @TRAIL_CAP@"


def all_integer(machine_layout, allow_callbacks=False):
    def valid(node, condition):
        if isinstance(node, (Integer, Variable)):
            return (
                not isinstance(node, Variable)
                or node.name in machine_layout.model.defines
            )
        if isinstance(node, Boolean):
            return condition
        if not isinstance(node, BinaryOp):
            return False
        if node.op in ("&&", "||"):
            return condition and valid(node.x, True) and valid(node.y, True)
        if node.op in ("==", "!=", ">=", "<=", ">", "<"):
            return condition and valid(node.x, False) and valid(node.y, False)
        if node.op == "%":
            return (
                (
                    (isinstance(node.y, Integer) and node.y.value > 0)
                    or bool(getattr(machine_layout, "mod_guard", ()))
                )
                and valid(node.x, False)
                and valid(node.y, False)
            )
        return (
            node.op in ("+", "-", "*", "&", "|", "^")
            and valid(node.x, False)
            and valid(node.y, False)
        )

    def block(ops):
        for op in ops:
            if isinstance(op, IfBlock):
                for branch in op.branches:
                    if (
                        branch.condition is not None
                        and not valid(branch.condition, True)
                    ) or not block(branch.statements):
                        return False
            elif (
                not isinstance(op, Operation)
                or op.var_name not in machine_layout.model.persistent_variables
                or not valid(op.expr, False)
            ):
                return False
        return True

    return (
        (allow_callbacks or not machine_layout.plan.hooks)
        and all(v.type == "int" for v in machine_layout.model.defines.values())
        and all(block(t.effects) for _, _, t in machine_layout.ordered)
        and all(
            _resolve(item).is_abstract or block(_resolve(item).operations)
            for s, g, item in iter_action_items(machine_layout.model)
        )
    )

"""Conservative side-effect and shape tests shared by generated specializations."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import render_c_action_body, render_c_condition_body

from .action_fields import may_fail
from .event_plan import stable_target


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

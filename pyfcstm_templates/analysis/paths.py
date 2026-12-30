"""Prove a flat input or event index and record each ordered path."""

from collections import defaultdict
from dataclasses import dataclass

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.render.c_kernel import iter_action_items

from .layout import require


@dataclass
class Path:
    tid: int
    trigger: int
    guard: object
    effects: object
    dst: int
    intermediate: int = -1


def skeleton(machine_layout):
    require(
        machine_layout.within_limits
        and not machine_layout.plan.regions
        and (not machine_layout.plan.hooks or machine_layout.native_proof)
        and not machine_layout.aspects,
        "not flat",
    )
    require(
        16 <= max(len(s.transitions_from) for s in machine_layout.states) <= 4096
        and len(machine_layout.ordered) < 30000,
        "width",
    )
    from .classify import can_raise

    if any(iter_action_items(machine_layout.model)):
        require(
            all(
                (g == "during" or (machine_layout.native_proof and g == "enter"))
                and s.is_stoppable
                for s, g, a in iter_action_items(machine_layout.model)
            )
            and not can_raise(machine_layout),
            "lifecycle",
        )
    require(
        all(
            s.parent is machine_layout.root and s.is_leaf_state
            for s in machine_layout.states[1:]
        ),
        "hierarchy",
    )
    its = machine_layout.root.init_transitions
    require(
        len(its) == 1
        and its[0].guard is None
        and its[0].event is None
        and not its[0].effects
        and its[0].to_state is not EXIT_STATE,
        "entry",
    )
    first = machine_layout.root.substates[its[0].to_state]
    require(first.is_stoppable, "entry suffix")
    stable = {
        machine_layout.ids[s.path]: []
        for s in machine_layout.states[1:]
        if s.is_stoppable
    }
    edges = defaultdict(list)
    for tid, (events_block, init, t) in enumerate(machine_layout.ordered):
        if init or events_block is machine_layout.root:
            continue
        require(t.to_state is not EXIT_STATE, "termination")
        edges[machine_layout.ids[events_block.path]].append(
            (tid, t, machine_layout.root.substates[t.to_state])
        )
    pseudo = {}
    for sid, group in stable.items():
        for tid, t, target in edges[sid]:
            eid = -1 if t.event is None else machine_layout.plan.event_id(t.event)
            via = -1
            if not target.is_stoppable:
                via = machine_layout.ids[target.path]
                require(
                    eid >= 0
                    and not t.effects
                    and t.guard is None
                    and len(edges[via]) == 1,
                    "compound prefix",
                )
                tid, t, target = edges[via][0]
                require(t.event is None and target.is_stoppable, "suffix")
                require(via not in pseudo, "shared continuation")
                pseudo[via] = tid
            group.append(
                Path(tid, eid, t.guard, t.effects, machine_layout.ids[target.path], via)
            )
    require(
        len(stable) + len(pseudo) == len(machine_layout.states) - 1,
        "external pseudo entry",
    )
    return machine_layout.ids[first.path], stable, pseudo


def code_test(machine_layout, path):
    expr = path.guard
    trailing = None
    if isinstance(expr, BinaryOp) and expr.op == "&&":
        expr, trailing = expr.x, expr.y
    require(
        isinstance(expr, BinaryOp)
        and expr.op == "=="
        and isinstance(expr.x, Variable)
        and isinstance(expr.y, Integer),
        "not an integer equality key",
    )
    name = expr.x.name
    require(
        name in machine_layout.model.inputs
        and machine_layout.model.inputs[name].type == "int"
        and 0 <= expr.y.value <= 2147483647,
        "input type",
    )
    return name, int(expr.y.value), trailing

"""Specialize the checked engine with ordered trials and aspect ledgers."""

from dataclasses import replace

from pyfcstm.render.c_kernel import iter_action_items
from pyfcstm.render.c_kernel_engine import _SCOPED_ACTIONS, _scoped_actions

from ...analysis.classify import can_raise, region_owner, rows
from .speculative import specialize


def region_function(layout, owner):
    ids = tuple(layout.ids[owner.path[: i + 1]] for i in range(len(owner.path)))
    return layout.sections.checked.region(layout.values, ids)


def selector(machine_layout, ranked, budget):
    # Guards are called in source order. Only a first step with a guaranteed
    # immediate destination is allowed to skip the arena. Failed trials resume.
    stable = rows(machine_layout)
    any_trial = any(not direct for trans in stable.values() for _, _, direct in trans)
    if any_trial and machine_layout.plan.hooks:
        return None, False
    if len(machine_layout.ordered) > budget and not ranked:
        return None, False

    def event_id(edge):
        return (
            machine_layout.plan.event_id(edge.event) if edge.event is not None else None
        )

    return {
        sid: tuple(
            (tid, event_id(t), t.guard is not None, direct) for tid, t, direct in edges
        )
        for sid, edges in stable.items()
    }, any_trial


def stable_function(machine_layout, ranking, budget):
    selection, trial = selector(machine_layout, ranking, budget)
    if selection is None:
        return None, False
    groups = {
        group
        for s, group, item in iter_action_items(machine_layout.model)
        if s.path in machine_layout.ids and s.is_stoppable
    }
    return machine_layout.sections.checked.stable(
        machine_layout.values,
        selection,
        ranking[0] if ranking else None,
        groups,
        any(t.effects for _, _, t in machine_layout.ordered),
        machine_layout.aspects,
    ), trial


def transaction(machine_layout, poll, ranking, budget=192):
    parts, v = machine_layout.sections.checked, machine_layout.values
    owner = region_owner(machine_layout)
    if owner is not None:
        if can_raise(machine_layout) or (poll and machine_layout.plan.events):
            return specialize(machine_layout, stable_dispatch=True)
        plan = specialize(machine_layout, stable_dispatch=False)
        function = region_function(machine_layout, owner)
        trial = False
    elif machine_layout.within_limits:
        function, trial = stable_function(machine_layout, ranking, budget)
        if not function:
            plan = specialize(machine_layout, stable_dispatch=True)
            if (
                not machine_layout.plan.hooks
                and plan.before_initial
                and not can_raise(machine_layout)
            ):
                # A single steady pass never mutates committed state before a
                # terminal edge or a successful arena node. A failed trial is inert.
                plan = replace(plan, before_snapshot=parts.steady(v))
            return plan
        plan = specialize(machine_layout, stable_dispatch=False)
    else:
        return specialize(machine_layout, stable_dispatch=True)
    plan = replace(plan, helpers=parts.helpers(v, function, trial))
    fallible = can_raise(machine_layout)
    guarded = parts.guarded(
        v,
        owner is not None,
        fallible,
        machine_layout.aspects,
        bool(machine_layout.plan.hooks),
    )
    if fallible:
        return replace(plan, before_initial=guarded)
    return replace(plan, before_snapshot=guarded)


def _ledger_flush(machine_layout):
    # Only enclosing scopes can ever have a pending flag. Keep the reference
    # order and include empty actions as they still participate in trail equality.
    paths = [s.path for s in machine_layout.states] + [
        r.path for r in machine_layout.plan.regions
    ]
    parents = {p[:-1] for p in paths}
    order = sorted(
        (i for i, p in enumerate(paths) if p in parents),
        key=lambda i: (-len(paths[i]), paths[i]),
    )
    regions = {s.path: i for i, s in enumerate(machine_layout.plan.regions)}
    sections = [[] for _ in regions]
    for i in order:
        p = paths[i]
        for length in range(1, len(p) + 1):
            key = p[:length]
            if key in regions:
                sections[regions[key]].append(i)
    offsets = []
    flat = []
    for section in sections:
        offsets.append(len(flat))
        flat += section
    offsets.append(len(flat))
    if len(flat) > 32000 or len(paths) > 32760:
        return None
    return machine_layout.sections.checked.flush(
        machine_layout.values, offsets, flat, order
    )


def ledgers(machine_layout):
    """Use indexed scope order when the region boundaries fit in the table."""
    flush = _ledger_flush(machine_layout)
    return _scoped_actions(flush) if flush is not None else _scoped_actions()


def plan_search(plan, machine_layout):
    """Choose the search window and signature before assembling any C code."""
    if not machine_layout.plan.regions:
        return plan
    if machine_layout.aspects:
        flush = _ledger_flush(machine_layout)
        if flush is not None:
            plan = replace(plan, aspects=_SCOPED_ACTIONS + flush)
    # A stack higher than all previous stacks cannot have a matching entry.
    # A return to a lower stack still examines the entire run. The logical
    # count of arena slots and the lifetime of a nested run are unchanged.
    plan = replace(
        plan,
        advance_window=machine_layout.sections.checked.advance(machine_layout.values),
    )
    if all(
        not any(
            s.regions and s.path[: len(r.path)] == r.path for s in machine_layout.states
        )
        for r in machine_layout.plan.regions
    ):
        # A branch without child regions compares only variables and its own
        # stack. Main and DFS arena allocations still copy the full context.
        plan = replace(
            plan,
            save_signature=machine_layout.sections.checked.save(machine_layout.values),
        )
    return plan

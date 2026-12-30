"""Preserve poll order and transaction boundaries within a parallel group."""

from pyfcstm.render.c_kernel import iter_action_items

from ..requirements import RegionWalk, Requirements
from ..search.bounded import helpers


def common(machine_layout, owner, dynamic):
    needs = dynamic or bool(machine_layout.plan.hooks)
    aspects = None
    if machine_layout.aspects and needs:
        parts = machine_layout.sections.region
        stages = parts.scoped if extra_scopes(machine_layout, owner) else parts.shared
        aspects = stages(machine_layout.values, machine_layout.ids[owner.path])
    return helpers(machine_layout, needs, dynamic, aspects=aspects)


def transactional_group(machine_layout, owner, done):
    group = RegionWalk.of(
        machine_layout, owner=machine_layout.ids[owner.path], done=done
    )
    return machine_layout.fill(common(machine_layout, owner, True)), Requirements(
        slots=int(done), transition_rows=True, single_scope=True, group=group
    )


def extra_scopes(machine_layout, owner):
    if not machine_layout.aspects:
        return False
    shared = [
        (s.path, g)
        for s, g, a in iter_action_items(machine_layout.model)
        if g.startswith("aspect_")
    ]
    return (
        len(machine_layout.root.substates) > 1
        or any(path != owner.path for path, g in shared)
        or sum(group == "aspect_before" for _, group in shared) != 1
        or not any(group == "aspect_after" for _, group in shared)
    )

"""Validate controller modes and final-branch exits before choosing a writer."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.utils import to_c_identifier

from .classify import FIELD, can_raise, guard_body
from .layout import require
from .parallel import unconditional


def shape(machine_layout, poll):
    owners = [s for s in machine_layout.states if s.regions]
    require(
        len(owners) == 1
        and owners[0].parent is machine_layout.root
        and 1 <= len(machine_layout.plan.regions) <= 256,
        "single top-level group",
    )
    require(
        not machine_layout.plan.hooks
        and not machine_layout.aspects
        and not can_raise(machine_layout),
        "visible stages or failures",
    )
    require(not (poll and machine_layout.plan.events), "poll order")
    owner = owners[0]
    require(
        len(machine_layout.ordered) <= 4096
        and max(len(s.transitions_from) for s in machine_layout.states) < 96,
        "group limit",
    )
    require(
        all(
            s is owner or s.is_stoppable for s in machine_layout.root.substates.values()
        ),
        "top-level nesting",
    )
    for s, g, item in iter_action_items(machine_layout.model):
        require(
            s is not machine_layout.root
            and s.path in machine_layout.ids
            and (g in ("enter", "exit") or (s.is_stoppable and g == "during")),
            "lifecycle",
        )
    unconditional(machine_layout.root)
    for s in machine_layout.root.substates.values():
        for t in s.transitions_from:
            require(t.to_state is not EXIT_STATE, "main termination")
            if t.to_state == owner.name:
                require(
                    s is not owner and len(s.transitions_from) == 1,
                    "retry with multiple destinations",
                )
    for r in machine_layout.plan.regions:
        require(all(s.is_stoppable for s in r.substates.values()), "local composite")
        require(
            1 <= len(r.init_transitions) <= 16
            and all(t.to_state is not EXIT_STATE for t in r.init_transitions),
            "non-leaf start",
        )
    return owner, any(
        t.to_state is EXIT_STATE and s is not machine_layout.root
        for s, _, t in machine_layout.ordered
    )


class Modes:
    def __init__(self, machine_layout, poll, *, parent_probes=False):
        self.l = machine_layout
        require(
            not machine_layout.root.regions
            and not machine_layout.aspects
            and not machine_layout.plan.hooks
            and not can_raise(machine_layout),
            "lifecycle or failure",
        )

        accept(machine_layout, poll, parent_probes)
        require(
            0 < len(machine_layout.plan.regions) <= 320
            and len(machine_layout.ordered) < 4096
            and len(machine_layout.states) < 4096,
            "group expansion budget",
        )
        require(
            all(len(s.transitions_from) <= 96 for s in machine_layout.states),
            "wide root",
        )
        unconditional(machine_layout.root)
        self.owners = [s for s in machine_layout.states if s.regions]
        require(
            all(s.parent is machine_layout.root for s in self.owners), "indirect owner"
        )

        self.gates = gates(machine_layout)
        self.indices = {r.path: i for i, r in enumerate(machine_layout.plan.regions)}
        self.done = False
        for s, g, a in iter_action_items(machine_layout.model):
            require(
                s is not machine_layout.root
                and s.path in machine_layout.ids
                and (g in ("enter", "exit") or (s.is_stoppable and g == "during")),
                "shared owner action",
            )
        for s in machine_layout.root.substates.values():
            for t in s.transitions_from:
                require(
                    t.to_state is not EXIT_STATE
                    and (
                        not s.regions
                        or machine_layout.root.substates[t.to_state].is_stoppable
                        or t.to_state in self.gates
                    ),
                    "main continuation",
                )
        for r in machine_layout.plan.regions:
            unconditional(r)
            require(
                all(s.is_stoppable for s in r.substates.values()), "compound branch"
            )
            if any(
                t.to_state is EXIT_STATE
                for s in r.substates.values()
                for t in s.transitions_from
            ):
                self.done = True
        for s in self.owners:
            require(
                2 * len(s.regions) + 8 < min(machine_layout.plan.arena_capacity, 1000),
                "owner work limit",
            )


def accept(machine_layout, poll, parent_probes):
    if not (poll and machine_layout.plan.events):
        return
    require(not machine_layout.plan.hooks, "callbacks inside parent search")
    for s, initial, t in machine_layout.ordered:
        if t.event is None:
            continue
        require(
            not initial and not isinstance(t.guard, Boolean),
            "initial poll or dropped guard",
        )
        if s.is_stoppable:
            continue
        require(
            parent_probes and s.regions and s.parent is machine_layout.root,
            "nonlocal poll",
        )
    owners = [
        s
        for s in machine_layout.states
        if s.regions and any(t.event is not None for t in s.transitions_from)
    ]
    if not owners:
        return
    require(len(machine_layout.plan.var_names) <= 12, "trial variable copy budget")
    exits = {
        s.path
        for s, stage, fn in iter_action_items(machine_layout.model)
        if stage == "exit" and _resolve(fn).operations
    }
    for owner in owners:
        needed = {
            machine_layout.plan.event_id(t.event)
            for t in owner.transitions_from
            if t.event is not None
        }
        for r in owner.regions.values():
            for child in r.substates.values():
                for edge in child.transitions_from:
                    if edge.to_state is not EXIT_STATE:
                        continue
                    # If this exit can change variables, only already cached
                    # parent events can be inspected without a second snapshot.
                    if edge.effects or child.path in exits:
                        require(
                            edge.event is not None
                            and needed == {machine_layout.plan.event_id(edge.event)},
                            "parent poll observes trial writes",
                        )


def gates(machine_layout):
    from pyfcstm.model.model import Operation

    result = {}
    for s in machine_layout.root.substates.values():
        if s.is_stoppable or s.regions:
            continue
        require(
            s.is_pseudo and len(s.transitions_from) == 1,
            "complex transient destination",
        )
        t = s.transitions_from[0]
        require(
            t.event is None
            and not t.effects
            and t.to_state is not EXIT_STATE
            and machine_layout.root.substates[t.to_state].is_stoppable,
            "gate must resolve to a terminal leaf",
        )
        require(
            not any(a is s for a, _, _ in iter_action_items(machine_layout.model)),
            "gate action",
        )
        require(
            machine_layout.root.init_transitions[0].to_state != s.name,
            "transient on cold start",
        )
        test = guard_body(machine_layout, t.guard)
        reads = set(FIELD.findall(test))
        for src in machine_layout.root.substates.values():
            for outgoing in src.transitions_from:
                if outgoing.to_state != s.name:
                    continue
                require(src.regions, "transient from an ordinary state")
                require(
                    all(isinstance(op, Operation) for op in outgoing.effects),
                    "conditional gate action",
                )
                writes = {to_c_identifier(op.var_name) for op in outgoing.effects}
                for a, g, fn in iter_action_items(machine_layout.model):
                    if a is src and g == "exit":
                        require(
                            all(
                                isinstance(op, Operation)
                                for op in _resolve(fn).operations
                            ),
                            "conditional owner exit",
                        )
                        writes.update(
                            to_c_identifier(op.var_name)
                            for op in _resolve(fn).operations
                        )
                require(not (reads & writes), "gate depends on earlier actions")
        result[s.name] = (
            test,
            machine_layout.ids[machine_layout.root.substates[t.to_state].path],
        )
    return result


class ExitPath:
    def __init__(self, c):
        self.c = c
        self.gates = gates(c.l)
        self.calls = (
            list(
                reversed(
                    [
                        c.l.plan.event_id(t.event)
                        for t in c.owner.transitions_from
                        if t.event is not None
                    ]
                )
            )
            if c.poll
            else []
        )
        require(len(c.l.plan.var_names) <= 16, "large projected variable record")
        for t in c.owner.transitions_from:
            require(
                t.to_state is not EXIT_STATE and t.to_state != c.owner.name,
                "cyclic or terminal owner",
            )

    def cases(self):
        c = self.c
        paths = []
        for t in c.owner.transitions_from:
            target = c.l.root.substates[t.to_state]
            paths.append(
                [t] if target.is_stoppable else [t, target.transitions_from[0]]
            )
        return paths

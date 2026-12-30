"""Prove a single ordered owner or a fixed forest of branches."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.render.c_kernel import iter_action_items

from .classify import can_raise
from .layout import require


def accept(machine_layout, poll):
    if not (poll and machine_layout.plan.events):
        return
    require((not machine_layout.plan.hooks), "observable parallel probes")
    for s, initial, t in machine_layout.ordered:
        if t.event is None:
            continue
        require(
            not initial and s.is_stoppable and not isinstance(t.guard, Boolean),
            "poll below trial or dropped guard",
        )
    # Other preconditions guarantee infallible unconditional local starts,
    # no nested regions and no observable parent completion candidates.


def supported(machine_layout, poll):
    owners = [s for s in machine_layout.states if s.regions]
    from .layout import simple_parallel

    require(
        len(owners) == 1 and len(machine_layout.plan.regions) > 0,
        "region nesting or count",
    )
    owner = owners[0]
    require(owner.parent is machine_layout.root, "owner position")
    require(
        (
            len(machine_layout.plan.regions) <= 256
            and len(machine_layout.ordered) <= 4096
        )
        or simple_parallel(machine_layout, owner),
        "flat group work",
    )

    accept(machine_layout, poll)
    require(not can_raise(machine_layout), "parallel failure path")
    require(
        all(
            s is owner or s.is_stoppable for s in machine_layout.root.substates.values()
        ),
        "top-level nesting",
    )
    init = machine_layout.root.init_transitions
    require(
        len(init) == 1
        and init[0].event is None
        and init[0].guard is None
        and init[0].to_state is not EXIT_STATE,
        "cold predicate",
    )
    for state, group, item in iter_action_items(machine_layout.model):
        if (
            state is machine_layout.root or state.path not in machine_layout.ids
        ) and group in (
            "aspect_before",
            "aspect_after",
        ):
            continue
        if state is owner:
            require(group in ("aspect_before", "aspect_after"), "owner lifecycle")
        else:
            require(
                state is not machine_layout.root
                and state.path in machine_layout.ids
                and state.is_stoppable
                and group in ("enter", "during", "exit"),
                "nonlocal lifecycle",
            )
    for s in machine_layout.root.substates.values():
        for t in s.transitions_from:
            require(
                t.to_state is not EXIT_STATE
                and not (s is owner and t.to_state == s.name),
                "main continuation",
            )
    for r in machine_layout.plan.regions:
        require(all(s.is_stoppable for s in r.substates.values()), "region nesting")
        require(
            len(r.init_transitions) == 1
            and r.init_transitions[0].guard is None
            and r.init_transitions[0].event is None
            and r.init_transitions[0].to_state is not EXIT_STATE,
            "region entry test",
        )
    done = any(
        t.to_state is EXIT_STATE and s is not machine_layout.root
        for s, _, t in machine_layout.ordered
    )
    require(
        max(len(s.transitions_from) for s in machine_layout.states) < 96,
        "outgoing budget",
    )
    require(
        not (
            machine_layout.aspects and done and len(machine_layout.root.substates) > 1
        ),
        "joint shared stages and owner handoff",
    )
    return owner, done


def unconditional(scope):
    items = scope.init_transitions
    require(
        len(items) == 1
        and items[0].event is None
        and items[0].guard is None
        and items[0].to_state is not EXIT_STATE,
        "conditional region entry",
    )
    return scope.substates[items[0].to_state]


class Forest:
    def __init__(self, machine_layout, poll):
        self.l = machine_layout
        self.head = machine_layout.root
        if not self.head.regions:
            require(
                len(machine_layout.root.substates) == 1
                and len(machine_layout.root.init_transitions) == 1
                and not machine_layout.root.init_transitions[0].effects,
                "indirect owner mode",
            )
            self.head = unconditional(machine_layout.root)
            require(
                self.head.regions and not self.head.transitions_from,
                "external group transition",
            )
            require(
                not any(
                    s is machine_layout.root
                    for s, _, _ in iter_action_items(machine_layout.model)
                ),
                "root lifecycle",
            )
        require(
            self.head.regions
            and not machine_layout.aspects
            and not machine_layout.plan.hooks
            and not can_raise(machine_layout),
            "root action, aspect, or fallible operator",
        )
        require(
            0 < len(machine_layout.plan.regions) <= 280
            and len(machine_layout.states) <= 4096
            and len(machine_layout.ordered) <= 4096,
            "unit expansion bound",
        )
        self.actions = set()
        for s, group, action in iter_action_items(machine_layout.model):
            require(
                s.path in machine_layout.ids
                and not s.regions
                and group in ("enter", "exit", "during"),
                "nonlocal lifecycle",
            )
            self.actions.add((s.path, group))
        self.indices = {r.path: i for i, r in enumerate(machine_layout.plan.regions)}
        self.order = []
        self.local = {}
        self.nested = {}
        self.skip = {}
        self.trial = False
        self.nonflat = False
        self.work = 1
        self.visit(self.head)
        require(len(self.order) == len(machine_layout.plan.regions), "unvisited region")
        require(
            self.work + 6 < min(1000, machine_layout.plan.arena_capacity)
            and max(len(s.path) for s in machine_layout.states) < 64,
            "shared run budget",
        )
        require(
            all(len(s.transitions_from) < 96 for s in machine_layout.states),
            "branch budget",
        )
        if poll and machine_layout.plan.events:
            require(
                not (self.nonflat or self.nested),
                "observable speculative region events",
            )
            for s, initial, t in machine_layout.ordered:
                if t.event is not None:
                    require(
                        s.is_stoppable
                        and not initial
                        and not isinstance(t.guard, Boolean),
                        "event after commit",
                    )

    def visit(self, owner):
        for r in owner.regions.values():
            i = self.indices[r.path]
            self.order.append(i)
            target = unconditional(r)
            if target.regions:
                require(
                    len(r.substates) == 1 and not r.init_transitions[0].effects,
                    "dynamic owner",
                )
                self.nested[i] = self.l.ids[target.path]
                self.work += 3
                self.visit(target)
            else:
                children = []

                def sequence(s):
                    children.append(s)
                    require(
                        not s.regions and not s.is_pseudo, "dynamic owner or pseudo"
                    )
                    if not s.is_stoppable:
                        self.nonflat = True
                        unconditional(s)
                        for child in s.substates.values():
                            sequence(child)
                    for t in s.transitions_from:
                        if t.to_state is EXIT_STATE:
                            require(
                                s.is_stoppable and s.parent is not r,
                                "exit leaves branch",
                            )
                            if t.effects or (s.path, "exit") in self.actions:
                                self.trial = True

                for s in r.substates.values():
                    sequence(s)
                self.local[i] = children
                self.work += 2 + max(len(s.path) - len(r.path) for s in children)
            self.skip[i] = len(self.order)

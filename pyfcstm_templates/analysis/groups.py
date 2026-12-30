"""Validate mixed transient, fallible, and guarded region entries."""

from collections import defaultdict

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.render.c_kernel import _resolve, iter_action_items

from .branches import Branches
from .classify import FIELD, check_divisors, guard_body
from .layout import require
from .owners import ExitPath


class Mixed(Branches):
    def __init__(self, machine_layout, poll):
        self.l = machine_layout
        self.poll = poll
        self.keys = set()
        self.fallible = False
        owners = [s for s in machine_layout.states if s.regions]
        require(
            len(owners) == 1 and owners[0].parent is machine_layout.root,
            "indirect region owner",
        )
        self.owner = owner = owners[0]
        require(
            1 <= len(machine_layout.plan.regions) <= 140
            and len(machine_layout.states) < 2800
            and len(machine_layout.ordered) < 3600,
            "mixed unit budget",
        )
        self.join = None
        if machine_layout.native_proof and owner.transitions_from:
            require(len(machine_layout.root.init_transitions) == 1, "conditional root")
            # A parent edge alone cannot complete a region. The join helpers
            # need at least one branch that can actually call them.
            require(
                any(
                    edge.to_state is EXIT_STATE
                    for region in machine_layout.plan.regions
                    for state in region.substates.values()
                    for edge in state.transitions_from
                ),
                "no region completion",
            )
            self.join = ExitPath(self)
        else:
            require(
                not owner.transitions_from
                and all(
                    s.is_stoppable or s is owner
                    for s in machine_layout.root.substates.values()
                ),
                "main termination",
            )
        require(
            len(machine_layout.root.init_transitions) == 1
            and machine_layout.root.init_transitions[0].guard is None
            and machine_layout.root.init_transitions[0].event is None,
            "waiting root",
        )
        require(
            all(len(s.transitions_from) <= 12 for s in machine_layout.states),
            "wide group",
        )
        self.sids = {
            id(t): k for k, (s, initial, t) in enumerate(machine_layout.ordered)
        }
        self.stages = defaultdict(list)
        for s, stage, item in iter_action_items(machine_layout.model):
            require(
                (
                    s is owner
                    and (
                        stage in ("enter", "aspect_before", "aspect_after")
                        or (self.join and stage == "exit")
                    )
                )
                or (
                    s.path in machine_layout.ids
                    and s.is_stoppable
                    and stage in ("enter", "exit", "during")
                )
                or (
                    machine_layout.native_proof
                    and s is not machine_layout.root
                    and s is not owner
                    and s.path in machine_layout.ids
                    and not s.is_pseudo
                    and stage in ("enter", "exit")
                ),
                "compound stage",
            )
            a = _resolve(item)
            self.stages[s.path, stage].append(item)
            if not a.is_abstract and a.operations:
                self.fallible |= check_divisors(
                    self.l,
                    a.operations,
                    s.is_stoppable and stage == "during",
                    self.keys,
                )
        self.needs_value = False
        self.gates = False
        self.nested = False
        self.combo = False
        for source, initial, t in machine_layout.ordered:
            if t.event is not None:
                require(
                    not initial
                    and (source.is_stoppable or (self.join and source is owner))
                    and not isinstance(t.guard, Boolean),
                    "nonlocal poll",
                )
            if t.guard is not None:
                guard_body(machine_layout, t.guard)
            if t.effects:
                check_divisors(self.l, t.effects, False, self.keys)
            if source is machine_layout.root and not initial:
                continue
            if source is machine_layout.root or source.parent is machine_layout.root:
                require(t.to_state is not EXIT_STATE, "main completion")
        self.region_states = []
        for r in machine_layout.plan.regions:
            require(
                len(r.init_transitions) == 1
                and r.init_transitions[0].guard is None
                and r.init_transitions[0].to_state is not EXIT_STATE,
                "pending region",
            )
            states = []
            for s in r.substates.values():
                states.append(s)
                if s.is_pseudo:
                    self.combo = True
                    require(1 <= len(s.transitions_from) <= 4, "empty pseudo")
                    for t in s.transitions_from:
                        require(
                            t.to_state is not EXIT_STATE
                            and r.substates[t.to_state].is_stoppable,
                            "deep pseudo chain",
                        )
                elif not s.is_stoppable:
                    self.nested = True
                    require(
                        len(s.init_transitions) == 1
                        and all(q.is_stoppable for q in s.substates.values()),
                        "deep group",
                    )
                    require(
                        s.init_transitions[0].to_state is not EXIT_STATE,
                        "initial completion",
                    )
                    states += list(s.substates.values())
                for t in s.transitions_from:
                    require(
                        t.to_state is not EXIT_STATE or (self.join and s.is_stoppable),
                        "region termination",
                    )
            for src in [r] + states:
                for t in list(src.init_transitions) + (
                    list(src.transitions_from) if src is not r else []
                ):
                    actual, init, _ = machine_layout.ordered[self.sids[id(t)]]
                    target = self.target(actual, init, t)
                    if self.join and t.to_state is EXIT_STATE:
                        continue
                    if actual is r:
                        require(target.is_stoppable, "indirect region init")
                    if not init and not actual.is_stoppable:
                        require(target.is_stoppable, "long continuation")
                    if target.is_stoppable:
                        continue
                    require(actual.is_stoppable and not init, "transient source")
                    for u in self.follow(actual, t):
                        if u.guard is not None:
                            if FIELD.search(guard_body(machine_layout, u.guard)):
                                require(
                                    machine_layout.native_proof
                                    and t.to_state is EXIT_STATE,
                                    "mutable continuation guard",
                                )
                                self.needs_value = True
                            if not target.is_stoppable:
                                self.gates = True
            self.region_states.append(states)
        self.wait = bool(self.join and self.join.gates) or any(
            (
                s.is_pseudo
                or (not s.is_stoppable and s.init_transitions[0].guard is not None)
            )
            for states in self.region_states
            for s in states
        )
        require(
            self.join
            or self.nested
            or self.combo
            or self.fallible
            or (poll and machine_layout.plan.hooks and machine_layout.plan.events)
            or self.stages[owner.path, "enter"],
            "no mixed behavior",
        )
        require(
            6 * len(machine_layout.plan.regions) + 16
            < min(1000, machine_layout.plan.arena_capacity),
            "shared traversal budget",
        )
        self.replay = bool(
            poll and machine_layout.plan.events and machine_layout.plan.hooks
        )
        self.safety = self.wait or self.fallible or self.replay

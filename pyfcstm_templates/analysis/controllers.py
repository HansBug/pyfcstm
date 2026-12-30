"""Bound visits through static subtrees and disjoint controller modes."""

from collections import defaultdict

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import render_c_action_body

from .branches import Branches
from .classify import can_raise, guard_body, may_fail
from .layout import require
from .owners import gates
from .parallel import unconditional


class Subtrees(Branches):
    def __init__(self, machine_layout, poll):
        self.l = machine_layout
        self.poll = poll
        self.wait = self.conditional = False
        self.join = None
        self.max_steps = 8
        self.spine = [machine_layout.root]
        self.main = machine_layout.root
        self.units = {}
        self.indices = {r.path: i for i, r in enumerate(machine_layout.plan.regions)}
        self.links = {}
        self.sids = {id(t): i for i, (_, _, t) in enumerate(machine_layout.ordered)}
        require(
            1 < len(machine_layout.plan.regions) <= 260
            and len(machine_layout.ordered) < 3500
            and len(machine_layout.states) < 2200,
            "subtree size",
        )
        require(
            not machine_layout.root.regions
            and not can_raise(machine_layout)
            and max(len(s.path) for s in machine_layout.states) <= 14,
            "nested modes or fallible operations",
        )
        unconditional(machine_layout.root)
        heads = [s for s in machine_layout.root.substates.values() if s.regions]
        require(len(heads) == 1 and not heads[0].transitions_from, "dynamic group")
        self.owner = heads[0]
        require(
            all(
                s is self.owner or s.is_stoppable
                for s in machine_layout.root.substates.values()
            ),
            "outer composite",
        )
        self.stages = defaultdict(list)
        for s, stage, item in iter_action_items(machine_layout.model):
            shared = (s is machine_layout.root or s is self.owner) and stage in (
                "aspect_before",
                "aspect_after",
            )
            local = (
                s.path in machine_layout.ids
                and s is not machine_layout.root
                and (stage in ("enter", "exit") or stage == "during" and s.is_stoppable)
            )
            require(shared or local, "inner ledger")
            self.stages[s.path, stage].append(item)
        for s, initial, t in machine_layout.ordered:
            if s is machine_layout.root and not initial:
                continue
            require(t.to_state is not EXIT_STATE, "completion")
            if t.guard is not None:
                guard_body(machine_layout, t.guard)
            if t.event is not None:
                require(
                    not initial and s.is_stoppable and not isinstance(t.guard, Boolean),
                    "late poll",
                )
        require(
            all(len(s.transitions_from) <= 16 for s in machine_layout.states),
            "branch fanout",
        )

        self.flat_stages = not any(
            g.startswith("aspect") and s is not self.owner
            for s, g, _ in iter_action_items(machine_layout.model)
        )
        self.walk(self.owner)
        require(
            self.links
            and len(self.links) + len(self.units) == len(machine_layout.plan.regions),
            "unaccounted owner",
        )
        self.replay = bool(
            machine_layout.plan.hooks and machine_layout.plan.events and poll
        )

    def walk(self, owner):
        for r in owner.regions.values():
            i = self.indices[r.path]
            child = unconditional(r)
            if child.regions:
                require(
                    len(r.substates) == 1 and not child.transitions_from,
                    "switching nested owner",
                )
                self.links[i] = child
                self.walk(child)
            else:
                self.units[i] = list(r.substates.values())
                require(all(s.is_stoppable for s in self.units[i]), "mutable composite")


class Controllers(Branches):
    flat_stages = True

    def __init__(self, machine_layout, poll, compact=False):
        self.compact = compact
        self.l, self.poll = machine_layout, poll
        self.wait = self.fallible = False
        # Multiple owners use static bounds and never the single-bank step counter.
        self.stages = defaultdict(list)
        self.owners = [s for s in machine_layout.root.substates.values() if s.regions]
        self.indices = {r.path: i for i, r in enumerate(machine_layout.plan.regions)}
        self.sids = {id(t): i for i, (_, _, t) in enumerate(machine_layout.ordered)}
        self.units, self.links = {}, {}
        self.max_steps = 0
        require(
            not machine_layout.root.regions
            and 1 <= len(self.owners) <= 16
            and len(machine_layout.root.init_transitions) == 1,
            "main shape",
        )
        require(
            0 < len(self.indices) <= 512
            and len(machine_layout.ordered) <= 8000
            and len(machine_layout.states) <= 4600,
            "regional budget",
        )
        require(
            len(machine_layout.plan.var_names) <= 768
            and max(map(lambda s: len(s.path), machine_layout.states)) <= 12,
            "state depth or variables",
        )
        self.gates = gates(machine_layout)
        self.wait = bool(self.gates)
        require(
            all(
                s.is_stoppable or s.is_pseudo or s.regions
                for s in machine_layout.root.substates.values()
            ),
            "unbounded outer hierarchy",
        )
        for s, g, a in iter_action_items(machine_layout.model):
            outer = s.parent is machine_layout.root and s.regions
            require(
                s is not machine_layout.root
                and s.path in machine_layout.ids
                and not s.is_pseudo,
                "region-local action",
            )
            require(
                g in ("enter", "exit")
                or (s.is_stoppable and g == "during")
                or (outer and g in ("aspect_before", "aspect_after")),
                "unmodelled lifecycle",
            )
            self.stages[s.path, g].append(a)
            if self.raises(_resolve(a).operations):
                require(s.is_stoppable, "fallible structural action")
                self.fallible = True
        for s, initial, t in machine_layout.ordered:
            if s is machine_layout.root and not initial:
                continue
            require(
                len(s.transitions_from if not initial else s.init_transitions) <= 24,
                "local width",
            )
            if t.guard is not None:
                guard_body(machine_layout, t.guard)
            if t.event is not None:
                require(
                    not initial
                    and (
                        s.is_stoppable
                        or (s.regions and s.parent is machine_layout.root)
                    )
                    and not isinstance(t.guard, Boolean),
                    "inner poll or constant guard",
                )
            require(not self.raises(t.effects), "fallible effect")
            if initial:
                require(
                    t.guard is None
                    and t.event is None
                    and t.to_state is not EXIT_STATE,
                    "conditional init",
                )
            if s.parent is machine_layout.root:
                require(t.to_state is not EXIT_STATE, "main termination")
                if s.regions:
                    dest = machine_layout.root.substates[t.to_state]
                    require(dest.is_stoppable or dest.is_pseudo, "immediate mode loop")
        self.replay = bool(
            machine_layout.plan.hooks and machine_layout.plan.events and poll
        )
        for owner in self.owners:
            bound = 10 + self.visit(owner, owner)
            self.max_steps = max(bound, self.max_steps)
            require(
                bound < 960
                and bound + len(owner.regions) + 80
                < machine_layout.plan.arena_capacity,
                "steps or arena",
            )
        require(
            len(self.units) + len(self.links) == len(self.indices), "uncovered branch"
        )

    def raises(self, ops):
        machine_layout = self.l
        return bool(ops) and may_fail(
            render_c_action_body(
                ops,
                machine_layout.model.defines,
                machine_layout.cls,
                machine_layout.macro,
            )
        )

    def visit(self, owner, top):
        steps = 0
        for r in owner.regions.values():
            i = self.indices[r.path]
            require(len(r.init_transitions) == 1, "multiple local entries")
            child = r.substates[r.init_transitions[0].to_state]
            if child.regions:
                require(
                    len(r.substates) == 1
                    and not child.transitions_from
                    and not top.transitions_from,
                    "dynamic nested region",
                )
                self.links[i] = child
                steps += 4 + self.visit(child, top)
                continue
            require(child.is_stoppable, "transient region entry")
            self.units[i] = list(r.substates.values())
            cost = 3
            for s in self.units[i]:
                require(
                    s.is_stoppable or (s.is_pseudo and len(s.transitions_from) == 1),
                    "non-flat region",
                )
                self.wait |= bool(s.is_pseudo)
                for t in s.transitions_from:
                    if t.to_state is EXIT_STATE:
                        require(
                            s.is_stoppable and owner is top and top.transitions_from,
                            "no reachable join",
                        )
                        require(
                            not any(
                                self.raises(ops)
                                for ops in self.operations_for(s, "exit")
                            ),
                            "error on projected exit",
                        )
                    elif not r.substates[t.to_state].is_stoppable:
                        require(
                            s.is_stoppable
                            and not t.effects
                            and not self.operations_for(s, "exit"),
                            "stateful transient prefix",
                        )
                        cost = 5
            steps += cost
        return steps

"""Enumerate legal continuations and their operation blocks."""

from collections import defaultdict

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.render.c_kernel import _resolve, iter_action_items

from .classify import can_raise, guard_body
from .layout import require
from .owners import ExitPath


class Branches:
    """Paths shared by the Python planner and C-family code writers."""

    join = None
    owner = None
    metered_bank = False
    broadcast_events = ()
    flat_stages = False

    @staticmethod
    def target(s, initial, t):
        if t.to_state is EXIT_STATE:
            return s.parent
        return (s if initial else s.parent).substates[t.to_state]

    def follow(self, src, t):
        target = self.target(src, False, t)
        if t.to_state is EXIT_STATE or target.is_pseudo:
            return target.transitions_from
        return target.init_transitions

    def operations_for(self, s, stage):
        return [
            a.operations
            for a in map(_resolve, self.stages[s.path, stage])
            if not a.is_abstract and a.operations
        ]

    def transition_blocks(self, t):
        s, initial, _ = self.l.ordered[self.sids[id(t)]]
        blocks = [] if initial else self.operations_for(s, "exit")
        if t.effects:
            blocks.append(t.effects)
        if t.to_state is not EXIT_STATE:
            blocks += self.operations_for(self.target(s, initial, t), "enter")
        return blocks

    def rows(self, r, s, *, allow_exit):
        """Enumerate one region. Only its active owner can supply a continuation."""
        paths = []
        visits = 0

        def visit(node, initial, path):
            nonlocal visits
            visits += 1
            require(visits <= 80 and len(path) < 8, "local path budget")
            for t in node.init_transitions if initial else node.transitions_from:
                seq = path + [t]
                target = self.target(node, initial, t)
                if target is r:
                    require(allow_exit, "missing handoff")
                    paths.append((seq, True))
                elif target.is_stoppable:
                    paths.append((seq, False))
                else:
                    visit(
                        target,
                        t.to_state is not EXIT_STATE and not target.is_pseudo,
                        seq,
                    )

        visit(s, s is r or not (s.is_stoppable or s.is_pseudo), [])
        require(0 < len(paths) <= 36 or s.is_stoppable, "no local path")
        if s is not r and s.is_stoppable:
            paths.append(([], False))
        return paths


class Local(Branches):
    """Prove a local graph and bound its work before emitting any target code."""

    def __init__(self, machine_layout, poll):
        self.l = machine_layout
        self.poll = poll
        self.depth = 1
        self.join = None
        self.arms = 0
        self.nested = False
        self.fallible = False
        self.max_steps = 8
        owners = [s for s in machine_layout.states if s.regions]
        if len(machine_layout.plan.regions) > 144:
            from .events import ranges

            require(
                len(owners) == 1
                and len(machine_layout.plan.regions) <= 990
                and (len(machine_layout.plan.regions) <= 320 or not poll)
                and ranges(machine_layout) is not None,
                "bank topology",
            )
        require(
            len(owners) == 1 and 1 <= len(machine_layout.plan.regions) <= 990,
            "not a single owner",
        )
        self.owner = owner = owners[0]
        self.main = main = owner.parent
        require(main and 0 < len(main.path) <= 3 and not main.regions, "owner envelope")
        require(
            machine_layout.plan.region_depth <= 8
            and len(machine_layout.states)
            < (4400 if len(machine_layout.plan.regions) > 320 else 2400)
            and len(machine_layout.ordered)
            <= (8000 if len(machine_layout.plan.regions) > 320 else 4000)
            and not can_raise(machine_layout),
            "deep or fallible branch",
        )
        require(
            max(len(s.transitions_from) for s in machine_layout.states) <= 12,
            "wide local exits",
        )
        require(len(machine_layout.plan.var_names) <= 24, "projected variables")
        self.sids = {id(t): i for i, (_, _, t) in enumerate(machine_layout.ordered)}
        if owner.transitions_from:
            require(main is machine_layout.root, "nested join")
            self.join = ExitPath(self)
        require(
            all(
                s is owner or s.is_stoppable or (self.join and s.is_pseudo)
                for s in main.substates.values()
            ),
            "other group",
        )
        self.spine = [
            machine_layout.states[machine_layout.ids[main.path[:i]]]
            for i in range(1, len(main.path) + 1)
        ]
        for j, s in enumerate(self.spine):
            require(
                len(s.init_transitions) == 1
                and s.init_transitions[0].guard is None
                and s.init_transitions[0].event is None,
                "conditional spine",
            )
            if s is not main:
                require(
                    len(s.substates) == 1
                    and s.init_transitions[0].to_state == self.spine[j + 1].name,
                    "other spine state",
                )
        self.stages = defaultdict(list)
        for s, stage, item in iter_action_items(machine_layout.model):
            if any(s is a for a in self.spine):
                require(stage in ("aspect_before", "aspect_after"), "spine action")
            elif s is owner:
                require(
                    stage
                    in (
                        "enter",
                        "exit",
                        "during",
                        "during_before",
                        "during_after",
                        "aspect_before",
                        "aspect_after",
                    ),
                    "owner lifecycle",
                )
            elif s.path not in machine_layout.ids:
                require(
                    stage in ("aspect_before", "aspect_after"),
                    "group-local plain stage",
                )
            else:
                require(
                    not s.is_pseudo
                    and stage in ("enter", "exit", "during")
                    and (stage != "during" or s.is_stoppable),
                    "nonlocal stage",
                )
            self.stages[s.path, stage].append(item)
        require(
            not (self.join and self.stages[owner.path, "during_after"]),
            "plain after at completion",
        )
        self.conditional = False
        self.wait = bool(self.join and self.join.gates)
        self.units = []
        for r in machine_layout.plan.regions:
            require(len(r.init_transitions) == 1, "multiple region entry paths")
            t = r.init_transitions[0]
            require(
                t.to_state is not EXIT_STATE
                and r.substates[t.to_state].is_stoppable
                and t.event is None,
                "nonterminal region init",
            )
            if t.guard is not None:
                self.conditional = True
                self.wait = True
            states = [
                s for s in machine_layout.states if s.path[: len(r.path)] == r.path
            ]
            self.wait |= any(not z.is_stoppable for z in states)
            for s in states:
                require(not s.regions, "embedded group")
                if not s.is_stoppable and not s.is_pseudo:
                    require(1 <= len(s.init_transitions) <= 4, "unstable composite")
                if s.is_pseudo:
                    require(s.transitions_from, "empty pseudo")
            self.units.append(states)
        for s, initial, t in machine_layout.ordered:
            if s is machine_layout.root and not initial:
                continue
            if t.event is not None:
                require(
                    not initial
                    and (s.is_stoppable or s is owner)
                    and not isinstance(t.guard, Boolean),
                    "observable inner poll",
                )
            if t.guard is not None:
                guard_body(machine_layout, t.guard)
            if initial:
                require(t.to_state is not EXIT_STATE, "initial exit")
            if s.parent is main:
                require(t.to_state is not EXIT_STATE, "outer completion")
        if self.conditional:
            require(not self.stages[owner.path, "during_before"], "plain before trial")
            if main.init_transitions[0].to_state == owner.name:
                self.wait = True
        self.replay = bool(
            machine_layout.plan.hooks and machine_layout.plan.events and poll
        )
        if len(self.units) > 320:
            require(
                not self.join
                and not self.conditional
                and self.main is machine_layout.root,
                "wide region bank",
            )
            self.metered_bank = self.wait and 3 * len(self.units) >= 1000
            if self.metered_bank:
                self.broadcast_events = ranges(machine_layout)[2]

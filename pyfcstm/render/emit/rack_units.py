"""Visit statically owned region subtrees in declaration order, including hot starts."""

from collections import defaultdict

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.render.c_kernel import iter_action_items

from .classify import can_raise
from .forest import unconditional
from .indexed import LITERAL, guard_body, require
from .local_graph import BranchGraph


class OrderedSubtrees(BranchGraph):
    def __init__(self, machine_layout, poll):
        self.l = machine_layout
        self.poll = poll
        self.out = []
        self.count = self.projection = 0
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
        from .live_stages import Stages

        self.flat_stages = not any(
            g.startswith("aspect") and s is not self.owner
            for s, g, _ in iter_action_items(machine_layout.model)
        )
        self.writer = Stages(machine_layout, self.owner, self.emit)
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

    def branch(self, i, r, s):
        if not self.flat_stages:
            return super().branch(i, r, s)
        for path, done in self.rows(r, s):
            require(len(path) <= 1 and not done, "stage outside local row")
            self.count += 1
            require(self.count < 6400, "local text budget")
            self.emit(2, "if (" + (self.predicate(path[0]) if path else "1") + ") {")
            self.writer.commit(3, i, None if s is r else s, path[0] if path else None)
            self.emit(3, f"goto finished_{i};")
            self.emit(2, "}")
        self.emit(2, "return -1;")
        return 3

    def shared_stages(self, base):
        from .ordered import SHARED

        a = base.index("/* ---- aspects")
        b = base.index("/* ---- structural steps")
        code = SHARED.replace("@OWNER@", str(self.l.ids[self.owner.path]))
        code = code.replace(
            "    if (!c->before_done[0]) {",
            """    if (@P@scope_parent[state] == @ROOT_ID@) return @P@run_action(m,c,@P@states[state].during);
    if (!c->before_done[0]) {""",
        )
        return base[:a] + code + "\n" + base[b:]

    def emit_regions(self):
        from .uniform import normal, portable

        def unit(r):
            i = self.indices[r.path]
            mark = len(self.out)
            if i not in self.links:
                self.emit_unit(i, r)
                text = normal(self.l, i, "\n".join(self.out[mark:]))
                require(text is not None, "unpackable leaf")
                del self.out[mark:]
                return "    do {\n" + text + "\n    } while (0);"
            self.emit(1, f"slot = &fcx->ctx.regions[{i}];")
            self.emit(1, "if (slot->region_mode != @MM@_K_POST_CHILD_EXIT) {")
            self.emit(1, "if (!slot->size) {")
            self.execute(2, i, r.init_transitions[0])
            self.emit(1, "}")
            self.emit(1, "slot->frames[0].mode = @MM@_K_ACTIVE;")
            self.emit(1, "slot->frames[0].plain_before_pending = 0;")
            self.max_steps += 4
            for sub in self.links[i].regions.values():
                self.emit(1, unit(sub))
            self.emit(1, "}")
            text = "\n".join(self.out[mark:])
            del self.out[mark:]
            return text

        rows = [unit(r) for r in self.owner.regions.values()]
        packed = portable(rows, self.l, 0) if len(rows) >= 3 else None
        if not packed and self.l.native_proof:
            from .uniform import MEMBER, REAL, interleave

            groups = []
            for i, row in enumerate(rows):
                key = LITERAL.sub(
                    "@NUM@", MEMBER.sub("@FIELD@", REAL.sub("@REAL@", row))
                )
                groups.append((i, row, row, key))
            packed = interleave(groups, self.l)
        self.packed = len(rows) if packed else 0
        self.emit(0, packed or "\n".join(rows))


def lower(machine_layout, poll):
    graph = OrderedSubtrees(machine_layout, poll)
    result, stats = graph.compile()
    stats["fixed_owners"] = len(graph.links)
    return result, stats

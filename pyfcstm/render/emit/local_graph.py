"""Bounded paths inside a single parallel owner.

Accept local acyclic branches with ordered lifecycle actions, a guarded
first stable configuration and a terminal handoff to a main leaf. Each
branch is independent structurally but reads all preceding branch writes.
"""

from collections import defaultdict

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import render_c_action_body

from .action_fields import FIELD
from .bank_steps import BankSteps, eligible
from .bounded import helpers
from .checkpoint_search import ledgers
from .classify import can_raise
from .encoded_edges import StepCalls
from .event_regions import plan_scan
from .indexed import guard_body, require
from .mixed_units import Groups, cycle_wrapper
from .ordered import shared_actions
from .supervisor import Join
from .uniform import VALID, RegionRows, factor


class BranchGraph(Groups):
    flat_stages = False
    # Only the wide single owner can need the shared cycle counter. The
    # nested and multi-owner planners have smaller, statically proven bounds
    # and construct their own graphs without calling this initializer.
    metered_bank = False
    broadcast_events = ()
    flat_steps = False

    def __init__(self, machine_layout, poll):
        self.l = machine_layout
        self.poll = poll
        self.out = []
        self.count = 0
        self.depth = 1
        self.join = None
        self.arms = 0
        self.nested = False
        self.fallible = False
        self.max_steps = 8
        self.projection = 0
        owners = [s for s in machine_layout.states if s.regions]
        if len(machine_layout.plan.regions) > 144:
            from .event_regions import ranges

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
            self.join = Join(self)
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

    def project(self, d, blocks, prefix="view."):
        for ops in blocks:
            if not ops:
                continue
            raw = render_c_action_body(
                ops, self.l.model.defines, self.l.cls, self.l.macro
            )
            lines = VALID.sub("", raw).splitlines()[2:-1]
            require(
                all("#" not in z and "return" not in z for z in lines),
                "expression projection",
            )
            self.emit(d, "{")
            for line in lines:
                self.emit(d + 1, FIELD.sub(lambda m: prefix + m[1], line))
            self.emit(d, "}")

    def entry_test(self):
        self.emit(
            0,
            """static int @P@accept_group(@T@Priv *fcx, int tid)
{
    @M@ *machine = @P@pub(fcx);
    @M@Vars view = fcx->ctx.vars;
    (void)machine; (void)view;
    switch (tid) {""",
        )
        for s, initial, t in self.l.ordered:
            if (
                s if initial else s.parent
            ) is self.main and t.to_state == self.owner.name:
                self.emit(1, "case %d:" % self.sids[id(t)])
                self.project(2, self.transition_blocks(t))
                self.emit(2, "break;")
        self.emit(1, "default: return 0;")
        self.emit(1, "}")
        # The live initialization order is effect, enter, outer aspects, leaf
        # during, then branch after. Only values observed by later guards matter.
        for i, r in enumerate(self.l.plan.regions):
            t = r.init_transitions[0]
            target = r.substates[t.to_state]
            if t.guard is not None:
                expr = FIELD.sub(lambda m: "view." + m[1], guard_body(self.l, t.guard))
                self.emit(1, "if (!(" + expr + ")) return 0;")
            if i + 1 < len(self.units):
                self.project(1, self.transition_blocks(t))
                if i == 0:
                    for s in self.spine + [self.owner]:
                        self.project(1, self.operations_for(s, "aspect_before"))
                self.project(
                    1,
                    self.operations_for(r, "aspect_before")
                    + self.operations_for(target, "during")
                    + self.operations_for(r, "aspect_after"),
                )
        self.emit(1, "return 1;")
        self.emit(0, "}")

    def rows(self, r, s):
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
                    require(self.join, "missing handoff")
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

    def branch(self, i, r, s):
        cost = 1
        for seq, done in self.rows(r, s):
            self.count += 1
            require(
                self.count <= (13000 if len(self.units) > 320 else 6500),
                "local text budget",
            )
            cost = max(
                cost,
                1
                + len(seq)
                + sum(
                    getattr(self.l.ordered[self.sids[id(t)]][0], "is_pseudo", False)
                    for t in seq
                ),
            )
            if not seq:
                if not self.flat_steps:
                    self.emit(
                        2,
                        "if (@P@run_leaf_during(fcx,&fcx->ctx,%d) < 0) return 0;"
                        % self.l.ids[s.path],
                    )
                self.finish_branch(2, i)
                continue
            self.emit(2, "if (" + self.predicate(seq[0]) + ") {")
            fields = any(
                t.guard is not None and FIELD.search(guard_body(self.l, t.guard))
                for t in seq[1:]
            )
            blocks = [self.transition_blocks(t) for t in seq]
            project = bool((fields and any(blocks[:-1])) or done)
            d = 3
            if project:
                self.projection += 1
                self.emit(d, "@M@Vars view = fcx->ctx.vars;")
            for j, t in enumerate(seq):
                if j:
                    require(t.event is None, "late event")
                    if t.guard is not None:
                        test = FIELD.sub(
                            lambda m: (
                                "view." + m[1] if project else "fcx->ctx.vars." + m[1]
                            ),
                            guard_body(self.l, t.guard),
                        )
                        self.emit(d, "if (" + test + ") {")
                        d += 1
                if project and (j + 1 < len(seq) or done):
                    self.project(d, blocks[j])
            if done:
                self.emit(
                    d, "if (remaining < 0) remaining = @P@live_regions(&fcx->ctx);"
                )
                self.emit(
                    d, "if (remaining == 1) handoff = @P@continuation(fcx,&view);"
                )
                self.emit(d, "if (remaining > 1 || handoff) {")
                d += 1
                self.emit(d, "--remaining;")
            if self.metered_bank:
                # The failed guard case costs one during step. A successful
                # two-edge path adds one AFTER_ENTRY and one onward step.
                require(len(seq) in (1, 2) and not done, "unbounded metered path")
                if len(seq) == 2:
                    self.emit(
                        d, "if ((steps += 2) >= @MM@_K_STEP_LIMIT) goto limit_reached;"
                    )
            for t in seq:
                self.execute(d, i, t)
            if not done:
                self.emit(d, "slot->frames[slot->size-1].mode = @MM@_K_ACTIVE;")
            self.finish_branch(d, i)
            while d > 2:
                d -= 1
                self.emit(d, "}")
        self.emit(2, "return -1;")
        return cost

    def finish_branch(self, depth, index):
        """Flush per-region aspects on every successful path, including a stay."""
        if self.l.aspects and not self.flat_stages:
            self.emit(
                depth,
                f"if (@P@flush_after(fcx,&fcx->ctx,@NS@ + {index}) < 0) return 0;",
            )
        self.emit(depth, f"goto finished_{index};")

    def emit_regions(self):
        regions = RegionRows(self.out)
        for i, r in enumerate(self.l.plan.regions):
            self.emit_unit(i, r)
            regions.finish()
        return regions

    def emit_unit(self, i, r):
        machine_layout = self.l
        self.emit(1, f"slot = &fcx->ctx.regions[{i}];")
        self.emit(
            1, f"if (slot->region_mode == @MM@_K_POST_CHILD_EXIT) goto finished_{i};"
        )
        if self.metered_bank:
            self.emit(1, "if (++steps >= @MM@_K_STEP_LIMIT) goto limit_reached;")
        self.emit(1, "switch (!slot->size ? -1 : slot->frames[slot->size-1].state) {")
        cost = 1
        for s in [r] + self.units[i]:
            self.emit(1, "case %d:" % (-1 if s is r else machine_layout.ids[s.path]))
            cost = max(cost, self.branch(i, r, s))
        self.max_steps += cost
        self.emit(1, "default: return 0;")
        self.emit(1, "}")
        self.emit(0, f"finished_{i}:;")

    def compile(self, events=None, compact=False):
        machine_layout = self.l
        scan = None
        if self.wait and not self.conditional and not (self.join and self.join.finish):
            scan = plan_scan(
                machine_layout, events, guarded=True, metered=self.metered_bank
            )
        if compact and scan is not None:
            self.step_calls = StepCalls(scan.count)
            self.flat_steps = eligible(machine_layout)
        if self.conditional:
            self.entry_test()
        if self.join:
            self.join.start()
        self.emit(
            0,
            """static int @P@advance_local(@T@Priv *fcx)
{
    @M@ *machine = @P@pub(fcx);
    @T@RegionStack *slot;""",
        )
        if self.join:
            self.emit(1, "int remaining=-1, handoff=0;")
        if self.metered_bank:
            self.emit(1, "int steps = 0;")
        self.emit(1, "(void)machine;")
        if machine_layout.aspects:
            self.emit(1, "memset(fcx->ctx.before_done,0,sizeof(fcx->ctx.before_done));")
            self.emit(
                1, "memset(fcx->ctx.after_pending,0,sizeof(fcx->ctx.after_pending));"
            )
        depth = len(self.main.path)
        self.emit(1, "switch (fcx->ctx.main.frames[fcx->ctx.main.size-1].state) {")
        for s in self.spine + list(self.main.substates.values()):
            self.emit(1, "case %d:" % machine_layout.ids[s.path])
            if s is self.owner:
                self.emit(2, "goto branches;")
                continue
            if s in self.spine and s is not self.main:
                self.execute(2, -1, s.init_transitions[0])
                self.emit(2, "/* fall through */")
                continue
            for t in s.init_transitions if s is self.main else s.transitions_from:
                test = self.predicate(t)
                if t.to_state == self.owner.name and self.conditional:
                    test += " && @P@accept_group(fcx,%d)" % self.sids[id(t)]
                self.emit(2, "if (" + test + ") {")
                self.execute(3, -1, t)
                if t.to_state == self.owner.name:
                    self.emit(3, "goto branches;")
                else:
                    self.emit(3, f"fcx->ctx.main.frames[{depth}].mode=@MM@_K_ACTIVE;")
                    self.emit(3, "return @P@flush_after(fcx,&fcx->ctx,-1) == 0;")
                self.emit(2, "}")
            if s is self.main or s.is_pseudo:
                self.emit(2, "return -1;")
            else:
                self.emit(
                    2,
                    "if (@P@run_leaf_during(fcx,&fcx->ctx,%d) < 0) return 0;"
                    % machine_layout.ids[s.path],
                )
                self.emit(2, "return @P@flush_after(fcx,&fcx->ctx,-1) == 0;")
        self.emit(1, "default: return 0;")
        self.emit(1, "}")
        self.emit(0, "branches:")
        self.emit(1, f"fcx->ctx.main.frames[{depth}].mode = @MM@_K_ACTIVE;")
        if self.stages[self.owner.path, "during_before"]:
            self.emit(
                1,
                f"if (fcx->ctx.main.frames[{depth}].plain_before_pending) fcx->ctx.regions[0].plain_before_pending = 1;",
            )
        self.emit(1, f"fcx->ctx.main.frames[{depth}].plain_before_pending=0;")
        regions = self.emit_regions()
        if len(self.units) > 144:
            # ranges() guarantees one owner, unconditional stable starts, no
            # exit, no during or hook, and at most one inner pseudo per path.
            # advance_stack charges the first edge, the transient AFTER_ENTRY
            # and its outgoing edge. A stable AFTER_ENTRY returns uncharged.
            # A restored transient starts later. A miss charges only during.
            # Failed candidates run in a separate, bounded feasibility search.
            require(
                not self.join
                and not self.conditional
                and self.main is machine_layout.root,
                "bank scope",
            )
            self.max_steps = 8 + 3 * len(self.units)
            if len(self.units) > 320:
                self.max_steps = (3 if self.wait else 1) * len(self.units)
        require(
            (
                self.metered_bank
                or self.max_steps
                < (
                    1000
                    if len(self.units) > 320
                    else 980
                    if len(self.units) > 144
                    else 950
                )
            )
            and min(1000, self.max_steps) + len(self.units) + 180
            < machine_layout.plan.arena_capacity,
            "bounded unit work",
        )
        if self.join:
            self.join.end()
        self.emit(
            1,
            "return 1;"
            if self.flat_steps
            else "return @P@flush_after(fcx,&fcx->ctx,-1) == 0;",
        )
        if self.metered_bank:
            self.emit(0, "limit_reached:")
            self.emit(1, "@P@fail(fcx, @MM@_K_E_STEP,")
            self.emit(
                2,
                '"Speculative DFS exceeded the step safety limit (1000) without reaching a stoppable state or pruning; "',
            )
            self.emit(
                2,
                '"the state machine likely contains an invalid unbounded pseudo-state or transition chain.");',
            )
            self.emit(1, "return 0;")
        self.emit(0, "}")
        columns = None
        if regions is None:
            # A fixed nested tree packs subtrees in its own visit order.
            body, count = "\n".join(self.out), self.packed
        else:
            body, count = factor(regions, machine_layout, scan=scan)
            if self.step_calls is not None:
                columns = self.step_calls.columns() if regions.scan else None
                if columns is None:
                    # A split loop or irregular edge column needs the full
                    # lifecycle and each original id. Build its row plan once
                    # with packing disabled, leaving the storage choice intact.
                    return BranchGraph(machine_layout, self.poll).compile(events)
        require(len(body) <= 700000, "local output budget")
        aspects = None
        if machine_layout.aspects:
            aspects = (
                shared_actions(machine_layout.ids[self.owner.path], top_level=True)
                if self.flat_stages
                else ledgers(machine_layout)
            )
        base = helpers(machine_layout, True, False, aspects=aspects)
        plan = "fcx->hooks != NULL" if self.replay else "0"
        if self.metered_bank:
            # The maximum number of active branches is N. One private event
            # can add at most two steps, independent of duplicate packets.
            # A broadcast may affect every branch. Validate it on the copy.
            plan = "fcx->events.count > %du" % ((999 - len(self.units)) // 2)
            for event_id in self.broadcast_events:
                plan += " || @P@event_active(fcx, &fcx->ctx, %d)" % event_id
        safe = bool(self.wait or self.replay)
        wrapper = cycle_wrapper(machine_layout, plan, safe, self.wait)
        details = dict(
            slots=0,
            snapshot=safe,
            guard_restart=bool(self.wait),
            single_scope=self.flat_stages or not machine_layout.aspects,
            paths=self.count,
            projected=self.projection,
            factored=count,
            features=["bounded_branch_rows"],
            poll_probe="projected" if self.join and self.join.calls else "",
            guard_entry=self.conditional,
            ordered_join=0 if not self.join else len(self.join.finish),
            direct_chars=len(body),
            poll_barrier=self.replay,
            steps_bound=self.max_steps,
            runtime_steps=bool(self.metered_bank),
        )
        if regions is not None and regions.scan:
            base = regions.scan.helper() + base
            details["region_scan"] = regions.scan.metadata()
            if columns is not None:
                details["bank"] = BankSteps(
                    regions.scan.helper(),
                    body + "\n" + wrapper,
                    columns,
                    self.flat_steps,
                )
                body = columns.bind(body)
        return machine_layout.fill(base + body + "\n" + wrapper), details


def lower(machine_layout, poll, events, compact):
    return BranchGraph(machine_layout, poll).compile(events, compact)

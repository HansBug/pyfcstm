"""Bounded paths inside a single parallel owner.

Accept local acyclic branches with ordered lifecycle actions, a guarded
first stable configuration and a terminal handoff to a main leaf. Each
branch is independent structurally but reads all preceding branch writes.
"""

from pyfcstm.render.c_runtime import render_c_action_body

from ...analysis.branches import Local
from ...analysis.classify import FIELD, guard_body
from ...analysis.events import plan_scan
from ...analysis.layout import require
from ..columns.bank_steps import BankSteps, StepCalls, eligible
from ..columns.uniform import VALID, RegionRows, factor
from ..requirements import LocalCommit, Requirements
from ..search.bounded import helpers
from ..search.transaction import ledgers
from .mixed_units import EdgeWriter


class BranchWriter(EdgeWriter):
    """Emit a bounded local graph in region visit order."""

    def __init__(self, graph):
        super().__init__(graph)
        self.max_steps = graph.max_steps
        self.flat_steps = False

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
            ) is self.graph.main and t.to_state == self.owner.name:
                self.emit(1, "case %d:" % self.graph.sids[id(t)])
                self.project(2, self.graph.transition_blocks(t))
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
            if i + 1 < len(self.graph.units):
                self.project(1, self.graph.transition_blocks(t))
                if i == 0:
                    for s in self.graph.spine + [self.owner]:
                        self.project(1, self.graph.operations_for(s, "aspect_before"))
                self.project(
                    1,
                    self.graph.operations_for(r, "aspect_before")
                    + self.graph.operations_for(target, "during")
                    + self.graph.operations_for(r, "aspect_after"),
                )
        self.emit(1, "return 1;")
        self.emit(0, "}")

    def branch(self, i, r, s):
        cost = 1
        for seq, done in self.graph.rows(r, s, allow_exit=self.join is not None):
            self.count += 1
            require(
                self.count <= (13000 if len(self.graph.units) > 320 else 6500),
                "local text budget",
            )
            cost = max(
                cost,
                1
                + len(seq)
                + sum(
                    getattr(
                        self.l.ordered[self.graph.sids[id(t)]][0], "is_pseudo", False
                    )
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
            blocks = [self.graph.transition_blocks(t) for t in seq]
            project = bool((fields and any(blocks[:-1])) or done)
            d = 3
            if project:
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
            if self.graph.metered_bank:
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
        if self.l.aspects and not self.graph.flat_stages:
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
        if self.graph.metered_bank:
            self.emit(1, "if (++steps >= @MM@_K_STEP_LIMIT) goto limit_reached;")
        self.emit(1, "switch (!slot->size ? -1 : slot->frames[slot->size-1].state) {")
        cost = 1
        for s in [r] + self.graph.units[i]:
            self.emit(1, "case %d:" % (-1 if s is r else machine_layout.ids[s.path]))
            cost = max(cost, self.branch(i, r, s))
        self.max_steps += cost
        self.emit(1, "default: return 0;")
        self.emit(1, "}")
        self.emit(0, f"finished_{i}:;")

    def compile(self, events=None, compact=False):
        machine_layout = self.l
        scan = None
        if (
            self.graph.wait
            and not self.graph.conditional
            and not (self.join and self.join.finish)
        ):
            scan = plan_scan(
                machine_layout, events, guarded=True, metered=self.graph.metered_bank
            )
        if compact and scan is not None:
            self.step_calls = StepCalls(scan.count)
            self.flat_steps = eligible(machine_layout)
        if self.graph.conditional:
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
        if self.graph.metered_bank:
            self.emit(1, "int steps = 0;")
        self.emit(1, "(void)machine;")
        if machine_layout.aspects:
            self.emit(1, "memset(fcx->ctx.before_done,0,sizeof(fcx->ctx.before_done));")
            self.emit(
                1, "memset(fcx->ctx.after_pending,0,sizeof(fcx->ctx.after_pending));"
            )
        depth = len(self.graph.main.path)
        self.emit(1, "switch (fcx->ctx.main.frames[fcx->ctx.main.size-1].state) {")
        for s in self.graph.spine + list(self.graph.main.substates.values()):
            self.emit(1, "case %d:" % machine_layout.ids[s.path])
            if s is self.owner:
                self.emit(2, "goto branches;")
                continue
            if s in self.graph.spine and s is not self.graph.main:
                self.execute(2, -1, s.init_transitions[0])
                self.emit(2, "/* fall through */")
                continue
            for t in s.init_transitions if s is self.graph.main else s.transitions_from:
                test = self.predicate(t)
                if t.to_state == self.owner.name and self.graph.conditional:
                    test += " && @P@accept_group(fcx,%d)" % self.graph.sids[id(t)]
                self.emit(2, "if (" + test + ") {")
                self.execute(3, -1, t)
                if t.to_state == self.owner.name:
                    self.emit(3, "goto branches;")
                else:
                    self.emit(3, f"fcx->ctx.main.frames[{depth}].mode=@MM@_K_ACTIVE;")
                    self.emit(3, "return @P@flush_after(fcx,&fcx->ctx,-1) == 0;")
                self.emit(2, "}")
            if s is self.graph.main or s.is_pseudo:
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
        if self.graph.stages[self.owner.path, "during_before"]:
            self.emit(
                1,
                f"if (fcx->ctx.main.frames[{depth}].plain_before_pending) fcx->ctx.regions[0].plain_before_pending = 1;",
            )
        self.emit(1, f"fcx->ctx.main.frames[{depth}].plain_before_pending=0;")
        regions = self.emit_regions()
        if len(self.graph.units) > 144:
            # ranges() guarantees one owner, unconditional stable starts, no
            # exit, no during or hook, and at most one inner pseudo per path.
            # advance_stack charges the first edge, the transient AFTER_ENTRY
            # and its outgoing edge. A stable AFTER_ENTRY returns uncharged.
            # A restored transient starts later. A miss charges only during.
            # Failed candidates run in a separate, bounded feasibility search.
            require(
                not self.join
                and not self.graph.conditional
                and self.graph.main is machine_layout.root,
                "bank scope",
            )
            self.max_steps = 8 + 3 * len(self.graph.units)
            if len(self.graph.units) > 320:
                self.max_steps = (3 if self.graph.wait else 1) * len(self.graph.units)
        require(
            (
                self.graph.metered_bank
                or self.max_steps
                < (
                    1000
                    if len(self.graph.units) > 320
                    else 980
                    if len(self.graph.units) > 144
                    else 950
                )
            )
            and min(1000, self.max_steps) + len(self.graph.units) + 180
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
        if self.graph.metered_bank:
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
            body = "\n".join(self.out)
        else:
            body, _ = factor(regions, machine_layout, scan=scan)
            if self.step_calls is not None:
                columns = self.step_calls.columns() if regions.scan else None
                if columns is None:
                    # A split loop or irregular edge column needs the full
                    # lifecycle and each original id. Build its row plan once
                    # with packing disabled, leaving the storage choice intact.
                    return BranchWriter(Local(machine_layout, self.poll)).compile(
                        events
                    )
        require(len(body) <= 700000, "local output budget")
        aspects = None
        if machine_layout.aspects:
            aspects = (
                machine_layout.sections.region.shared(
                    machine_layout.values,
                    machine_layout.ids[self.owner.path],
                    top_level=True,
                )
                if self.graph.flat_stages
                else ledgers(machine_layout)
            )
        base = helpers(machine_layout, True, False, aspects=aspects)
        plan = "fcx->hooks != NULL" if self.graph.replay else "0"
        if self.graph.metered_bank:
            # The maximum number of active branches is N. One private event
            # can add at most two steps, independent of duplicate packets.
            # A broadcast may affect every branch. Validate it on the copy.
            plan = "fcx->events.count > %du" % ((999 - len(self.graph.units)) // 2)
            for event_id in self.graph.broadcast_events:
                plan += " || @P@event_active(fcx, &fcx->ctx, %d)" % event_id
        if self.graph.conditional:
            # An initial edge above the group can already have written fields
            # when a guarded region refuses entry on the first cycle.
            plan = "!fcx->started || " + plan
        safe = bool(self.graph.wait or self.graph.replay)
        bank = None
        if regions is not None and regions.scan:
            scanner = machine_layout.sections.region.next_region(
                machine_layout.values, regions.scan
            )
            base = scanner + base
            if columns is not None:
                bank = BankSteps(
                    scanner,
                    body + "\n",
                    columns,
                    self.flat_steps,
                )
                body = columns.bind(body)
        return machine_layout.fill(base + body + "\n"), Requirements(
            commit=LocalCommit(machine_layout.fill(plan)),
            snapshot=safe,
            guard_restart=bool(self.graph.wait),
            single_scope=self.graph.flat_stages or not machine_layout.aspects,
            poll_probe="projected" if self.join and self.join.path.calls else "",
            runtime_steps=bool(self.graph.metered_bank),
            share_actions=bool(regions is not None and regions.scan),
            bank=bank,
        )


def lower(machine_layout, poll, events, compact):
    return BranchWriter(Local(machine_layout, poll)).compile(events, compact)

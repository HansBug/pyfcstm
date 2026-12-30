"""Lower independent local hierarchies with observable calls and guarded leaves.

Outgoing rows retain the original order of guards, hooks and during actions. Poll results are cached before any visible hook is replayed.
"""

from pyfcstm.dsl import EXIT_STATE

from ...analysis.classify import FIELD, guard_body
from ...analysis.groups import Mixed
from ...analysis.layout import require
from ..columns.uniform import RegionRows, factor
from ..requirements import LocalCommit, Requirements
from ..search.bounded import helpers
from .live_stages import Commit
from .region_exit import Join


class EdgeWriter:
    """Native operations on an already validated branch layout."""

    step_calls = None

    def __init__(self, graph):
        self.graph = graph
        self.l = graph.l
        self.poll = graph.poll
        self.owner = graph.owner
        self.join = Join(self, graph.join) if graph.join else None
        self.out = []
        self.count = 0

    def emit(self, d, text):
        self.out.append("    " * d + text)

    def predicate(self, t):
        factors = []
        if t.event is not None:
            factors.append(
                "@P@event_active(fcx,&fcx->ctx,%d)" % self.l.plan.event_id(t.event)
            )
        if t.guard is not None:
            factors.append(
                FIELD.sub(
                    lambda m: "fcx->ctx.vars." + m[1], guard_body(self.l, t.guard)
                )
            )
        return " && ".join("(" + z + ")" for z in factors) or "1"

    def execute(self, d, i, t):
        tid = self.graph.sids[id(t)]
        kind = "initial" if self.l.ordered[tid][1] else "transition"
        argument = tid if self.step_calls is None else self.step_calls.record(i, tid)
        self.emit(
            d, f"if (@P@execute_{kind}(fcx,&fcx->ctx,{i},{argument}) < 0) return 0;"
        )


class Groups(EdgeWriter):
    def __init__(self, machine_layout, poll):
        super().__init__(Mixed(machine_layout, poll))
        self.writer = Commit(self)

    def choose(self, i, r, s, d, seq):
        if self.join and seq and seq[0].to_state is EXIT_STATE:
            require(len(seq) == 1, "unexpected completion suffix")
            self.join.exit(i, r, s, d, seq[0])
            return
        if self.writer:
            self.writer.apply(self, r, s, d, seq)
            self.emit(d, f"goto finished_{i};")
            return
        for t in seq:
            self.execute(d, i, t)
        if not seq:
            self.emit(
                d,
                "if (@P@run_leaf_during(fcx,&fcx->ctx,%d) < 0) return 0;"
                % self.l.ids[s.path],
            )
        self.emit(d, "slot->frames[slot->size-1].mode = @MM@_K_ACTIVE;")
        self.emit(d, f"goto finished_{i};")

    def row(self, i, r, s):
        if self.graph.needs_value:
            from .projected_exit import local_row

            return local_row(self, i, r, s)
        initial = s is r or not (s.is_stoppable or s.is_pseudo)
        for t in s.init_transitions if initial else s.transitions_from:
            self.emit(2, "if (" + self.predicate(t) + ") {")
            if (self.join and t.to_state is EXIT_STATE) or self.graph.target(
                s, initial, t
            ).is_stoppable:
                self.choose(i, r, s, 3, [t])
            else:
                for u in self.graph.follow(s, t):
                    self.emit(3, "if (" + self.predicate(u) + ") {")
                    self.choose(i, r, s, 4, [t, u])
                    self.emit(3, "}")
            self.emit(2, "}")
        if s is not r and s.is_stoppable:
            self.choose(i, r, s, 2, [])
        self.emit(2, "return -1;")

    def compile(self):
        machine_layout = self.l
        if self.join:
            self.join.start()
        self.emit(
            0,
            """static int @P@advance_local(@T@Priv *fcx)
{
    @M@ *machine = @P@pub(fcx);
    @T@RegionStack *slot;"""
            + ("\n    int remaining=-1, handoff=0;" if self.join else "")
            + """
    (void)machine;
    fcx->ctx.before_done[0] = 0;
    switch (fcx->ctx.main.frames[fcx->ctx.main.size-1].state) {""",
        )
        for s in [machine_layout.root] + list(machine_layout.root.substates.values()):
            self.emit(1, "case %d:" % machine_layout.ids[s.path])
            if s is self.owner:
                self.emit(2, "goto group;")
                continue
            for t in (
                s.init_transitions if s is machine_layout.root else s.transitions_from
            ):
                self.emit(2, "if (" + self.predicate(t) + ") {")
                self.execute(3, -1, t)
                if t.to_state == self.owner.name:
                    self.emit(3, "goto group;")
                else:
                    self.emit(
                        3, "fcx->ctx.main.frames[1].mode = @MM@_K_ACTIVE; return 1;"
                    )
                self.emit(2, "}")
            if s is machine_layout.root or s.is_pseudo:
                self.emit(2, "return -1;")
            else:
                self.emit(
                    2,
                    "return @P@run_action(fcx,&fcx->ctx,@P@states[%d].during) == 0;"
                    % machine_layout.ids[s.path],
                )
        self.emit(1, "default: return 0;")
        self.emit(1, "}")
        self.emit(0, "group:")
        self.emit(1, "fcx->ctx.main.frames[1].mode = @MM@_K_ACTIVE;")
        self.emit(1, "fcx->ctx.main.frames[1].plain_before_pending = 0;")
        regions = RegionRows(self.out)
        for i, r in enumerate(machine_layout.plan.regions):
            self.emit(1, f"slot = &fcx->ctx.regions[{i}];")
            self.emit(
                1,
                f"if (slot->region_mode == @MM@_K_POST_CHILD_EXIT) goto finished_{i};",
            )
            self.emit(
                1, "switch (!slot->size ? -1 : slot->frames[slot->size-1].state) {"
            )
            self.emit(1, "case -1:")
            self.row(i, r, r)
            for s in self.graph.region_states[i]:
                self.emit(1, f"case {machine_layout.ids[s.path]}:")
                self.row(i, r, s)
            self.emit(1, "default: return 0;")
            self.emit(1, "}")
            self.emit(0, f"finished_{i}:;")
            regions.finish()
        if self.join:
            self.join.end()
        self.emit(1, "return @P@flush_after(fcx,&fcx->ctx,-1) == 0;")
        self.emit(0, "}")
        body, _ = factor(regions, machine_layout)
        require(len(body) < 500000, "mixed unit source budget")
        aspects = None
        if machine_layout.aspects:
            aspects = machine_layout.sections.region.shared(
                machine_layout.values,
                machine_layout.ids[self.owner.path],
                top_level=len(machine_layout.root.substates) > 1,
            )
            require(
                self.join
                or len(machine_layout.root.substates) == 1
                or all(
                    not self.graph.stages[s.path, "during"]
                    and not self.graph.stages[s.path, "enter"]
                    for s in machine_layout.root.substates.values()
                    if s is not self.owner
                ),
                "main during with shared aspect",
            )
        base = helpers(machine_layout, True, False, aspects=aspects)
        prep = " || ".join(sorted(self.graph.keys)) or "0"
        if self.graph.replay:
            prep = "fcx->hooks != NULL || (" + prep + ")"
        return machine_layout.fill(base + body + "\n"), Requirements(
            commit=LocalCommit(machine_layout.fill(prep)),
            snapshot=self.graph.safety,
            single_scope=True,
            poll_probe="projected" if self.join and self.join.path.calls else "",
            guard_restart=bool(self.graph.wait),
            preflight=bool(self.graph.fallible),
        )


def lower(machine_layout, poll):
    return Groups(machine_layout, poll).compile()

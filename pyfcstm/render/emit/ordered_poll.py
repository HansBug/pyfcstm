"""Preserve observable stack and variable views on hierarchical event probes.

For sequential machines the chosen edge from the live source is checked
in declaration order. Its inner search probes siblings in reverse order
before visiting the preferred continuation. Only a first probe invokes a
provider. Restrict projections to non-failing, non-reentrant lifecycle rows.
"""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import iter_action_items

from .classify import can_raise
from .indexed import require
from .sequential_rows import Rows


def allowed(machine_layout, guarded=False):
    require(
        not machine_layout.plan.regions
        and machine_layout.within_limits
        and not machine_layout.aspects,
        "poll needs an acyclic sequential tree",
    )
    from .expansion_bounds import shallow_dispatch

    wide = shallow_dispatch(machine_layout)
    require(
        wide
        or (
            len(machine_layout.ordered) <= 2400
            and len(machine_layout.states) <= 720
            and machine_layout.plan.main_depth <= 12
        ),
        "event expansion budget",
    )
    require(
        len(machine_layout.plan.var_names) <= 18
        and (guarded or not can_raise(machine_layout)),
        "projection budget or error order",
    )
    require(
        not machine_layout.root.is_leaf_state
        and all(len(s.init_transitions) <= 12 for s in machine_layout.states),
        "initial fanout",
    )
    require(
        all(
            len(s.transitions_from) <= 20
            or (
                machine_layout.native_proof
                and not any(t.event is not None for _, _, t in machine_layout.ordered)
                and s.is_stoppable
                and len(s.transitions_from) <= (1025 if wide else 512)
            )
            for s in machine_layout.states
        ),
        "observable fanout",
    )
    for s, g, item in iter_action_items(machine_layout.model):
        require(
            not s.is_pseudo
            and g in ("enter", "exit", "during")
            and (g != "during" or s.is_stoppable),
            "complex stage",
        )
        require(not (s is machine_layout.root and g == "enter"), "cold effects")
    for s, first, t in machine_layout.ordered:
        if first:
            require(
                t.to_state is not EXIT_STATE and t.event is None,
                "observed initial event",
            )


def cached(idx):
    word = "@MM@_EVENTSET_WORD_BITS_INTERNAL"
    return f"(fcx->events.active_bitset[{idx}u/{word}] & (1ul<<({idx}u%{word})))"


def eager(em, d, s, choices, values, undo, known):
    if not em.poll:
        return
    events = [
        em.l.plan.event_id(t.event) for t in reversed(choices) if t.event is not None
    ]
    events = [i for i in dict.fromkeys(events) if i not in known]
    if not events:
        return
    known.update(events)
    em.probes += len(events)
    em.emit(d, "{")
    em.emit(d + 1, "@M@Vars branch=fcx->ctx.vars;")
    if undo:
        em.emit(d + 1, "fcx->ctx.vars=original;")
    else:
        for key, value in values.items():
            em.emit(d + 1, f"branch.{key}={value};")
    for i in events:
        em.emit(d + 1, f"@P@probe_state(fcx,&branch,{em.l.ids[s.path]},{i});")
    if undo:
        em.emit(d + 1, "fcx->ctx.vars=branch;")
    em.emit(d, "}")


class ProjectedRows(Rows):
    nested_checks = True

    def edge(self, d, s, initial, t):
        self.path.append((initial, self.ids[id(t)]))
        super().edge(d, s, initial, t)
        self.path.pop()

    def commit(self, d, target):
        if not self.replay:
            super().commit(d, target)
            return
        self.emit(d, "fcx->ctx.vars=original;")
        self.emit(d, "fcx->hooks_live=1;")
        if self.current is self.l.root:
            self.emit(d, "if (!fcx->started) {")
            self.emit(d + 1, "fcx->ctx.main.size=0;")
            self.emit(
                d + 1, "if (@P@enter_state(fcx,&fcx->ctx,-1,@ROOT_ID@)<0) return 0;"
            )
            self.emit(d, "}")
        for first, tid in self.path:
            method = "initial" if first else "transition"
            self.emit(
                d, f"if (@P@execute_{method}(fcx,&fcx->ctx,-1,{tid})<0) return 0;"
            )
        self.emit(
            d,
            "if (!fcx->ctx.ended) fcx->ctx.main.frames[fcx->ctx.main.size-1].mode=@MM@_K_ACTIVE;",
        )
        self.emit(d, "fcx->hooks_live=0;")
        self.emit(d, "fcx->started=1;")
        self.emit(d, "return 1;")

    def stable(self, d, s):
        self.emit(d, "fcx->hooks_live=1;")
        self.emit(
            d,
            f"if (@P@run_leaf_during(fcx,&fcx->ctx,{self.l.ids[s.path]})<0) return 0;",
        )
        self.emit(d, "fcx->hooks_live=0;")

    def group(self, d, s, initial, top):
        rows = s.init_transitions if initial else s.transitions_from
        prior = self.known
        self.known = set() if top else set(prior)
        if not top:
            eager(self, d, s, rows, {}, True, self.known)
        if (
            top
            and not initial
            and len(rows) > 20
            and not any(t.event is not None for _, _, t in self.l.ordered)
            and self.index
            and self.index.source == self.l.ids[s.path]
        ):
            self.packed(d, s, rows)
            self.known = prior
            return
        require(len(rows) <= 20, "observable row budget")
        for t in rows:
            self.edge(d, s, initial, t)
        self.known = prior

    def test(self, t):
        test = super().test(t)
        if not self.poll or t.event is None:
            return test
        idx = self.l.plan.event_id(t.event)
        if idx in self.known:
            return test.replace(
                "@P@event_active(fcx, &fcx->ctx, %d)" % idx, cached(idx)
            )
        self.known.add(idx)
        return test

    def compile(self):
        self.probes = 0
        self.replay = bool(self.l.plan.hooks)
        self.path = []
        self.ids = {id(t): i for i, (_, _, t) in enumerate(self.l.ordered)}
        self.known = set()
        text, note = super().compile()
        require(not self.deferred, "additional observer staging")
        note["live_winner"] = self.replay
        if self.probes or self.replay:
            symbol = self.l.fill("    int source = fcx->started ?")
            require(text.count(symbol) == 1, "missing snapshot anchor")
            text = text.replace(
                symbol, self.l.fill("    @M@Vars original = fcx->ctx.vars;\n") + symbol
            )
        note["projected_probes"] = self.probes
        note["features"].append("projected_parent_checks")
        return text, note


def lower(machine_layout):
    allowed(machine_layout)
    return ProjectedRows(machine_layout, True).compile()

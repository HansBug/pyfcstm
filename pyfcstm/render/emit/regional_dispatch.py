"""Dispatch bounded sets of disjoint main modes and statically nested region arrays.

The state of an inactive owner never participates in a join. Only a transition
out of the final unfinished region may need the projected values, and only the
poll callback and the owner's continuation can read them. Expansion follows
one source at a time, independent of the number of state combinations.
"""

from collections import defaultdict

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import render_c_action_body

from .action_fields import FIELD, may_fail
from .bounded import helpers
from .indexed import LITERAL, guard_body, require
from .local_graph import BranchGraph
from .mixed_units import DIRECT, WRAP
from .ordered import SHARED
from .projected_exit import emit_last, incident_conditions, pure_start, scalar_fields
from .transient_gate import gates
from .uniform import MEMBER, REAL, interleave, normal, portable


class ModeGraph(BranchGraph):
    flat_stages = True

    def __init__(self, machine_layout, poll, compact=False):
        self.compact = compact
        self.l, self.poll = machine_layout, poll
        self.out = []
        self.count = self.projection = self.packed = 0
        self.wait = self.fallible = self.needs_view = False
        # Multiple owners use static bounds and never the single-bank step counter.
        self.stages = defaultdict(list)
        self.owners = [s for s in machine_layout.root.substates.values() if s.regions]
        self.indices = {r.path: i for i, r in enumerate(machine_layout.plan.regions)}
        self.sids = {id(t): i for i, (_, _, t) in enumerate(machine_layout.ordered)}
        self.units, self.links, self.paths = {}, {}, {}
        self.max_steps = self.scalar_exits = 0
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

    def continuation(self, owner):
        self.join = bool(owner.transitions_from)
        if not self.join:
            return
        machine_layout = self.l
        routes = []
        for t in owner.transitions_from:
            dest = machine_layout.root.substates[t.to_state]
            routes.append([t] if dest.is_stoppable else [t, dest.transitions_from[0]])
        self.paths[owner.path] = routes
        self.fields = scalar_fields(self, routes)
        args = (
            ", const @M@Vars *values"
            if self.fields is None
            else "".join(", @M@Int " + value for value in self.fields.values())
        )
        self.emit(0, f"static int @P@continuation_{self.oid}(@T@Priv *fcx{args})\n{{")
        self.emit(1, "@M@ *machine = @P@pub(fcx);\n    (void)machine;")
        if self.fields is None:
            self.emit(1, "(void)values;")
        if self.poll:
            for t in reversed(owner.transitions_from):
                if t.event is not None:
                    self.emit(
                        1,
                        "@P@probe_projected(fcx,values,%d);"
                        % machine_layout.plan.event_id(t.event),
                    )
        for j, path in enumerate(routes, 1):
            terms = []
            for t in path:
                if t.event is not None:
                    terms.append(
                        "@P@event_active(fcx,&fcx->ctx,%d)"
                        % machine_layout.plan.event_id(t.event)
                    )
                if t.guard is not None:
                    terms.append(
                        FIELD.sub(
                            lambda m: (
                                "values->" + m[1]
                                if self.fields is None
                                else self.fields[m[1]]
                            ),
                            guard_body(machine_layout, t.guard),
                        )
                    )
            self.emit(
                1,
                "if ("
                + (" && ".join("(" + q + ")" for q in terms) or "1")
                + ") return %d;" % j,
            )
        self.emit(1, "return 0;")
        self.emit(0, "}")

    def branch(self, i, r, s):
        for seq, done in self.rows(r, s):
            self.count += 1
            require(self.count <= 16000, "local branch text")
            if not seq:
                self.emit(
                    2,
                    "if (@P@run_leaf_during(fcx,&fcx->ctx,%d) < 0) return 0;"
                    % self.l.ids[s.path],
                )
                self.emit(2, f"goto finished_{i};")
                continue
            require(len(seq) <= 2 and not (done and len(seq) > 1), "transient length")
            self.emit(
                2,
                "if ("
                + " && ".join("(" + self.predicate(t) + ")" for t in seq)
                + ") {",
            )
            d = 3
            if done:
                self.emit(d, "if (remaining < 0) {")
                self.emit(d + 1, "int j; remaining = 0;")
                self.emit(
                    d + 1,
                    "for (j = first; j < limit; ++j) remaining += fcx->ctx.regions[j].region_mode != @MM@_K_POST_CHILD_EXIT;",
                )
                self.emit(d, "}")
                self.emit(d, "if (remaining == 1) {")
                emit_last(self, d + 1, seq[0])
                self.emit(d, "}")
                self.emit(d, "if (remaining > 1 || handoff) {")
                d += 1
                self.emit(d, "--remaining;")
            for t in seq:
                self.execute(d, i, t)
            if not done:
                self.emit(d, "slot->frames[slot->size-1].mode = @MM@_K_ACTIVE;")
            self.emit(d, f"goto finished_{i};")
            while d > 2:
                d -= 1
                self.emit(d, "}")
        self.emit(2, "return -1;")
        return 5

    def units_for(self, owner):
        parts = []
        for r in owner.regions.values():
            i = self.indices[r.path]
            mark = len(self.out)
            if i in self.links:
                t = r.init_transitions[0]
                self.emit(1, f"slot = &fcx->ctx.regions[{i}];")
                self.emit(1, "if (slot->region_mode != @MM@_K_POST_CHILD_EXIT) {")
                self.emit(2, "if (!slot->size) {")
                self.execute(3, i, t)
                self.emit(2, "}")
                self.emit(2, "slot->frames[0].mode = @MM@_K_ACTIVE;")
                self.emit(2, "slot->frames[0].plain_before_pending = 0;")
                self.emit(1, self.units_for(self.links[i]))
                self.emit(1, "}")
                text = "\n".join(self.out[mark:])
            else:
                self.emit_unit(i, r)
                text = normal(self.l, i, "\n".join(self.out[mark:]))
                require(text is not None, "inner declaration")
                text = "    do {\n" + text + "\n    } while (0);"
            del self.out[mark:]
            parts.append(text)
        if len(parts) >= 3 and owner is self.owner:
            packed = portable(parts, self.l, 0)
            if not packed:
                groups = [
                    (
                        j,
                        part,
                        part,
                        LITERAL.sub(
                            "@NUM@", MEMBER.sub("@FIELD@", REAL.sub("@REAL@", part))
                        ),
                    )
                    for j, part in enumerate(parts)
                ]
                packed = interleave(groups, self.l)
            if packed:
                self.packed += len(parts)
                return packed
        return "\n".join(parts)

    def emit_owner(self, owner):
        self.owner = owner
        self.oid = self.l.ids[owner.path]
        self.continuation(owner)
        self.emit(0, f"static int @P@advance_owner_{self.oid}(@T@Priv *fcx)\n{{")
        self.emit(1, "@M@ *machine = @P@pub(fcx);")
        self.emit(1, "@T@RegionStack *slot;")
        if self.join:
            indices = [self.indices[r.path] for r in owner.regions.values()]
            require(
                indices == list(range(indices[0], indices[-1] + 1)),
                "non-contiguous branch set",
            )
            self.emit(1, "int remaining = -1, handoff = 0;")
            self.emit(1, f"const int first = {indices[0]}, limit = {indices[-1] + 1};")
        self.emit(1, "(void)machine;")
        self.emit(1, "fcx->ctx.main.frames[1].mode = @MM@_K_ACTIVE;")
        self.emit(1, "fcx->ctx.main.frames[1].plain_before_pending = 0;")
        self.emit(0, self.units_for(owner))
        if self.join:
            self.emit(1, "if (!remaining) {")
            self.emit(2, "fcx->ctx.main.frames[1].mode = @MM@_K_POST_CHILD_EXIT;")
            self.emit(2, "switch (handoff) {")
            for j, path in enumerate(self.paths[owner.path], 1):
                self.emit(2, f"case {j}:")
                for t in path:
                    self.execute(3, -1, t)
                self.emit(3, "break;")
            self.emit(2, "default: return 0;")
            self.emit(2, "}")
            self.emit(2, "fcx->ctx.main.frames[1].mode = @MM@_K_ACTIVE;")
            self.emit(1, "}")
        self.emit(1, "return @P@flush_after(fcx,&fcx->ctx,-1) == 0;")
        self.emit(0, "}")

    def compile(self):
        machine_layout = self.l
        for owner in self.owners:
            self.emit_owner(owner)
        self.emit(
            0,
            """static int @P@advance_local(@T@Priv *fcx)
{
    @M@ *machine = @P@pub(fcx);
    (void)machine;
    fcx->ctx.before_done[0] = 0;
    switch (fcx->ctx.main.frames[fcx->ctx.main.size-1].state) {""",
        )
        for s in [machine_layout.root, *machine_layout.root.substates.values()]:
            sid = machine_layout.ids[s.path]
            self.emit(1, f"case {sid}:")
            if s.regions:
                self.emit(2, f"return @P@advance_owner_{sid}(fcx);")
                continue
            first = s is machine_layout.root
            paths = [[t] for t in (s.init_transitions if first else s.transitions_from)]
            if s.is_stoppable:
                paths.append([])
            for seq in paths:
                if not seq:
                    self.emit(
                        2, f"return @P@run_leaf_during(fcx,&fcx->ctx,{sid}) == 0;"
                    )
                    continue
                t = seq[0]
                self.emit(2, "if (" + self.predicate(t) + ") {")
                self.execute(3, -1, t)
                dest = machine_layout.root.substates[t.to_state]
                if dest.regions:
                    self.emit(
                        3,
                        "return @P@advance_owner_%d(fcx);"
                        % machine_layout.ids[dest.path],
                    )
                else:
                    require(dest.is_stoppable, "transient from main leaf")
                    self.emit(3, "fcx->ctx.main.frames[1].mode = @MM@_K_ACTIVE;")
                    self.emit(3, "return 1;")
                self.emit(2, "}")
            if not s.is_stoppable:
                self.emit(2, "return -1;")
        self.emit(1, "default: return 0;")
        self.emit(1, "}")
        self.emit(0, "}")
        body = "\n".join(self.out)
        require(len(body) < 750000, "packed text")
        base = helpers(machine_layout, True, False)
        if machine_layout.aspects:
            begin = base.index("/* ---- aspects")
            end = base.index("/* ---- structural steps")
            stage = SHARED.replace("@OWNER@", "c->main.frames[1].state")
            stage = stage.replace(
                "    if (!c->before_done[0]) {",
                """    if (@P@is_pseudo[state]) return 0;
    if (@P@scope_parent[state] == @ROOT_ID@) return @P@run_action(m,c,@P@states[state].during);
    if (!c->before_done[0]) {""",
            )
            base = base[:begin] + stage + "\n" + base[end:]
        safe = self.wait or self.replay or self.fallible
        plan = incident_conditions(self)
        if self.replay:
            plan = "fcx->hooks != NULL || (" + plan + ")"
        check = "    plan = plan || fcx->ctx.after_pending[0];" if self.wait else ""
        wrapper = (
            WRAP.replace("@PREP@", plan)
            .replace("@CHECK@", check)
            .replace("@HOOKS@", str(int(bool(machine_layout.plan.hooks))))
            if safe
            else DIRECT
        )
        if self.wait:
            wrapper = wrapper.replace(
                "fcx->started = 1;", "fcx->ctx.after_pending[0] = 0; fcx->started = 1;"
            )
        start_test = pure_start(self)
        if start_test:
            safe = False
            body += "\n" + start_test
            wrapper = DIRECT.replace(
                "    fcx->hooks_live = 1;",
                """    if (fcx->ctx.after_pending[0] && !@P@resume_allowed(fcx)) { fcx->delta = 1; return 1; }
    fcx->hooks_live = 1;""",
            ).replace(
                "    if (result == 1) fcx->started = 1;",
                """    if (result == 1) { fcx->ctx.after_pending[0] = 0; fcx->started = 1; }
    if (result < 0) { fcx->delta = 1; return 1; }""",
            )
        note = dict(
            single_scope=True,
            slots=int(self.needs_view),
            snapshot=safe,
            features=["regional_row_dispatch"],
            owner_count=len(self.owners),
            nested_count=len(self.links),
            direct_chars=len(body),
            guard_restart=self.wait,
            steps_bound=self.max_steps,
            paths=self.count,
            factored=self.packed,
            poll_barrier=self.replay,
        )
        note.update(
            scalar_exits=self.scalar_exits,
            checked_resume=bool(start_test),
            exit_workspace=self.needs_view,
        )
        if self.fallible:
            note["preflight"] = [plan]
        return machine_layout.fill(base + body + "\n" + wrapper), note


def lower(machine_layout, poll, compact):
    return ModeGraph(machine_layout, poll, compact).compile()

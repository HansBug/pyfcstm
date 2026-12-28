"""Order lifecycle actions and publish only committed local updates."""

from collections import defaultdict

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _STAGE_IDS, _resolve, iter_action_items
from pyfcstm.render.c_runtime import render_c_action_body

from .classify import may_fail
from .layout import require
from .local_rows import BranchRows
from .uniform import RegionRows, factor


def extra_scopes(machine_layout, owner):
    if not machine_layout.aspects:
        return False
    shared = [
        (s.path, g)
        for s, g, a in iter_action_items(machine_layout.model)
        if g.startswith("aspect_")
    ]
    return (
        len(machine_layout.root.substates) > 1
        or any(path != owner.path for path, g in shared)
        or sum(group == "aspect_before" for _, group in shared) != 1
        or not any(group == "aspect_after" for _, group in shared)
    )


def leaf_actions(machine_layout, owner):
    # Branch-local after stages flush before the next branch's first guard.
    # There is only one leaf during per region. The root and owner share a
    # first-during flag and are flushed inside-out on completion of the pass.
    return """static int @P@run_leaf_during(@T@Priv *m, @T@Ctx *c, int state)
{
    int scope = @P@scope_parent[state];
    if (scope == @ROOT_ID@) {
        if (@P@run_action(m,c,@P@aspect_before[@ROOT_ID@]) < 0) return -1;
        if (@P@run_action(m,c,@P@states[state].during) < 0) return -1;
        return @P@run_action(m,c,@P@aspect_after[@ROOT_ID@]);
    }
    if (!c->before_done[0]) {
        c->before_done[0] = 1;
        if (@P@run_action(m,c,@P@aspect_before[@ROOT_ID@]) < 0) return -1;
        if (@P@run_action(m,c,@P@aspect_before[@OWNER@]) < 0) return -1;
    }
    if (@P@run_action(m,c,@P@aspect_before[scope]) < 0) return -1;
    if (@P@run_action(m,c,@P@states[state].during) < 0) return -1;
    return @P@run_action(m,c,@P@aspect_after[scope]);
}

static int @P@flush_after(@T@Priv *m, @T@Ctx *c, int prefix_scope)
{
    (void)prefix_scope;
    if (!c->before_done[0]) return 0;
    if (@P@run_action(m,c,@P@aspect_after[@OWNER@]) < 0) return -1;
    return @P@run_action(m,c,@P@aspect_after[@ROOT_ID@]);
}""".replace("@OWNER@", str(machine_layout.ids[owner.path]))


def eligible(machine_layout, owner, done):
    return (
        machine_layout.plan.hooks
        and not done
        and not extra_scopes(machine_layout, owner)
        and len(machine_layout.root.substates) == 1
        and 4 <= len(machine_layout.plan.regions) <= 192
        and max(len(s.transitions_from) for s in machine_layout.states) <= 12
    )


class Stages(BranchRows):
    def __init__(self, machine_layout, owner, emit=None):
        self.l = machine_layout
        self.owner = owner
        self.output = []
        self.gates = {}
        self.groups = defaultdict(list)
        for s, g, item in iter_action_items(machine_layout.model):
            self.groups[s.path, g].append(item)
        if emit is not None:
            self.put = emit

    def stage(self, d, s, kind):
        plan = self.l.plan
        for item in self.groups[s.path, kind]:
            val = _resolve(item)
            if val.is_abstract:
                ref = (
                    plan.action_id(item.func_name)
                    if item.name is not None and item.ref is not None
                    else -1
                )
                action = plan.action_id(val.func_name)
                args = (
                    plan.hook_id(val.func_name),
                    action,
                    _STAGE_IDS[item.stage],
                    action,
                    ref,
                    self.l.ids[s.path],
                    -1,
                )
                self.put(
                    d,
                    "if (@P@hook(fcx, "
                    + ", ".join(map(str, args))
                    + ") != @MM@_SUCCESS) return 0;",
                )
            else:
                self.block(d, val.operations)

    def commit(self, d, i, old, edge):
        if edge is not None:
            if old is not None:
                self.stage(d, old, "exit")
            self.block(d, edge.effects)
            dest = self.l.plan.regions[i].substates[edge.to_state]
            if old is None:
                self.put(d, "slot->size = 1;")
            if old is not dest:
                self.put(d, f"slot->frames[0].state = {self.l.ids[dest.path]};")
            self.put(d, "slot->frames[0].mode = @MM@_K_ACTIVE;")
            self.put(d, "slot->frames[0].plain_before_pending = 0;")
            self.stage(d, dest, "enter")
        else:
            dest = old
        if self.l.aspects:
            self.put(d, "if (!fcx->ctx.before_done[0]) {")
            self.put(d + 1, "fcx->ctx.before_done[0] = 1;")
            self.put(
                d + 1,
                "if (@P@run_action(fcx,&fcx->ctx,@P@aspect_before[%d]) < 0) return 0;"
                % self.l.ids[self.owner.path],
            )
            self.put(d, "}")
        self.stage(d, dest, "during")
        if old is None:
            self.put(d, "slot->region_mode = @MM@_K_ACTIVE;")

    def compile_rows(self):
        from .ordered import common

        machine_layout = self.l
        self.put(
            0,
            """static int @P@advance_group(@T@Priv *fcx)
{
    @M@ *machine = @P@pub(fcx);
    @T@RegionStack *slot;
    int state = fcx->ctx.main.frames[fcx->ctx.main.size-1].state;
    (void)machine;
    if (state == @ROOT_ID@) {
        if (@P@execute_initial(fcx, &fcx->ctx, -1, @P@states[@ROOT_ID@].initial[0]) < 0) return 0;
    }
    fcx->ctx.main.frames[1].mode = @MM@_K_ACTIVE;
    fcx->ctx.main.frames[1].plain_before_pending = 0;
    fcx->ctx.before_done[0] = 0;""",
        )
        regions = RegionRows(self.output)
        for i, r in enumerate(machine_layout.plan.regions):
            self.put(1, f"slot = &fcx->ctx.regions[{i}];")
            self.put(
                1,
                f"if (slot->region_mode == @MM@_K_POST_CHILD_EXIT) goto finished_{i};",
            )
            self.put(1, "switch (!slot->size ? -1 : slot->frames[0].state) {")
            self.put(1, "case -1:")
            self.commit(2, i, None, r.init_transitions[0])
            self.put(2, f"goto finished_{i};")
            for s in r.substates.values():
                self.put(1, f"case {machine_layout.ids[s.path]}:")
                for t in s.transitions_from:
                    self.put(2, "if (" + self.test(t) + ") {")
                    self.commit(3, i, s, t)
                    self.put(3, f"goto finished_{i};")
                    self.put(2, "}")
                self.commit(2, i, s, None)
                self.put(2, f"goto finished_{i};")
            self.put(1, "default: return 0;")
            self.put(1, "}")
            self.put(0, f"finished_{i}:;")
            regions.finish()
        if machine_layout.aspects:
            self.put(1, "if (@P@flush_after(fcx,&fcx->ctx,-1) < 0) return 0;")
        self.put(
            0,
            """    fcx->started = 1;
    return 1;
}
static int @P@run_cycle(@T@Priv *m)
{
    int result;
    m->hooks_live = 1;
    result = @P@advance_group(m);
    m->hooks_live = 0;
    return result;
}""",
        )
        compiled, count = factor(
            regions,
            machine_layout,
            share=len(machine_layout.plan.regions) > 32,
        )
        require(len(compiled) < 900000, "large live row body")
        return machine_layout.fill(
            common(machine_layout, self.owner, False) + compiled
        ), dict(
            factored=count,
            slots=0,
            snapshot=False,
            features=["live_transition_rows"],
            single_scope=True,
        )


class Commit(Stages):
    def __init__(self, compiler):
        super().__init__(compiler.l, compiler.owner, compiler.emit)
        self.faults = set()
        for (path, stage), actions in self.groups.items():
            if stage != "during":
                continue
            for item in actions:
                action = _resolve(item)
                if (
                    not action.is_abstract
                    and action.operations
                    and may_fail(
                        render_c_action_body(
                            action.operations,
                            self.l.model.defines,
                            self.l.cls,
                            self.l.macro,
                        )
                    )
                ):
                    self.faults.add(path)

    def during(self, d, s):
        if self.l.aspects and not s.is_pseudo:
            self.put(d, "if (!fcx->ctx.before_done[0]) {")
            self.put(d + 1, "fcx->ctx.before_done[0] = 1;")
            self.put(
                d + 1,
                "if (@P@run_action(fcx,&fcx->ctx,@P@aspect_before[%d]) < 0) return 0;"
                % self.l.ids[self.owner.path],
            )
            self.put(d, "}")
        if s.path in self.faults:
            self.put(
                d,
                "if (@P@run_action(fcx,&fcx->ctx,@P@states[%d].during) < 0) return 0;"
                % self.l.ids[s.path],
            )
        else:
            self.stage(d, s, "during")

    def apply(self, c, r, s, d, seq):
        current = s
        if not seq:
            self.during(d, s)
        for t in seq:
            src, initial, _ = self.l.ordered[c.sids[id(t)]]
            require(src is current, "unexpected source order")
            if not initial:
                self.stage(d, src, "exit")
            self.block(d, t.effects)
            dest = c.target(src, initial, t)
            if t.to_state is EXIT_STATE:
                self.put(d, "slot->size = 1;")
                self.put(d, "slot->frames[0].mode = @MM@_K_POST_CHILD_EXIT;")
            else:
                depth = len(dest.path) - len(r.path)
                require(
                    1 <= depth <= 2 and dest.path[: len(r.path)] == r.path,
                    "invalid local target",
                )
                j = depth - 1
                if initial:
                    self.put(d, f"slot->size = {depth};")
                if src is not dest:
                    self.put(d, f"slot->frames[{j}].state = {self.l.ids[dest.path]};")
                self.put(d, f"slot->frames[{j}].mode = @MM@_K_ACTIVE;")
                self.put(d, f"slot->frames[{j}].plain_before_pending = 0;")
                self.stage(d, dest, "enter")
                if dest.is_stoppable or dest.is_pseudo:
                    self.during(d, dest)
                if initial and src is r:
                    self.put(d, "slot->region_mode = @MM@_K_ACTIVE;")
                if initial and depth == 2:
                    self.put(d, "slot->frames[0].mode = @MM@_K_ACTIVE;")
            current = dest
        require(current.is_stoppable, "path must reach a leaf")

"""Commit a proven local path, making every visible intermediate stage explicit."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _resolve
from pyfcstm.render.c_runtime import render_c_action_body

from .action_fields import may_fail
from .indexed import require
from .live_stages import Stages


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

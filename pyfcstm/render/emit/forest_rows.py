"""Run a transactional branch row in each ordered local stack."""

from collections import defaultdict

from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.utils import to_c_identifier

from .bounded import helpers
from .forest import RegionTraversal
from .indexed import LITERAL, require
from .sequential_rows import Rows
from .uniform import MEMBER, normal


class Local(Rows):
    visit = RegionTraversal.visit
    flush = RegionTraversal.flush

    def __init__(self, f):
        # Forest has already certified local exit/entry shape and error freedom.
        self.f = f
        self.l = machine_layout = f.l
        self.out = []
        self.chunks = []
        self.folded = 0
        self.arms = 0
        self.index = None
        self.live = 0
        self.undo_max = 0
        self.undo_count = 0
        self.attempts = 0
        self.cache = {}
        self.ops = defaultdict(list)
        self.types = {
            to_c_identifier(n): ("@M@Int" if t.type == "int" else "double")
            for n, t in machine_layout.model.persistent_variables.items()
        }
        for s, stage, fn in iter_action_items(machine_layout.model):
            self.ops[s.path, stage].append(self.action(_resolve(fn).operations))

    def commit(self, d, target):
        require(target is not None, "non-local exit")
        self.run(d, self.ops[target.path, "during"])
        prefix = self.l.plan.regions[self.unit].path
        old = self.current.path if self.current is not None else ()
        path = target.path
        require(path[: len(prefix)] == prefix, "branch mismatch")
        if not old:
            self.emit(d, "slot->region_mode = @MM@_K_ACTIVE;")
        if len(path) != len(old):
            self.emit(d, "slot->size = %d;" % (len(path) - len(prefix)))
        for j in range(len(prefix), len(path)):
            key = path[: j + 1]
            if key == old[: j + 1] and (old != key or self.current.is_stoppable):
                continue
            frame = "slot->frames[%d]" % (j - len(prefix))
            self.emit(d, f"{frame}.state = {self.l.ids[key]};")
            self.emit(d, f"{frame}.mode = @MM@_K_ACTIVE;")
            self.emit(d, f"{frame}.plain_before_pending = 0;")
        self.emit(d, f"goto finished_{self.unit};")

    def leaf_group(self, i):
        self.unit = i
        start = len(self.out)
        r = self.l.plan.regions[i]
        self.emit(1, f"slot = &fcx->ctx.regions[{i}];")
        self.emit(
            1, f"if (slot->region_mode == @MM@_K_POST_CHILD_EXIT) goto finished_{i};"
        )
        self.emit(1, "switch (!slot->size ? -1 : slot->frames[slot->size-1].state) {")
        for s in [None] + self.f.local[i]:
            self.current = s
            self.emit(1, "case %d:" % (-1 if s is None else self.l.ids[s.path]))
            self.group(2, s if s else r, not s or not s.is_stoppable, False)
            if s and s.is_stoppable:
                self.run(2, self.ops[s.path, "during"])
                self.emit(2, f"goto finished_{i};")
            else:
                self.emit(2, "return 0;")
        self.emit(1, "default: return 0;")
        self.emit(1, "}")
        self.emit(0, f"finished_{i}:;")
        raw = "\n".join(self.out[start:])
        del self.out[start:]
        text = normal(self.l, i, raw)
        if text:
            first = min(self.l.ids[s.path] for s in r.substates.values())
            text = text.replace(
                "slot->frames[slot->size-1].state) {",
                f"(slot->frames[slot->size-1].state - {first})) {{",
            )
        shape = LITERAL.sub("@NUM@", MEMBER.sub("@FIELD@", text)) if text else None
        self.chunks.append((i, raw, text, shape))

    def compile(self):
        self.emit(
            0,
            """static int @P@run_cycle(@T@Priv *fcx)
{
    @M@ *machine = @P@pub(fcx);
    @T@RegionStack *slot;
    (void)machine;
    fcx->ctx.main.frames[0].mode = @MM@_K_ACTIVE;""",
        )
        from .forest import enter_group

        enter_group(self)
        self.emit(1, "fcx->started = 1; return 1;")
        self.emit(0, "}")
        body = "\n".join(self.out)
        require(len(body) < 360000, "forest row size")
        features = ["ordered_forest", "specialized_transition_rows"]
        if self.undo_count:
            features.append("local_undo")
        return self.l.fill(helpers(self.l, False, False) + body), dict(
            slots=0,
            snapshot=False,
            features=features,
            factored=self.folded,
            direct_chars=len(body),
            shared_work=self.f.work,
            undo_fields=self.undo_max,
        )

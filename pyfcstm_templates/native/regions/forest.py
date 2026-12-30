"""Traverse a fixed set of parallel owners with bounded local branch rows."""

from collections import defaultdict
from itertools import groupby

from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.utils import to_c_identifier

from ...analysis.layout import Unsupported, require
from ...analysis.parallel import Forest
from ..columns.arrays import LITERAL
from ..columns.uniform import MEMBER, normal, portable
from ..requirements import RegionWalk, Requirements
from ..search.bounded import helpers
from ..sequential.sequential_rows import Rows


# Each live branch runs to the first stable position. A blocked exit must not
# commit even its source exit or its transition action. Only those two actions
# can affect the parent predicate under the accepted topology.
def dynamic(f):
    order = tuple(f.order) if f.nested else ()
    group = RegionWalk.of(
        f.l,
        tree=True,
        order=order,
        last=tuple(f.skip[i] - 1 for i in order),
        composite=f.nonflat,
        trial=f.trial,
    )
    return f.l.fill(helpers(f.l, True, True)), Requirements(
        slots=int(f.trial), transition_rows=True, group=group
    )


class RegionTraversal:
    """Walk nested owners in declaration order, packing consecutive compatible rows."""

    def flush(self):
        for pattern, group in groupby(self.chunks, key=lambda x: x[3]):
            rows = list(group)
            folded = (
                portable([x[2] for x in rows], self.l)
                if pattern and len(rows) >= 4
                else None
            )
            if not folded:
                self.emit(0, "\n".join(x[1] for x in rows))
            else:
                self.emit(0, folded)
        self.chunks = []

    def visit(self, owner):
        for reg in owner.regions.values():
            i = self.f.indices[reg.path]
            if i in self.f.nested:
                self.flush()
                state = self.f.nested[i]
                self.emit(1, f"slot = &fcx->ctx.regions[{i}];")
                self.emit(
                    1,
                    f"if (slot->region_mode == @MM@_K_POST_CHILD_EXIT) goto finished_{i};",
                )
                self.emit(1, "if (!slot->size) {")
                self.emit(2, "slot->size = 1; slot->region_mode = @MM@_K_ACTIVE;")
                self.emit(2, f"slot->frames[0].state = {state};")
                self.emit(1, "}")
                self.emit(1, "slot->frames[0].mode = @MM@_K_ACTIVE;")
                self.visit(self.l.states[state])
                self.flush()
                self.emit(0, f"finished_{i}:;")
            else:
                self.leaf_group(i)


def enter_group(compiler):
    owner = compiler.f.head
    if owner is not compiler.l.root:
        compiler.emit(1, "fcx->ctx.main.size=2;")
        compiler.emit(1, "fcx->ctx.main.frames[0].plain_before_pending=0;")
        compiler.emit(
            1, "fcx->ctx.main.frames[1].state=%d;" % compiler.l.ids[owner.path]
        )
        compiler.emit(1, "fcx->ctx.main.frames[1].mode=@MM@_K_ACTIVE;")
        compiler.emit(1, "fcx->ctx.main.frames[1].plain_before_pending=0;")
    compiler.visit(owner)
    compiler.flush()


def lower_forest(machine_layout, poll):
    structure = Forest(machine_layout, poll)

    try:
        return Local(structure).compile()
    except Unsupported:
        # The sequential compiler enforces its own undo and size constraints.
        if structure.head is not machine_layout.root:
            raise
        return dynamic(structure)


class Local(Rows):
    visit = RegionTraversal.visit
    flush = RegionTraversal.flush

    def __init__(self, f):
        # Forest has already certified local exit/entry shape and error freedom.
        self.f = f
        self.l = machine_layout = f.l
        self.out = []
        self.chunks = []
        self.arms = 0
        self.index = None
        self.live = 0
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

        enter_group(self)
        self.emit(1, "fcx->started = 1; return 1;")
        self.emit(0, "}")
        body = "\n".join(self.out)
        require(len(body) < 360000, "forest row size")
        return self.l.fill(helpers(self.l, False, False) + body), Requirements()

"""Traverse a fixed set of parallel owners with bounded local branch rows."""

from collections import defaultdict
from itertools import groupby

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Boolean
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.utils import to_c_identifier

from .bounded import helpers
from .classify import can_raise
from .indexed import LITERAL
from .layout import Unsupported, require
from .ordered import CANDIDATES
from .sequential_rows import Rows
from .uniform import MEMBER, normal, portable


def unconditional(scope):
    items = scope.init_transitions
    require(
        len(items) == 1
        and items[0].event is None
        and items[0].guard is None
        and items[0].to_state is not EXIT_STATE,
        "conditional region entry",
    )
    return scope.substates[items[0].to_state]


class Forest:
    def __init__(self, machine_layout, poll):
        self.l = machine_layout
        self.head = machine_layout.root
        if not self.head.regions:
            require(
                len(machine_layout.root.substates) == 1
                and len(machine_layout.root.init_transitions) == 1
                and not machine_layout.root.init_transitions[0].effects,
                "indirect owner mode",
            )
            self.head = unconditional(machine_layout.root)
            require(
                self.head.regions and not self.head.transitions_from,
                "external group transition",
            )
            require(
                not any(
                    s is machine_layout.root
                    for s, _, _ in iter_action_items(machine_layout.model)
                ),
                "root lifecycle",
            )
        require(
            self.head.regions
            and not machine_layout.aspects
            and not machine_layout.plan.hooks
            and not can_raise(machine_layout),
            "root action, aspect, or fallible operator",
        )
        require(
            0 < len(machine_layout.plan.regions) <= 280
            and len(machine_layout.states) <= 4096
            and len(machine_layout.ordered) <= 4096,
            "unit expansion bound",
        )
        self.actions = set()
        for s, group, action in iter_action_items(machine_layout.model):
            require(
                s.path in machine_layout.ids
                and not s.regions
                and group in ("enter", "exit", "during"),
                "nonlocal lifecycle",
            )
            self.actions.add((s.path, group))
        self.indices = {r.path: i for i, r in enumerate(machine_layout.plan.regions)}
        self.order = []
        self.local = {}
        self.nested = {}
        self.skip = {}
        self.trial = False
        self.nonflat = False
        self.work = 1
        self.visit(self.head)
        require(len(self.order) == len(machine_layout.plan.regions), "unvisited region")
        require(
            self.work + 6 < min(1000, machine_layout.plan.arena_capacity)
            and max(len(s.path) for s in machine_layout.states) < 64,
            "shared run budget",
        )
        require(
            all(len(s.transitions_from) < 96 for s in machine_layout.states),
            "branch budget",
        )
        if poll and machine_layout.plan.events:
            require(
                not (self.nonflat or self.nested),
                "observable speculative region events",
            )
            for s, initial, t in machine_layout.ordered:
                if t.event is not None:
                    require(
                        s.is_stoppable
                        and not initial
                        and not isinstance(t.guard, Boolean),
                        "event after commit",
                    )

    def visit(self, owner):
        for r in owner.regions.values():
            i = self.indices[r.path]
            self.order.append(i)
            target = unconditional(r)
            if target.regions:
                require(
                    len(r.substates) == 1 and not r.init_transitions[0].effects,
                    "dynamic owner",
                )
                self.nested[i] = self.l.ids[target.path]
                self.work += 3
                self.visit(target)
            else:
                children = []

                def sequence(s):
                    children.append(s)
                    require(
                        not s.regions and not s.is_pseudo, "dynamic owner or pseudo"
                    )
                    if not s.is_stoppable:
                        self.nonflat = True
                        unconditional(s)
                        for child in s.substates.values():
                            sequence(child)
                    for t in s.transitions_from:
                        if t.to_state is EXIT_STATE:
                            require(
                                s.is_stoppable and s.parent is not r,
                                "exit leaves branch",
                            )
                            if t.effects or (s.path, "exit") in self.actions:
                                self.trial = True

                for s in r.substates.values():
                    sequence(s)
                self.local[i] = children
                self.work += 2 + max(len(s.path) - len(r.path) for s in children)
            self.skip[i] = len(self.order)


# Each live branch runs to the first stable position. A blocked exit must not
# commit even its source exit or its transition action. Only those two actions
# can affect the parent predicate under the accepted topology.
DYNAMIC = """static int @P@run_cycle(@T@Priv *m)
{
    @T@Ctx *c = &m->ctx;
    int index;
    @ORDER@
    c->main.frames[0].mode = @MM@_K_ACTIVE;
    for (index=0; index<@NR@; ++index) {
        int r = @INDEX@;
        @T@RegionStack *slot = &c->regions[r];
        if (slot->region_mode == @MM@_K_POST_CHILD_EXIT) { @SKIP@ continue; }
        if (!slot->size) {
            if (@P@execute_initial(m,c,r,@P@regions_info[r].initial[0]) < 0) return 0;
        } else {
            int s = slot->frames[slot->size-1].state;
            if (@P@is_stoppable(s)) {
                @SELECT@
            }
        }
        @WAIT@
        slot->frames[slot->size-1].mode = @MM@_K_ACTIVE;
    }
    m->started = 1;
    return 1;
}"""

STABLE = """int tid = @P@choose_candidate(m,c,s);
                if (tid == -2) return 0;
                if (tid < 0) {
                    if (@P@run_leaf_during(m,c,s) < 0) return 0;
                } else if (@P@execute_transition(m,c,r,tid) < 0) return 0;"""

LOCAL = """const @T@StateInfo *row = &@P@states[s];
                int i;
                for (i=0; i<row->outgoing_count; ++i) {
                    int tid = row->outgoing[i];
                    int result = @P@check_candidate(m,c,r,tid,@MM@_K_V_NONE);
                    if (result == @MM@_K_B_FALSE) continue;
                    if (result != @MM@_K_B_TRUE) return 0;
                    if (@P@transitions[tid].to == -2) {
                        int parent = slot->frames[slot->size-2].state, next;
                        @PROBE@
                        if (next == -2) return 0;
                        if (next == -1) continue;
                        if (@P@execute_transition(m,c,r,tid) < 0) return 0;
                        tid = next;
                    }
                    if (@P@execute_transition(m,c,r,tid) < 0) return 0;
                    break;
                }
                if (i==row->outgoing_count && @P@run_leaf_during(m,c,s) < 0) return 0;"""

PROBE = """@T@Ctx *probe = &m->arena[0].ctx;
                        probe->vars = c->vars;
                        if (@P@run_action(m,probe,row->exit) < 0 ||
                            @P@run_action(m,probe,@P@transitions[tid].effect) < 0) return 0;
                        next = @P@choose_candidate(m,probe,parent);"""

WAIT = """while (@P@states[slot->frames[slot->size-1].state].kind == 1) {
            int s = slot->frames[slot->size-1].state;
            if (@P@execute_initial(m,c,r,@P@states[s].initial[0]) < 0) return 0;
        }"""


def dynamic(f):
    declarations = ""
    skip = ""
    index = "index"
    if f.nested:
        declarations = (
            "static const unsigned short order[] = {"
            + ", ".join(map(str, f.order))
            + "};\n    static const unsigned short last[] = {"
            + ", ".join(str(f.skip[i] - 1) for i in f.order)
            + "};"
        )
        index = "order[index]"
        skip = "index = last[index];"
    probe = PROBE if f.trial else "next = @P@choose_candidate(m,c,parent);"
    select = LOCAL.replace("@PROBE@", probe) if f.nonflat else STABLE
    code = (
        helpers(f.l, True, True)
        + CANDIDATES
        + DYNAMIC.replace("@ORDER@", declarations)
        .replace("@INDEX@", index)
        .replace("@SKIP@", skip)
        .replace("@SELECT@", select)
        .replace("@WAIT@", WAIT if f.nonflat else "")
    )
    return f.l.fill(code), dict(
        slots=int(f.trial),
        snapshot=False,
        transition_rows=True,
        features=[
            "ordered_forest",
            "local_exit_probe" if f.trial else "immediate_commit",
        ],
        shared_work=f.work,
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
                self.folded += len(rows)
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

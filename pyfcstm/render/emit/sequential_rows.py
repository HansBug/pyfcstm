"""Specialize ordered transition loops, retaining destructive actions and local undo.

This emitter does not consume macro-step cases. It follows the same entry and
parent continuations as the worklist. Keep changed fields in a bounded undo
record until a stable state is reached. No callbacks can read intermediate
stores. A poll on the original leaf is evaluated before its edge is attempted.
"""

from collections import defaultdict

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import render_c_action_body
from pyfcstm.utils import to_c_identifier

from .action_fields import ASSIGN, FIELD
from .bounded import helpers
from .classify import can_raise
from .columns import column
from .dense import table_integer
from .entry_intervals import Partition, iterator
from .entry_key import Index, find
from .indexed import guard_body, require
from .row_pack import normalize, packed_body, partition
from .uniform import VALID


class Rows:
    def __init__(self, machine_layout, poll):
        require(
            machine_layout.within_limits
            and (not machine_layout.plan.hooks or getattr(self, "nested_checks", False))
            and not machine_layout.aspects
            and not machine_layout.plan.regions,
            "transaction tree not bounded or observable",
        )
        require(not machine_layout.root.is_leaf_state, "no root entry")
        from .shared_entry import identify as grouped_event

        shared = grouped_event(machine_layout)
        pseudo = {s.path for s in machine_layout.states if s.is_pseudo}
        if pseudo:
            require(
                (
                    not any(
                        s.path in pseudo
                        for s, _, _ in iter_action_items(machine_layout.model)
                    )
                ),
                "visible pseudo action",
            )
            require(
                all(
                    (shared and shared.source == machine_layout.ids[s.path])
                    or (
                        len(s.transitions_from) == 1
                        and s.transitions_from[0].to_state is not EXIT_STATE
                    )
                    for s in machine_layout.states
                    if s.is_pseudo
                ),
                "pseudo fanout",
            )
        from .expansion_bounds import sequential

        self.large = len(machine_layout.ordered) > 6200 and sequential(machine_layout)
        require(
            1 <= len(machine_layout.ordered) <= (12288 if self.large else 6200)
            and machine_layout.plan.main_depth <= 17,
            "row budget",
        )
        require(not can_raise(machine_layout), "operation requires eager error order")
        require(
            len(machine_layout.states) >= 3
            and len(machine_layout.plan.var_names) < 6000,
            "small model or unbounded storage",
        )
        from .event_entry import identify

        self.l = machine_layout
        self.index = shared or find(machine_layout) or identify(machine_layout)
        self.poll = poll
        self.types = {
            to_c_identifier(n): ("@M@Int" if t.type == "int" else "double")
            for n, t in machine_layout.model.persistent_variables.items()
        }
        self.ops = defaultdict(list)
        self.cache = {}
        self.out = []
        self.probes = 0
        self.replay = False
        self.width = 0
        self.live = 0
        self.arms = 0
        self.batches = {}
        self.deferred = 0
        self.attempts = 0
        self.folded = 0
        self.current = None
        self.undo_max = 0
        self.undo_count = 0
        for s, stage, fn in iter_action_items(machine_layout.model):
            require(
                stage in ("enter", "exit", "during")
                and (stage != "during" or s.is_stoppable),
                "nonlocal stage",
            )
            require(
                s is not machine_layout.root or stage != "enter",
                "cold entry changes original values",
            )
            self.ops[s.path, stage].append(self.action(_resolve(fn).operations))
        for s, initial, t in machine_layout.ordered:
            require(not initial or t.to_state is not EXIT_STATE, "empty initial")
            require(
                getattr(self, "nested_checks", False)
                or not (
                    poll and t.event is not None and (not s.is_stoppable or initial)
                ),
                "poll inside trial",
            )

    @staticmethod
    def actual(text):
        return FIELD.sub(lambda m: "fcx->ctx.vars." + m[1], text)

    def emit(self, d, line):
        self.out.append("    " * d + line)

    def action(self, ops):
        if not ops:
            return ""
        key = tuple(map(id, ops))
        if key not in self.cache:
            src = render_c_action_body(
                ops, self.l.model.defines, self.l.cls, self.l.macro
            )
            self.cache[key] = VALID.sub(
                "", "\n".join(src.splitlines()[2:-1]) + "\n"
            ).rstrip()
        return self.cache[key]

    def run(self, d, blocks):
        for text in blocks:
            if not text:
                continue
            if len(text) > 780 and hasattr(self, "batches"):
                from .deferred_rows import apply

                apply(self, d, text)
                continue
            self.emit(d, "{")
            for line in self.actual(text).splitlines():
                self.emit(d, line)
            self.emit(d, "}")

    def test(self, t):
        parts = []
        if t.event is not None:
            parts.append(
                "@P@event_active(fcx, &fcx->ctx, %d)" % self.l.plan.event_id(t.event)
            )
        if t.guard is not None:
            parts.append(self.actual(guard_body(self.l, t.guard)))
        return " && ".join("(" + p + ")" for p in parts) or "1"

    def set_position(self, target, source, depth):
        # Prefixes shared by source and destination are already active.
        if source is None or len(source.path) != len(target.path):
            self.emit(depth, f"fcx->ctx.main.size = {len(target.path)};")
        for i in range(len(target.path)):
            path = target.path[: i + 1]
            unchanged = source is not None and source.path[: i + 1] == path
            frame = f"fcx->ctx.main.frames[{i}]"
            if not unchanged:
                self.emit(depth, f"{frame}.state = {self.l.ids[path]};")
            if not unchanged or (source and not source.is_stoppable):
                self.emit(depth, f"{frame}.mode = @MM@_K_ACTIVE;")
                self.emit(depth, f"{frame}.plain_before_pending = 0;")

    def commit(self, d, target):
        if target is None:
            self.emit(d, "fcx->ctx.ended = 1; fcx->ctx.main.size = 0;")
        else:
            self.run(d, self.ops[target.path, "during"])
            self.set_position(target, self.current, d)
        if not self.current.is_stoppable:
            self.emit(d, "fcx->started = 1;")
        self.emit(d, "return 1;")

    def edge(self, d, s, initial, t):
        self.attempts += 1
        require(
            d < 38
            and self.attempts <= (16384 if getattr(self, "large", False) else 10000),
            "trial emission bound",
        )
        self.emit(d, "if (" + self.test(t) + ") {")
        blocks = [] if initial else list(self.ops[s.path, "exit"])
        blocks.append(self.action(t.effects))
        entering = t.to_state is not EXIT_STATE
        if entering:
            target = (s if initial else s.parent).substates[t.to_state]
            blocks.extend(self.ops[target.path, "enter"])
        elif s.parent is None or s.parent is self.l.root:
            if s is not self.l.root:
                blocks.extend(self.ops[self.l.root.path, "exit"])
            target = None
        else:
            target = s.parent
        if target is None or target.is_stoppable:
            if not getattr(self, "replay", False):
                self.run(d + 1, blocks)
            self.commit(d + 1, target)
        else:
            # One undo value per overwritten field at this choice point. Restore
            # after the child returns without reaching a stable configuration.
            fields = list(
                dict.fromkeys(name for text in blocks for name in ASSIGN.findall(text))
            )
            from .definite_assignment import commits

            if fields and commits(target, entering and not target.is_pseudo):
                fields = []
            self.live += len(fields)
            self.undo_count += 1
            if self.live > 12 and entering and hasattr(self, "batches"):
                from .deferred_rows import attempt

                self.live -= len(fields)
                self.undo_count -= 1
                attempt(self, d + 1, target, blocks)
                self.emit(d, "}")
                return
            self.undo_max = max(self.live, self.undo_max)
            require(self.live <= 12, "undo budget")
            for j, name in enumerate(fields):
                self.emit(
                    d + 1, f"{self.types[name]} saved_{d}_{j} = fcx->ctx.vars.{name};"
                )
            self.run(d + 1, blocks)
            self.group(d + 1, target, entering and not target.is_pseudo, False)
            for j, name in enumerate(fields):
                self.emit(d + 1, f"fcx->ctx.vars.{name} = saved_{d}_{j};")
            self.live -= len(fields)
        self.emit(d, "}")

    def packed(self, d, s, choices):
        key = (
            self.index
            if self.index and self.index.source == self.l.ids[s.path]
            else None
        )
        sequence = []
        groups = defaultdict(list)
        kinds = []
        indices = []
        patterns = {}
        for j, t in enumerate(choices):
            begin = len(self.out)
            self.edge(1, s, False, t)
            raw = "\n".join(self.out[begin:])
            del self.out[begin:]
            body, pattern = normalize(raw)
            require(pattern, "unshareable transition")
            sequence.append(body)
            kinds.append(patterns.setdefault(pattern, len(patterns)))
            indices.append(len(groups[pattern]))
            groups[pattern].append(j)
        require(len(groups) <= min(12, len(choices) // 3), "heterogeneous transitions")
        self.emit(d, "{")
        self.emit(d + 1, "int i;")
        if isinstance(key, Index):
            self.emit(d + 1, "@M@Int key = " + key.key + ";")
            self.emit(
                d + 1, f"if (key >= {key.first} && key < {key.first + len(choices)}) {{"
            )
            word = table_integer((key.first, key.first + len(choices) - 1))
            self.emit(d + 2, f"i = ({word})key - {key.first};")
        elif isinstance(key, Partition):
            ids = [i for i, sub in enumerate(key.by_arm) for _ in sub]
            self.emit(d + 1, iterator(key, dict(enumerate(ids)), False))
        elif key:
            from .event_entry import loop

            self.emit(d + 1, loop(key, self.poll))
        else:
            self.emit(d + 1, "for (i=0; i<%d; ++i) {" % len(choices))
        type_decl, selector = column(kinds, "edge_type", "i")
        pos_decl, index = column(indices, "edge_rank", "i")
        self.emit(d + 2, "(void)i;")
        for line in [type_decl, pos_decl]:
            if line:
                self.emit(d + 2, line)
        self.emit(d + 2, "switch (" + selector + ") {")
        for k, group in enumerate(groups.values()):
            body = (
                packed_body([sequence[j] for j in group], self.l, index)
                if len(group) > 1
                else sequence[group[0]]
            )
            require(body, "incompatible action fields")
            self.emit(d + 2, "case %d:" % k)
            self.emit(d + 3, body)
            self.emit(d + 3, "break;")
        self.emit(d + 2, "default: return 0;")
        self.emit(d + 2, "}")
        self.emit(d + 1, "}")
        self.emit(d, "}")
        self.arms += len(choices)

    def group(self, d, s, initial, top):
        choices = s.init_transitions if initial else s.transitions_from
        if (
            (
                top
                or (
                    getattr(self, "index", None)
                    and self.index.source == self.l.ids.get(s.path)
                )
            )
            and not initial
            and len(choices) >= 6
        ):
            return self.packed(d, s, choices)
        require(len(choices) <= 16, "nested transition budget")
        for t in choices:
            self.edge(d, s, initial, t)

    def compile(self):
        machine_layout = self.l
        chunks = []
        for s in machine_layout.states:
            self.current = s
            self.out = []
            self.group(2, s, not s.is_leaf_state, True)
            if s.is_stoppable and self.replay:
                self.stable(2, s)
            elif s.is_stoppable:
                self.run(2, self.ops[s.path, "during"])
            else:
                self.emit(2, "fcx->delta = 1;")
            self.emit(2, "return 1;")
            chunks.append("\n".join(self.out) + "\n")
        body = (
            "    switch (source) {\n"
            + "".join("    case %d:\n%s" % (i, text) for i, text in enumerate(chunks))
            + "    default: return 0;\n    }"
        )
        rows = partition(chunks, machine_layout) if len(chunks) >= 16 else None
        if rows and len(rows[0]) < len(body) * 0.88:
            body, self.folded = rows
        require(
            len(body)
            < (
                256000
                if self.large
                else 360000
                if getattr(self, "nested_checks", False)
                else 130000
            )
            and (
                self.arms
                or self.folded
                or len(machine_layout.states) < 30
                or getattr(self, "nested_checks", False)
            ),
            "ineffective compact rows",
        )
        original = (
            "    @M@Vars original = fcx->ctx.vars;\n"
            if self.probes or self.replay
            else ""
        )
        header = """static int @P@run_cycle(@T@Priv *fcx)
{
    @M@ *machine = @P@pub(fcx);
%s    int source = fcx->started ? fcx->ctx.main.frames[fcx->ctx.main.size-1].state : @ROOT_ID@;
    if ((unsigned)source >= %du) return 0;
    (void)machine;
""" % (original, len(machine_layout.states))
        code = header + body + "\n}\n"
        features = ["ordered_transition_rows"]
        if self.undo_count:
            features.append("field_undo")
        if self.arms:
            features.append("candidate_columns")
        if self.index:
            features.append("entry_precondition")
        from .deferred_rows import functions

        code = functions(self) + code
        if self.deferred:
            features.append("deferred_undo")
        return machine_layout.fill(
            helpers(machine_layout, self.replay, False) + code
        ), dict(
            deferred=self.deferred,
            features=features,
            snapshot=False,
            slots=0,
            undo_fields=self.undo_max,
            transactions=self.undo_count,
            packed_sources=self.folded,
            packed_edges=self.arms,
            direct_chars=len(code),
        )

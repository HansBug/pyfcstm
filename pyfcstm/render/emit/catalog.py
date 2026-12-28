"""Plan private transition columns from the model, sharing the upstream stage emitter."""

import re
from typing import List, Tuple

from pyfcstm.render import c_kernel as kernel
from pyfcstm.render.c_kernel import Region, _identifier_list

from .action_columns import action_shapes, shrink_actions
from .rom_tables import ATTR, SUBSCRIPT, emit_column, stages
from .shared_actions import emit_actions, group_actions, shared


class UnmappedColumn(ValueError):
    """An engine or restore block requires a complete layout."""


class Catalog(kernel._Emitter):
    """Produce declarations from typed rows. Actions stay separate from dispatch and public methods."""

    def __init__(self, layout, lower, meta):
        super().__init__(layout.plan, layout.cls, layout.macro)
        self.layout = layout
        self.lower = lower
        self.meta = meta
        self.actions = {}
        self.fields = {}
        self.columns = {}
        self.action_rows = {}
        self.targets = []
        self.scope_accessors = {}

    def write(self, block):
        if block.startswith("static int ") or block.startswith(
            "static PYFCSTM_GENERATED_UINT64 "
        ):
            match = re.match(
                r"static int (\w+)\(\w+ \*machine, \w+Vars \*scope\)\n\{\n(.*)\}\n\Z",
                block,
                re.S,
            )
            block = ATTR + self.lower(block[7:])
            if match:
                self.actions[match[1]] = block[block.index("{\n") + 2 : -2]
        if block.startswith("static const "):
            block = ATTR + block[7:]
        super().write(block)

    def _constant_list(self, name, values):
        # These three arrays are consumed exclusively via integer subscripts.
        if values and name in (
            self.layout.values["P"] + "scope_parent",
            self.layout.values["P"] + "enclosing_region",
            self.layout.values["P"] + "flush_order",
        ):
            lo, hi = min(values), max(values)
            if lo >= -127 and hi <= 32767:
                self.write(
                    emit_column("signed char" if hi <= 127 else "short", name, values)
                )
                return name
        return super()._constant_list(name, values)

    def generate(self, compact):
        if not compact:
            return self.layout.fill(super().render())
        return self.layout.fill(self.column_tables())

    def column_tables(self):
        # Match the reference traversal. Each state receives a stable stage index,
        # then each original edge receives its ordered transition identifier.
        plan = self.plan
        cls = self.cls
        prefix = "_%s_" % cls
        states, regions = plan.states, plan.regions
        scopes = len(states) + len(regions)

        enter, during, exit_ = [], [], []
        plain_before, plain_after = [], []
        aspect_before: List[str] = [""] * scopes
        aspect_after: List[str] = [""] * scopes
        for index, state in enumerate(states):
            tag = "%sstage_%d_" % (prefix, index)
            enter.append(
                self._stage_function(
                    tag + "enter",
                    [item for _, item in state.list_on_enters(with_ids=True)],
                    index,
                    -1,
                )
            )
            during.append(
                self._stage_function(
                    tag + "during",
                    [
                        item
                        for _, item in state.list_on_durings(aspect=None, with_ids=True)
                    ],
                    index,
                    -1,
                )
            )
            exit_.append(
                self._stage_function(
                    tag + "exit",
                    [item for _, item in state.list_on_exits(with_ids=True)],
                    index,
                    -1,
                )
            )
            plain_before.append(
                self._stage_function(
                    tag + "pbefore",
                    [
                        item
                        for _, item in state.list_on_durings(
                            aspect="before", with_ids=True
                        )
                    ],
                    index,
                    -1,
                )
            )
            plain_after.append(
                self._stage_function(
                    tag + "pafter",
                    [
                        item
                        for _, item in state.list_on_durings(
                            aspect="after", with_ids=True
                        )
                    ],
                    index,
                    -1,
                )
            )
        for scope in list(states) + list(regions):
            number = plan.scope_index(scope)
            tag = "%sstage_%d_" % (prefix, number)
            aspect_before[number] = self._stage_function(
                tag + "abefore",
                [
                    item
                    for _, item in scope.list_on_during_aspects(
                        aspect="before", with_ids=True
                    )
                ],
                -1,
                number,
            )
            aspect_after[number] = self._stage_function(
                tag + "aafter",
                [
                    item
                    for _, item in scope.list_on_during_aspects(
                        aspect="after", with_ids=True
                    )
                ],
                -1,
                number,
            )

        state_initial: List[List[int]] = []
        state_outgoing: List[List[int]] = []
        for state in states:
            owner = state.parent.path if state.parent is not None else ()
            state_initial.append(
                [self._transition_row(t, state.path) for t in state.init_transitions]
            )
            state_outgoing.append(
                [self._transition_row(t, owner) for t in state.transitions_from]
            )
        # Number initial region transitions after the state rows. The
        # result indices are already available in the ordered dispatch plan.
        for region in regions:
            for transition in region.init_transitions:
                self._transition_row(transition, region.path)

        self.root_first = state_initial[0][0] if state_initial[0] else None
        self.add_columns(enter, during, exit_, state_outgoing)
        self.write(
            "static const unsigned char %sis_pseudo[%d] = {%s};\n"
            % (
                prefix,
                len(states),
                _identifier_list([1 if s.is_pseudo else 0 for s in states]),
            )
        )
        parents: List[int] = []
        paths: List[Tuple[str, ...]] = []
        for state in states:
            parent = state.parent
            if parent is None:
                parents.append(-1)
            elif isinstance(parent, Region):
                parents.append(len(states) + plan.region_index[parent.path])
            else:
                parents.append(plan.state_index[parent.path])
            paths.append(state.path)
        for region in regions:
            parents.append(plan.state_index[region.parent.path])
            paths.append(region.path)
        self._constant_list(prefix + "scope_parent", parents)
        order = sorted(
            range(scopes), key=lambda number: (-len(paths[number]), paths[number])
        )
        self._constant_list(prefix + "flush_order", order)
        enclosing: List[int] = []
        for state in states:
            scope = state.parent
            while scope is not None and not isinstance(scope, Region):
                scope = scope.parent
            enclosing.append(plan.region_index[scope.path] if scope is not None else -1)
        self._constant_list(prefix + "enclosing_region", enclosing)
        for name, table, size in (
            ("plain_before", plain_before, len(states)),
            ("plain_after", plain_after, len(states)),
            ("aspect_before", aspect_before, scopes),
            ("aspect_after", aspect_after, scopes),
        ):
            self.scope_actions(prefix + name, table)
        self.write(
            "static const char *const %sstate_paths[%d] = {%s};\n"
            % (
                prefix,
                len(states),
                ", ".join('"%s"' % ".".join(s.path) for s in states),
            )
        )
        self.write(
            "static PYFCSTM_GENERATED_UNUSED const char *const %sstate_names[%d] = {%s};\n"
            % (prefix, len(states), ", ".join('"%s"' % s.name for s in states))
        )
        self._emit_vars(plan)
        return "".join(self.lines)

    def scope_actions(self, symbol, table):
        """Omit null-only stage tables and intern small function dictionaries."""
        declaration, expression = stages(
            symbol + "_stage", table, self.layout.values["T"] + "ActionFn"
        )
        self.write(declaration)
        self.scope_accessors[symbol] = expression

    def add_columns(self, enter, during, exit_, outgoing):
        plan = self.plan
        p, t = self.layout.values["P"], self.layout.values["T"]
        kinds = [2 if s.regions else 1 if s.substates else 0 for s in plan.states]
        for s in plan.states:
            indices = [plan.region_index[r.path] for r in s.regions.values()]
            if indices and indices != list(
                range(indices[0], indices[0] + len(indices))
            ):
                raise UnmappedColumn("discontinuous regional declaration")
        self.columns["kinds"] = emit_column("unsigned char", p + "kinds", kinds)
        self.columns["has_outgoing"] = emit_column(
            "unsigned char", p + "has_outgoing", [int(bool(x)) for x in outgoing]
        )
        self.fields = {
            "kind": p + "kinds[{}]",
            "outgoing_count": p + "has_outgoing[{}]",
            "region_count": self.cls + "_configuration_states[{}].region_count"
            if plan.regions
            else "((void)({}), 0)",
        }
        effects = [row["effect"] for row in plan.transitions]
        self.targets = [row["to"] for row in plan.transitions]
        if len(plan.transitions) != len(self.layout.ordered) or not self.targets:
            raise ValueError("transition numbering mismatch")
        dtype = (
            "signed char"
            if max(self.targets) <= 127
            else "short"
            if max(self.targets) <= 32767
            else "int"
        )
        self.columns["targets"] = emit_column(dtype, p + "targets", self.targets)
        for name, values in [
            ("effects", effects),
            ("enter", enter),
            ("during", during),
            ("exit", exit_),
        ]:
            symbol = p + ("" if name == "effects" else "on_") + name
            declaration, self.fields[name] = stages(symbol, values, t + "ActionFn")
            self.columns[name] = declaration
            self.action_rows[name] = (symbol, values)

    def accessors(self, body):
        """Bind private state accesses in a runtime helper to its selected column layout."""
        p, ty = self.layout.values["P"], self.layout.values["T"]
        if self.root_first is not None:
            body = body.replace(p + "states[0].initial[0]", str(self.root_first))
        for symbol, expression in self.scope_accessors.items():
            body = re.sub(
                symbol + r"\[" + SUBSCRIPT + r"\]",
                lambda m: expression.format(m[1]),
                body,
            )
            if symbol + "[" in body:
                raise UnmappedColumn("unbound scope stage " + symbol)
        target = p + r"states\[" + SUBSCRIPT + r"\]\."
        first = (
            self.cls + "_configuration_states[{}].first_region"
            if self.plan.regions
            else "((void)({}), 0)"
        )
        body = re.sub(
            target + r"regions\[(k|0|i|index)\]",
            lambda m: "(" + first.format(m[1]) + " + " + m[2] + ")",
            body,
        )
        for field, expr in self.fields.items():
            if field != "effects":
                body = re.sub(target + field + r"\b", lambda m: expr.format(m[1]), body)
        body = re.sub(
            p + r"regions_info\[(stack|st\.stack|region)\]\.owner",
            lambda m: self.cls + "_configuration_region_owners[" + m[1] + "]",
            body,
        )
        body = body.replace(
            "    const " + ty + "Transition *t = &" + p + "transitions[tid];\n", ""
        )
        body = body.replace(
            "#if defined(PYFCSTM_OBSERVE_TRANSITION)\n    "
            + p
            + "observe_transition(m, c, tid, t->event);\n#endif\n",
            "",
        )
        body = re.sub(r"\bt->effect\b", self.fields["effects"].format("tid"), body)
        body = re.sub(r"\bt->to\b", p + "targets[tid]", body)
        unknown = re.search(
            r"\bt->(?:event|effect|guard|to)\b|"
            + p
            + r"(?:states|regions_info|transitions)\[",
            body,
        )
        if unknown:
            raise UnmappedColumn(body[unknown.start() :].splitlines()[0][:96])
        return body

    def bank_encoding(self, bank):
        """Bind the effect, target and action row together only for a complete loop."""
        if bank.flat:
            self.meta["flat_event_steps"] = True
        symbol, values = self.action_rows["effects"]
        if action_shapes(self.layout, values, self.actions) is not None:
            # Prefer the smaller direct dispatch for simple stores and hooks.
            return None
        groups = group_actions(self.layout, self.meta, values, self.actions)
        if groups is None:
            return None
        encoding = bank.columns.encode(self.targets, groups.kinds, groups.ranks)
        if encoding is None:
            return None
        self.columns["effects"] = emit_actions(
            self.layout, self.layout.values["P"] + "combined_effects", groups, encoding
        )
        del self.columns["targets"]
        del self.action_rows["effects"]
        self.meta.setdefault("shared_actions", {})[symbol] = [
            len(values),
            len(groups.patterns),
        ]
        self.meta["encoded_edges"] = dict(
            transitions=len(self.targets),
            verified_calls=sum(map(len, bank.columns.rows)),
            kind_bits=encoding.kind_bits,
            target_bits=encoding.target_bits,
        )
        return encoding

    def dispatch(self, engine, bank=None):
        p = self.layout.values["P"]
        candidates = (
            r"(?ms)^static (?:PYFCSTM_GENERATED_UNUSED )?void "
            + p
            + r"candidates\([^\n]*\n\{\n.*?^\}\n"
        )
        if bank is not None:
            engine = bank.emit(
                self.layout, self.fields["effects"], self.bank_encoding(bank)
            )
        else:
            engine = re.sub(candidates, "", engine)
        # Multiple call sites can share one literal column. No action body,
        # public API or file is re-parsed to discover the transition records.
        block = "".join(self.columns.values()) + self.accessors(self.lower(engine))
        block = shrink_actions(
            block, self.layout, self.meta, self.action_rows.values(), self.actions
        )
        traits = self.meta.get("features", ())
        if any(x.startswith("regional_") for x in traits) or self.meta.get(
            "region_scan"
        ):
            block = shared(
                block,
                self.layout,
                self.meta,
                self.action_rows.values(),
                self.actions,
            )
        return block


def use_columns(machine_layout, engine):
    p = machine_layout.values["P"]
    return (
        len(machine_layout.ordered) > 0
        and len(machine_layout.states) + len(machine_layout.plan.regions) <= 32760
        and engine.count(p + "candidates(") <= 1
        and "t->guard" not in engine
        and "t->initial" not in engine
    )

"""Model-driven native planning. The Jinja files own all output, includes and public API bodies."""

import re

from pyfcstm.render import c_kernel as kernel
from pyfcstm.render.c_configuration import render_c_configuration_source
from pyfcstm.render.c_kernel_engine import ENGINE_CODE, ENGINE_TYPES
from pyfcstm.render.c_runtime import render_c_reset_vars_body
from pyfcstm.utils import to_c_identifier

from .arith import masks
from .arrays import layout_stores, modulo_functions, plan_modulo
from .c_predicates import simplify
from .catalog import Catalog, UnmappedColumn, use_columns
from .classify import enabled
from .dense import NEVER, reset_table
from .diagnostic_space import ErrorSpace
from .hot_stack import constant_chain, reject_completed, single_position
from .initial_floats import RESET, group_entries, reset
from .layout import Layout, replace_one
from .position_flat import flatten
from .position_tables import narrow, optimize
from .rom_tables import ATTR, hook_offsets
from .selection import choose
from .storage import plan_storage


def ascii_rows(source):
    buf = source.encode("ascii") + b"\x00"
    return "\n".join(
        "    " + ",".join(map(str, buf[i : i + 36])) + ","
        for i in range(0, len(buf), 36)
    )


def annotate(section, machine_layout):
    names = "(?:region_pending|region_done|is_stoppable|no_outgoing_pseudo|run_action|fail|enter_state|execute_initial|execute_transition|candidates|vars_hash|vars_equal|check_candidate|event_active|next_region|run_leaf_during|flush_after)"
    return re.sub(
        "^static (?!PYFCSTM_GENERATED_UNUSED)([^\n]* "
        + re.escape(machine_layout.values["P"])
        + names
        + r"\()",
        ATTR + r"\1",
        section,
        flags=re.M,
    )


def glue(machine_layout, hot, compact):
    cases = []
    for row in kernel.hook_rows(machine_layout.model):
        f = row["hook_field"]
        cases.append(
            "    case %d:\n        if (m->hooks->%s != NULL) {\n            m->hooks->%s(_%s_pub(m), &ctx, m->hook_user_data);\n        }\n        break;"
            % (machine_layout.plan.hook_id(row["func_name"]), f, f, machine_layout.cls)
        )
    block = machine_layout.fill(
        kernel._HOOK_AND_GLUE.replace("@HOOK_CASES@", "\n".join(cases))
    )
    block = constant_chain(block, machine_layout)
    if hot:
        block = single_position(reject_completed(block, machine_layout), machine_layout)
        block = optimize(block, machine_layout)
        if not machine_layout.plan.regions:
            block = flatten(block, machine_layout)
    if compact:
        block = hook_offsets(block, machine_layout)
    return block


def finite_checks(machine_layout, variables, expr):
    """Validate fields in declaration order. Avoid a stack-sized local object."""
    if not variables:
        return ""
    fields = [(to_c_identifier(v.name), v.name) for v in variables]
    prefix = (
        "initial_vars->"
        if expr == "hot"
        else "p->ctx.vars."
        if expr == "init"
        else "context.vars."
    )
    if (
        len(variables) >= 8
        and len(machine_layout.plan.var_names) <= 6000
        and all(re.fullmatch("[a-zA-Z0-9_]+", name) for field, name in fields)
    ):
        base = {
            "hot": "initial_vars",
            "init": "&p->ctx.vars",
            "temporary": "&context.vars",
        }[expr]
        offsets = ", ".join(
            "offsetof(@M@Vars, " + field + ")" for field, name in fields
        )
        names = ", ".join('"' + name + '"' for field, name in fields)
        return machine_layout.fill(
            """    {
        static const unsigned short at[] = {"""
            + offsets
            + """};
        static const char *const labels[] = {"""
            + names
            + """};
        typedef char offsets_fit[(sizeof(@M@Vars) < 65536u) ? 1 : -1];
        unsigned i;
        (void)sizeof(offsets_fit);
        for (i=0; i<sizeof(at)/sizeof(at[0]); ++i) {
            const double x = *(const double *)(const void *)((const unsigned char *)"""
            + base
            + """ + at[i]);
            if (!(x >= -DBL_MAX && x <= DBL_MAX)) {
                @P@set_error(machine,"Initial value for %s must be finite",labels[i]);
                return @MM@_FAILURE;
            }
        }
    }
"""
        )
    return "".join(
        machine_layout.fill(
            '    if (!(%s >= -DBL_MAX && %s <= DBL_MAX)) {\n        @P@set_error(machine, "Initial value for %s must be finite");\n        return @MM@_FAILURE;\n    }\n'
            % (prefix + field, prefix + field, name)
        )
        for field, name in fields
    )


class NativePlan:
    """Plan one native translation unit from the model and its template settings.

    Both the header and the implementation use this deterministic calculation.
    No model or mutable working state survives a template invocation.
    """

    def __init__(self, model, compact, poll, embed_source):
        if type(embed_source) is not bool:
            raise TypeError("embed_dsl_source must be a YAML boolean")
        self.embed_source = embed_source
        if type(compact) is not bool:
            raise TypeError("compact_storage must be a YAML boolean")
        machine_layout = Layout(model)
        self.layout = machine_layout
        self.selection = choose(machine_layout, poll, compact)
        engine = self.selection.engine
        meta = self.meta = self.selection.requirements
        self.checked = self.selection.checked
        self.compact = meta["compact"] = compact and not self.checked
        self.default_engine = (
            machine_layout.fill(ENGINE_CODE)
            if not self.compact and not self.checked
            else ""
        )
        self.preflight = "preflight" in meta
        self.toggle = machine_layout.fill(
            enabled()
            + (" && !defined(PYFCSTM_EXPRESSION_ERROR)" if self.preflight else "")
        )
        # Only the checked engine needs a cache for unique event queries.
        # Use the very same condition for the definition and the call site.
        self.cache_condition = "#if !(" + self.toggle[len("#if ") :] + ")"
        self.events = self.selection.events
        self.indexed = meta.get("indexed", False)
        self.once = meta.get("unique_polls", False)
        self.reset_poll = not (self.once and self.compact)
        self.poll_table = poll and 12 <= len(machine_layout.plan.events) <= 6000
        self.probe = (
            next(
                (
                    k
                    for k in ("projected", "parent", "state")
                    if machine_layout.fill("@P@probe_" + k + "(") in engine
                ),
                "",
            )
            if poll
            else ""
        )
        self.guard = bool(meta.get("guard_restart"))
        self.hot = (
            max(machine_layout.plan.main_depth, machine_layout.plan.region_depth) <= 64
            and len(machine_layout.states) + len(machine_layout.plan.regions) <= 32760
        )
        self.single = self.hot and bool(machine_layout.plan.regions)
        n = len(machine_layout.plan.events)
        self.base_words = max(1, (n + 31) // 32)
        self.words = (
            max(self.base_words, meta.get("event_words", 0))
            if meta["events"] == "priority-mask"
            else self.base_words
        )
        if self.compact and (self.once or meta["events"].startswith("rank")):
            self.words = 1
        self.offsets = 12 <= len(model.persistent_variables) <= 6000
        self.ints = {
            to_c_identifier(k)
            for k, v in model.persistent_variables.items()
            if v.type == "int"
        }
        self.floats = [
            v for v in model.persistent_variables.values() if v.type == "float"
        ]
        self.divisors = set()
        meta.update(
            power_masks=0,
            folded_stores=0,
            small_hot_stack=self.hot,
            event_words_used=self.words,
        )
        bridge = glue(machine_layout, self.hot, self.compact)
        required_members = engine + bridge
        self.diagnostics = ErrorSpace(machine_layout, poll) if self.compact else None
        if self.diagnostics:
            self.diagnostics.include(bridge)
        self.table_types = machine_layout.fill(kernel._TABLE_TYPES)
        engine = self.lower(engine)
        table = Catalog(machine_layout, self.lower, meta)
        use = meta["trimmed_tables"] = (
            self.compact and self.hot and use_columns(machine_layout, engine)
        )
        if use:
            try:
                self.tables = table.generate(True)
                new_bridge = table.accessors(bridge)
                new_engine = table.dispatch(engine)
            except UnmappedColumn as error:
                # UnmappedColumn marks a private table use outside the column schema.
                # Rebuild the original rows on an untouched plan to preserve edge numbering.
                meta["trimmed_tables"] = False
                meta["full_table_reason"] = str(error)
                self.tables = Catalog(Layout(model), self.lower, meta).generate(False)
            else:
                engine, bridge = new_engine, new_bridge
        else:
            self.tables = table.generate(False)
        self.bridge = bridge
        self.engine = annotate(engine, machine_layout)
        self.default_engine = annotate(self.default_engine, machine_layout)
        self.modulo = modulo_functions(machine_layout, self.divisors)
        self.reset = self.variable_defaults()
        if self.compact:
            self.diagnostics.include(self.reset)
        self.storage = plan_storage(
            machine_layout,
            meta,
            poll,
            required_members,
            self.words,
            self.diagnostics.bytes() if self.compact else 512,
        )
        self.engine_types = self.types()
        self.init_check = finite_checks(machine_layout, self.floats, "init")
        self.hot_check = finite_checks(
            machine_layout, self.floats, "hot" if self.hot else "temporary"
        )
        meta.update(short_divisors=len(self.divisors), compact=self.compact)

    def lower(self, fn):
        machine_layout = self.layout
        if self.diagnostics:
            self.diagnostics.include(fn)
        code, count = masks(fn, machine_layout)
        self.meta["power_masks"] += count
        code = plan_modulo(code, machine_layout, self.divisors)
        # Discard only statically false literal divisor tests.
        code = NEVER.sub("", code)
        if self.offsets:
            code, folded = layout_stores(code, machine_layout, self.ints)
            self.meta["folded_stores"] += folded
        return simplify(code)

    def types(self):
        plan = self.layout
        fields = dict(plan.values)
        body = ENGINE_TYPES
        if self.storage.ledger is not None:
            pending_slots = self.storage.ledger
            for key in ["before_done", "after_pending"]:
                body = body.replace(
                    key + "[@NSR@]", key + "[" + str(pending_slots) + "]"
                )
        if self.meta.get("track_region_stack"):
            body = replace_one(
                body,
                "    int steps;\n} @T@Run;",
                "    int steps;\n    int recent, highest, begin;\n} @T@Run;",
            )
        return kernel._fill(body, fields)

    def variable_defaults(self):
        machine_layout = self.layout
        defaults = render_c_reset_vars_body(
            machine_layout.model.defines,
            machine_layout.cls,
            machine_layout.macro,
            initial_options=True,
        )
        if self.offsets:
            defaults, count = reset_table(defaults, machine_layout, self.ints)
            self.meta["initial_fields"] = count
        if 8 <= len(self.floats) and len(machine_layout.plan.var_names) <= 6000:
            defaults, count = group_entries(
                defaults, RESET, reset, {to_c_identifier(f.name) for f in self.floats}
            )
            self.meta["float_defaults"] = count
        return machine_layout.fill(defaults)

    def configuration(self):
        machine_layout = self.layout
        block = render_c_configuration_source(
            machine_layout.model, machine_layout.cls, machine_layout.macro
        )
        if self.hot:
            block = narrow(block, machine_layout)
        return block

"""Model-driven native planning. The Jinja files own all output, includes and public API bodies."""

import re
from dataclasses import dataclass, replace

from jinja2 import TemplateRuntimeError

from pyfcstm.render import c_kernel as kernel
from pyfcstm.render.c_configuration import _configuration_source
from pyfcstm.render.c_kernel_engine import ENGINE_CODE, _engine_types
from pyfcstm.render.c_runtime import _quote_c_string
from pyfcstm.utils import to_c_identifier

from ..analysis.classify import enabled
from ..analysis.layout import Layout
from .catalog import Catalog, UnmappedColumn, use_columns
from .columns.arrays import (
    NEVER,
    RESET,
    group_entries,
    layout_stores,
    plan_modulo,
    reset,
    reset_table,
)
from .expressions import masks, simplify
from .position_tables import plan_bridge
from .rom_tables import ATTR, hook_dispatch
from .selection import choose
from .storage import ErrorSpace, plan_storage


def utf8_rows(source):
    """Emit a NUL-terminated byte array for a canonical model export.

    Numeric bytes preserve UTF-8 independently of the compiler execution
    charset and avoid the C99 limit on a concatenated string literal.
    """
    buf = source.encode("utf-8") + b"\x00"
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


class NativePlan:
    """Plan one native translation unit from the model and its template settings.

    The implementation and compact header use the same deterministic calculation.
    No model or mutable working state survives a template invocation.
    """

    def __init__(
        self,
        model,
        compact,
        poll,
        embed_source,
        class_name,
        macro_name,
        render_reset,
        sections,
    ):
        if type(embed_source) is not bool:
            raise TemplateRuntimeError("embed_dsl_source must be a YAML boolean")
        self.embed_source = embed_source
        if type(compact) is not bool:
            raise TemplateRuntimeError("compact_storage must be a YAML boolean")
        machine_layout = Layout(
            model, class_name=class_name, macro_name=macro_name, sections=sections
        )
        self.layout = machine_layout
        self.search = machine_layout.plan
        self.selection = choose(machine_layout, poll, compact)
        engine = self.selection.engine
        requirements = self.selection.requirements
        self.checked = self.selection.checked
        self.compact = compact and not self.checked
        self.default_engine = (
            machine_layout.fill(ENGINE_CODE)
            if not self.compact and not self.checked
            else ""
        )
        self.preflight = requirements.preflight
        self.toggle = machine_layout.fill(
            enabled()
            + (" && !defined(PYFCSTM_EXPRESSION_ERROR)" if self.preflight else "")
        )
        # Only the checked engine needs a cache for unique event queries.
        # Use the very same condition for the definition and the call site.
        self.cache_condition = "#if !(" + self.toggle[len("#if ") :] + ")"
        self.events = self.selection.events
        self.indexed = self.selection.implementation == "indexed rows"
        self.once = requirements.unique_polls
        self.reset_poll = not (self.once and self.compact)
        self.poll_table = poll and 12 <= len(machine_layout.plan.events) <= 6000
        self.probe = requirements.poll_probe if poll else ""
        self.guard = requirements.guard_restart
        self.hot = (
            max(machine_layout.plan.main_depth, machine_layout.plan.region_depth) <= 64
            and len(machine_layout.states) + len(machine_layout.plan.regions) <= 32760
        )
        self.single = self.hot and bool(machine_layout.plan.regions)
        n = len(machine_layout.plan.events)
        self.base_words = max(1, (n + 31) // 32)
        self.words = (
            max(self.base_words, requirements.event_words)
            if requirements.event_mode == "priority-mask"
            else self.base_words
        )
        if self.compact and (
            self.once
            or requirements.event_mode == "validate-only"
            or requirements.event_mode.startswith("rank")
        ):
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
        dispatch = hook_dispatch(machine_layout, self.compact)
        bridge = machine_layout.fill(
            plan_bridge(machine_layout, dispatch, self.hot).emit()
        )
        required_members = engine + bridge
        self.diagnostics = ErrorSpace(machine_layout, poll) if self.compact else None
        if self.diagnostics:
            self.diagnostics.include(bridge)
        self.table_types = machine_layout.fill(kernel._TABLE_TYPES)
        table = Catalog(machine_layout, self.lower, requirements)
        if self.compact and self.hot and use_columns(machine_layout, requirements):
            try:
                self.tables = table.generate(True)
                new_bridge = table.accessors(bridge)
                new_engine = table.dispatch(engine)
            except UnmappedColumn:
                # UnmappedColumn marks a private table use outside the column schema.
                # Rebuild the original rows on an untouched plan to preserve edge numbering.
                engine = self.lower(engine)
                full = Layout(
                    model,
                    class_name=class_name,
                    macro_name=macro_name,
                    sections=sections,
                )
                self.tables = Catalog(full, self.lower, requirements).generate(False)
            else:
                engine, bridge = new_engine, new_bridge
        else:
            engine = self.lower(engine)
            self.tables = table.generate(False)
        self.walk = self.selection.walk
        if self.walk and self.walk.access:
            self.walk = replace(self.walk, access=self.lower(self.walk.access))
        self.bridge = bridge
        self.engine = annotate(engine, machine_layout)
        self.default_engine = annotate(self.default_engine, machine_layout)
        self.reset = self.variable_defaults(render_reset)
        # Parameter expressions run before persistent defaults and can be
        # the only site requiring a floating diagnostic.
        self.reset_parameters = render_reset(
            model.defines,
            machine_layout.cls,
            machine_layout.macro,
            parameters=True,
            initial_options=True,
        )
        if self.compact:
            self.diagnostics.include(self.reset)
            self.diagnostics.include(self.reset_parameters)
        self.storage = plan_storage(
            machine_layout,
            requirements,
            poll,
            required_members,
            self.words,
            self.diagnostics.bytes() if self.compact else 512,
            compact=self.compact,
        )
        self.engine_types = machine_layout.fill(
            _engine_types(self.storage.ledger, requirements.track_region_stack)
        )
        self.float_fields = tuple(
            (to_c_identifier(v.name), v.name) for v in self.floats
        )
        self.float_table = (
            len(self.float_fields) >= 8
            and len(machine_layout.plan.var_names) <= 6000
            and all(re.fullmatch("[a-zA-Z0-9_]+", n) for _, n in self.float_fields)
        )

    @property
    def float_diagnostics(self):
        return any(
            "%.15g" in section
            for section in (
                self.tables,
                self.reset,
                self.reset_parameters,
                self.engine,
                self.default_engine,
                self.bridge,
            )
        )

    @staticmethod
    def source_literal(line):
        """Quote one ASCII model line without interpreting backslashes in comments."""
        # Jinja's tojson escapes HTML punctuation. Unescaping it by substitution
        # also rewrites literal DSL text such as a documented Unicode escape.
        # Escape '?' for C99 trigraphs after quoting backslashes and quotes.
        return _quote_c_string(line).replace("?", r"\?")

    @staticmethod
    def hook_comment(fragment):
        """Keep lines of hook documentation inside their C99 and C++98 comments."""
        # Trigraphs and backslash-newline splicing precede comment removal.
        # Separate trigraphs and put a visible terminator after a trailing
        # backslash, including a Windows directory followed by whitespace.
        text = re.sub(r"\?(?=\?[=/'()!<>-])", "? ", fragment)
        return "\n".join(
            line + " //" if line.rstrip().endswith("\\") else line
            for line in text.split("\n")
        )

    def lower(self, fn):
        machine_layout = self.layout
        if self.diagnostics:
            self.diagnostics.include(fn)
        code = masks(fn, machine_layout)
        code = plan_modulo(code, machine_layout, self.divisors)
        # Discard only statically false literal divisor tests.
        code = NEVER.sub("", code)
        if self.offsets:
            code = layout_stores(code, machine_layout, self.ints)
        return simplify(code)

    def variable_defaults(self, render_reset):
        machine_layout = self.layout
        defaults = render_reset(
            machine_layout.model.defines,
            machine_layout.cls,
            machine_layout.macro,
            initial_options=True,
        )
        if self.offsets:
            defaults = reset_table(defaults, machine_layout, self.ints)
        if 8 <= len(self.floats) and len(machine_layout.plan.var_names) <= 6000:
            defaults = group_entries(
                defaults, RESET, reset, {to_c_identifier(f.name) for f in self.floats}
            )
        return machine_layout.fill(defaults)

    def configuration(self):
        machine_layout = self.layout
        return _configuration_source(
            machine_layout.model,
            machine_layout.cls,
            machine_layout.macro,
            narrow=self.hot,
        )


@dataclass(frozen=True)
class OrdinaryHeader:
    """Only public constants are needed when capacities remain configurable."""

    search: kernel._Plan
    embed_source: bool
    compact: bool = False
    hook_comment = staticmethod(NativePlan.hook_comment)

    @property
    def base_words(self):
        return max(1, (len(self.search.events) + 31) // 32)


def plan_header(model, embed_source):
    """The ordinary public header does not depend on selected private code."""
    if type(embed_source) is not bool:
        raise TemplateRuntimeError("embed_dsl_source must be a YAML boolean")
    return OrdinaryHeader(kernel._Plan(model), embed_source)

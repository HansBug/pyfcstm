"""Select Python cycle methods from the transition graph before Jinja renders the module."""

from typing import NamedTuple

from jinja2 import TemplateRuntimeError, pass_environment

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model import Operation
from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.model.model import IfBlock
from pyfcstm.model.region import Region
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.expr import create_expr_render_template
from pyfcstm.render.statement import _indent_rendered_text, create_stmt_render_template

from .classify import all_integer
from .event_plan import ranked_source
from .layout import Layout, Unsupported
from .ordered import supported


def region_initial_leaves(layout):
    """Prove a one-step local validation without reading sibling stacks.

    Initial selection receives a fresh one-frame branch. Its only candidate
    cannot own a competing continuation at the same origin. After the guard,
    the new two-frame position differs from that origin and stops immediately.
    The caller still checks the guard, group-depth limit and every sibling.
    Leave fallible actions and callbacks to the reference validation path.
    """
    regions = {r.path for r in layout.plan.regions if len(r.init_transitions) == 1}
    total = all_integer(layout)
    result = set()
    for tid, (src, initial, edge) in enumerate(layout.ordered):
        if not initial or src.path not in regions or edge.to_state is EXIT_STATE:
            continue
        leaf = src.substates[edge.to_state]
        if not leaf.is_stoppable:
            continue
        if total or not (
            layout.aspects
            or edge.effects
            or leaf.list_on_enters()
            or leaf.list_on_durings()
            or src.parent.list_on_durings(aspect="before", with_ids=True)
        ):
            result.add(tid)
    return frozenset(result)


def terminal_targets(layout):
    if not layout.within_limits and not layout.plan.regions:
        return frozenset()
    if layout.plan.regions:
        try:
            supported(layout, False)
        except Unsupported:
            # A completing branch may need to search past the owner. A sole
            # region initial edge to a stable leaf ends the local search here.
            return region_initial_leaves(layout)
    result = set()
    for tid, (source, initial, t) in enumerate(layout.ordered):
        if t.to_state is EXIT_STATE:
            continue
        target = (source if initial else source.parent).substates[t.to_state]
        if target.is_stoppable:
            result.add(tid)
    return frozenset(result)


def detached_owner(layout, rows):
    """Identify active groups whose branches never pop their region frame.

    Each local step either keeps its two frames or replaces the leaf. The
    original parent frame is not written in either case. There is no join,
    interposed callback or aspect that could read an intermediate stack.
    """
    if (
        len(layout.plan.regions) < 4
        or layout.aspects
        or layout.plan.hooks
        or rows is None
        or rows.prefilter
        or getattr(layout, "mod_guard", ())
        or not all_integer(layout)
    ):
        return None
    owners = [s for s in layout.states if s.regions]
    if (
        len(owners) != 1
        or owners[0].parent is not layout.root
        or owners[0].transitions_from
    ):
        return None
    for r in layout.plan.regions:
        for leaf in r.substates.values():
            if not leaf.is_stoppable or any(
                t.to_state is EXIT_STATE for t in leaf.transitions_from
            ):
                return None
    return layout.ids[owners[0].path]


class _Transition(NamedTuple):
    """The global dispatch id and one-based method index within an edge list."""

    tid: int
    sid: int
    kind: str
    idx: int
    tr: object


def _expression_key(expr):
    """Identify repeated integer literals, names and binary subtrees exactly."""
    if type(expr) is Variable:
        return expr.name
    if type(expr) is Integer:
        return int(expr.value)
    if type(expr) is BinaryOp:
        left = _expression_key(expr.x)
        right = _expression_key(expr.y)
        if left is not None and right is not None:
            return expr.op, left, right
    return None


def _standard_scalar_styles(env):
    """Direct integer stores and row predicates assume the stock checked styles.

    Compare the source, never the result of evaluating a sample expression.
    A custom style can branch on a particular identifier or literal. Functions
    and exponentiation always go through the configured expression renderer.
    """

    def scalar(formats):
        return {
            key: text
            for key, text in formats.items()
            if not key.startswith("UFunc") and key != "BinaryOp(**)"
        }

    def name(variable, scope):
        return (
            (
                "{% if _stmt_default_var_roles[VAR] == 'input' %}self.get_input_{{ VAR }}()"
                "{% elif _stmt_default_var_roles[VAR] == 'param' %}self.get_param_{{ VAR }}()"
                "{% else %}SCOPE[{{ VAR | tojson }}]{% endif %}"
            )
            .replace("VAR", variable)
            .replace("SCOPE", scope)
        )

    runtime = dict(env._pyfcstm_stmt_styles["python_runtime"])
    expressions = runtime.pop("expr_templates", {})
    checked = create_stmt_render_template("python")
    checked.pop("expr_templates")
    checked["state_var_target"] = name("name", "_v")
    checked["assign"] = """{{ target }} = self._evaluate_runtime_expr(
    lambda: {{ expr }},
    {{ ("operation assignment to '" ~ name ~ "'") | tojson }},
)"""
    for keyword in ("if", "elif"):
        checked[keyword] = (
            keyword
            + """ self._evaluate_runtime_expr(
    lambda: {{ condition }},
    "if-block condition",
):"""
        )
    scope = create_expr_render_template("python", {"Name": name("node.name", "scope")})
    return (
        runtime == checked
        and not scalar(expressions or {})
        and scalar(env._pyfcstm_expr_styles["python_scope_expr"]) == scalar(scope)
    )


@pass_environment
class ModulePlan:
    """Select safe cycle methods and per-block writes for one generated module."""

    def __init__(self, env, model, embed_source):
        if type(embed_source) is not bool:
            raise TemplateRuntimeError("embed_dsl_source must be a YAML boolean")
        self.embed_source = embed_source
        layout = python_layout(model)
        self.states = layout.states
        self.regions = layout.plan.regions
        self.region_ids = layout.plan.region_index
        self.scope_ids = dict(layout.ids)
        self.scope_ids.update(
            (r.path, len(self.states) + i) for i, r in enumerate(self.regions)
        )
        # _pick and _enabled enumerate the same choices in opposite directions.
        # Keep both tied to the ids used by terminal_targets and _take.
        self.transitions = []
        self.choices = {}
        for tid, (scope, initial, edge) in enumerate(layout.ordered):
            sid = self.scope_ids[scope.path]
            kind = "init" if initial else "out"
            group = self.choices.setdefault((sid, kind), [])
            item = _Transition(tid, sid, kind, len(group) + 1, edge)
            group.append(item)
            self.transitions.append(item)
        self.variables = tuple(model.persistent_variables)
        self._persistent = frozenset(self.variables)
        # Styles and variable roles are fixed for this file only. Never retain
        # a model or callables belonging to the renderer on a shared cache.
        self._guards = {}
        self._assignments = {}
        self._formats = {}
        self.hooks = bool(layout.plan.hooks)
        self.use_labels = bool(self.hooks and layout.plan.regions)
        self.use_events = bool(layout.plan.events)
        self._standard = _standard_scalar_styles(env)
        if not self._standard:
            self.terminals = frozenset()
            self.integer = False
            self.rows = self.leaves = self.flat_owner = None
            return
        self.terminals = terminal_targets(layout)
        # Only operations proved total without a parameter precondition can
        # bypass normalization on the general (including failed checks) path.
        self.integer = all_integer(layout)
        self.rows, self.leaves = cycle_methods(layout)
        self.flat_owner = detached_owner(layout, self.rows)

    @staticmethod
    def ancestors(state):
        """Visit the enclosing states and regions from root to parent."""
        chain = []
        owner = state.parent
        while owner is not None:
            chain.append(owner)
            owner = owner.parent
        return reversed(chain)

    @staticmethod
    def abstract_actions(model):
        """List hook targets in Python's first-use order, states before regions."""
        states = {}
        regions = {}
        for scope, _, item in iter_action_items(model):
            target = _resolve(item)
            if target.is_abstract:
                group = regions if isinstance(scope, Region) else states
                group.setdefault(target.func_name, target)
        for name, item in regions.items():
            states.setdefault(name, item)
        return tuple(states.values())

    @staticmethod
    def resolve(item):
        """Follow the action reference while preserving the original call site."""
        return _resolve(item)

    def guard_lambda(self, guard, expr_render):
        """Emit a checked guard in the surrounding method's indentation."""
        from .python_predicates import guard_lambda

        key = _expression_key(guard) if self._standard else None
        if key in self._guards:
            return self._guards[key]
        text = guard_lambda(expr_render(guard.to_ast_node(), style="python_scope_expr"))
        if key is not None:
            self._guards[key] = text
        return text

    def _literal_assignment(self, env, style, item):
        # Wide dispatch tables often have a unique tag on every edge. Compile
        # the configured integer, target and assignment templates once per style.
        if style not in self._formats:
            fmt = env._pyfcstm_stmt_styles[style]
            expressions = create_expr_render_template(
                fmt.get("expr_lang") or fmt["base_lang"], fmt.get("expr_templates")
            )
            self._formats[style] = (
                env.from_string(expressions["Integer"]),
                env.from_string(fmt["state_var_target"]),
                env.from_string(fmt["assign"]),
                {},
            )
        integer, target, assign, names = self._formats[style]
        name = item.var_name
        if name not in names:
            names[name] = target.render(name=name)
        text = assign.render(
            target=names[name],
            expr=integer.render(node=item.expr.to_ast_node()),
            name=name,
        )
        return _indent_rendered_text(text, "    ", 2)

    @pass_environment
    def statements(self, env, operations, style, stmts_render):
        """Reuse individual assignments only when no statement introduces a local."""
        if not self._standard or not all(
            isinstance(item, Operation) and item.var_name in self._persistent
            for item in operations
        ):
            return stmts_render(operations, style=style, level=2)
        lines = []
        for item in operations:
            if type(item.expr) is Integer and "Integer" not in (
                env._pyfcstm_stmt_styles[style].get("expr_templates") or {}
            ):
                lines.append(self._literal_assignment(env, style, item))
                continue
            expr = _expression_key(item.expr)
            key = style, item.var_name, expr
            if expr is None:
                lines.append(stmts_render([item], style=style, level=2))
                continue
            if key not in self._assignments:
                self._assignments[key] = stmts_render([item], style=style, level=2)
            lines.append(self._assignments[key])
        return "\n".join(lines)

    @staticmethod
    def test_condition(expr):
        """Emit the condition shared by the ordered picker and the DFS iterator."""
        from .python_predicates import if_statement

        return if_statement(expr, indent=4, outer_indent=4)

    def write_set(self, operations):
        """A static over-approximation in declaration order, including every if branch."""
        if not self._standard:
            return ""
        # Abstract actions receive immutable snapshots. They cannot add stores
        # to an independently compiled concrete action block.
        names = set()

        def visit(items):
            for item in items:
                if isinstance(item, IfBlock):
                    for branch in item.branches:
                        if not visit(branch.statements):
                            return False
                elif isinstance(item, Operation):
                    names.add(item.var_name)
                else:
                    return False
            return True

        if not visit(operations):
            return ""
        written = tuple(k for k in self.variables if k in names)
        if not written or len(written) >= len(self.variables):
            return ""
        return ", " + repr(written).replace("'", '"')

    def writeback(self, operations):
        """Build only the invocation for the current action."""
        args = 'operations, scope, "operation block writeback"' + self.write_set(
            operations
        )
        invocation = "self._execute_operation_block(" + args + ")"
        if len(invocation) + 8 <= 88:
            return "    " + invocation
        if len(args) + 12 > 88:
            entries = args.split(", ", 3)
            if len(entries[3]) + 13 > 88:
                body = entries[3][1:-1].rstrip(",").split(", ")
                entries[3] = (
                    "(\n"
                    + "".join("            " + value + ",\n" for value in body)
                    + "        )"
                )
            args = ",\n        ".join(entries) + ","
        return "    self._execute_operation_block(\n        " + args + "\n    )"


def python_layout(model):
    machine_layout = Layout(model, walk_regions=True)
    from .layout import sequential

    machine_layout.long_program = len(machine_layout.ordered) > 2500 and sequential(
        machine_layout
    )
    # With a terminal winner per event, width does not raise path depth.
    if (
        2500 < len(machine_layout.ordered) <= 6500
        and len(machine_layout.states) <= 64
        and machine_layout.within_limits
        and not machine_layout.plan.hooks
        and not machine_layout.aspects
        and ranked_source(machine_layout)
    ):
        machine_layout.long_program = True
    machine_layout.native_proof = False
    from .python_index import prove

    machine_layout.event_grid = prove(machine_layout)
    if (
        machine_layout.event_grid
        and len(machine_layout.states) <= 4096
        and len(machine_layout.ordered) <= 8200
    ):
        machine_layout.long_program = True

    return machine_layout


def cycle_methods(machine_layout):
    from .python_predicates import predicates
    from .python_regions import accept, accept_modes, closed_regions, prepare
    from .python_rows import Rows, active_leaves

    machine_layout.mod_guard = predicates(machine_layout)
    machine_layout.live_program = prepare(machine_layout)
    if (
        not machine_layout.live_program
        and machine_layout.plan.regions
        and (
            machine_layout.plan.hooks
            or machine_layout.aspects
            or any(
                s.regions and s.parent and s.parent is not machine_layout.root
                for s in machine_layout.states
            )
        )
    ):
        machine_layout.live_program = accept(machine_layout)

    if (
        not machine_layout.live_program
        and machine_layout.plan.regions
        and (
            machine_layout.plan.hooks
            or machine_layout.aspects
            or any(s.regions and s.transitions_from for s in machine_layout.states)
        )
    ):
        machine_layout.live_program = accept_modes(machine_layout)

    machine_layout.enclosed = not machine_layout.live_program and closed_regions(
        machine_layout
    )
    try:
        return Rows(machine_layout), None
    except Unsupported:
        # When row execution is unsafe, only active terminal branches may
        # qualify. The template keeps the checked cycle when neither applies.
        return None, active_leaves(machine_layout)

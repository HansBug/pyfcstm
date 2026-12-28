"""Keep the original error and decision order in fallible region actions."""

import re
from collections import defaultdict

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_runtime import render_c_action_body, render_c_condition_body

from .bounded import helpers
from .classify import FIELD, region_owner
from .layout import require
from .uniform import VALID, RegionRows, factor


def compressed(messages):
    if len(messages) == 1:
        return (
            "    (void)index;\n    @P@set_error(machine, " + next(iter(messages)) + ");"
        )
    text = list(messages)
    groups = [
        re.fullmatch(
            r"""("operation assignment to '[A-Za-z_][A-Za-z_0-9]*?)([0-9]+)(' evaluation failed: integer modulo by zero")""",
            msg,
        )
        for msg in text
    ]
    if not all(groups):
        return None
    first = groups[0]
    start = int(first[2])
    if start + len(groups) > 1000000000 or any(
        value != first[1] + str(i + start) + first[3] for i, value in enumerate(text)
    ):
        return None
    return f"    @P@set_error(machine, {first[1]}%d{first[3]}, index + {start});"


class Fallible:
    def __init__(self, machine_layout, poll):
        owner = region_owner(machine_layout)
        require(
            owner is not None
            and not machine_layout.plan.events
            and not machine_layout.plan.hooks
            and not machine_layout.aspects,
            "simple branch topology",
        )
        require(
            not owner.transitions_from or owner is machine_layout.root,
            "owner termination",
        )
        require(
            2 <= len(machine_layout.plan.regions) <= 256
            and len(machine_layout.ordered) < 3300,
            "bounded region work",
        )
        require(
            all(len(s.transitions_from) < 16 for s in machine_layout.states),
            "guard fanout",
        )
        self.l = machine_layout
        self.owner = owner
        self.calls = []
        self.checks = set()
        self.diags = {}
        self.out = []
        self.paths = 0
        self.actions = defaultdict(list)
        for s, g, a in iter_action_items(machine_layout.model):
            require(
                g in ("enter", "exit", "during") and s.is_stoppable, "nonlocal action"
            )
            self.actions[s.path, g].append(_resolve(a).operations)
        self.error = re.compile(
            r"(?m)^([ ]+)if \(([^;{}\n]+)\) \{\n\1    #ifdef PYFCSTM_EXPRESSION_ERROR\n\1    PYFCSTM_EXPRESSION_ERROR\(machine, (?:MODULO_BY_ZERO|DIVISION_BY_ZERO)\);\n\1    #endif\n\1    "
            + re.escape(machine_layout.values["P"])
            + r'set_error\(machine, ("[^"\n%]+")\);\n\1    return '
            + re.escape(machine_layout.macro)
            + r"_FAILURE;\n\1\}"
        )

    def emit(self, d, line):
        self.out.append("    " * d + line)

    def body(self, raw):
        def check(m):
            ident = self.diags.setdefault(m[3], len(self.diags))
            self.calls.append(ident)
            # Preflight must not introduce an addition overflow on a skipped arm.
            # Rewrite only equality with zero and a known small nonnegative offset.
            ident_pattern = (
                re.escape(self.l.cls) + r"_get_(?:input|param)_\w+\(machine\)"
            )
            direct = re.fullmatch(r"\((" + ident_pattern + r")\) == 0", m[2])
            shifted = re.fullmatch(
                r"\(\(\(\((" + ident_pattern + r")\) \+ \(([0-9]{1,7})\)\)\)\) == 0",
                m[2],
            )
            if direct:
                self.checks.add(m[2])
            elif shifted:
                self.checks.add(shifted[1] + " == -" + shifted[2])
            else:
                self.checks.add("1")
            return (
                m[1] + "if (" + m[2] + ") return @P@invalid_mod(machine, %d);" % ident
            )

        code = self.error.sub(check, VALID.sub("", raw + "\n"))
        require(
            "_FAILURE;" not in code
            and "PYFCSTM_EXPRESSION_ERROR" not in code
            and "#" not in code
            and '"' not in code,
            "unclassified failure",
        )
        return FIELD.sub(lambda m: "fcx->ctx.vars." + m[1], code).rstrip()

    def edge(self, i, state, test, blocks, target):
        self.emit(2, "{")
        if test is not None:
            machine_layout = self.l
            raw = render_c_condition_body(
                test,
                machine_layout.model.defines,
                machine_layout.cls,
                machine_layout.macro,
                "transition guard",
            )
            lines = raw.splitlines()[2:-1]
            require(
                lines[-1].strip().startswith("*result = !!("),
                "unknown condition emitter",
            )
            self.emit(3, self.body("\n".join(lines[:-1])))
            self.emit(
                3,
                "if ("
                + self.body(lines[-1].strip()[len("*result = !!(") : -2])
                + ") {",
            )
        for ops in blocks:
            if not ops:
                continue
            machine_layout = self.l
            raw = render_c_action_body(
                ops,
                machine_layout.model.defines,
                machine_layout.cls,
                machine_layout.macro,
            )
            self.emit(4, "{")
            self.emit(4, self.body("\n".join(raw.splitlines()[2:-1])))
            self.emit(4, "}")
        if state is None:
            self.emit(4, "slot->size = 1; slot->region_mode = @MM@_K_ACTIVE;")
            self.emit(
                4,
                "slot->frames[0].mode = @MM@_K_ACTIVE; slot->frames[0].plain_before_pending = 0;",
            )
        if state is not target:
            self.emit(4, "slot->frames[0].state = %d;" % self.l.ids[target.path])
        self.emit(4, f"goto finished_{i};")
        if test is not None:
            self.emit(3, "}")
        self.emit(2, "}")
        self.paths += 1

    def row(self, i, r, state):
        for t in state.transitions_from if state else r.init_transitions:
            require(t.to_state is not EXIT_STATE, "group completion")
            target = r.substates[t.to_state]
            exits = self.actions[state.path, "exit"] if state else []
            self.edge(
                i,
                state,
                t.guard,
                exits
                + [t.effects]
                + self.actions[target.path, "enter"]
                + self.actions[target.path, "during"],
                target,
            )
        if state:
            self.edge(i, state, None, self.actions[state.path, "during"], state)
        self.emit(2, "return 0;")

    def compile(self):
        machine_layout = self.l
        self.emit(
            0,
            """static int @P@advance_checked(@T@Priv *fcx, @T@Ctx *target)
{
    @M@ *machine = @P@pub(fcx);
    @T@RegionStack *slot;
    fcx->ctx.main.frames[0].mode = @MM@_K_ACTIVE;
    fcx->ctx.main.frames[0].plain_before_pending = 0;""",
        )
        if self.owner is not machine_layout.root:
            self.emit(1, "fcx->ctx.main.size = 2;")
            self.emit(
                1,
                "fcx->ctx.main.frames[1].state = %d;"
                % machine_layout.ids[self.owner.path],
            )
            self.emit(1, "fcx->ctx.main.frames[1].mode = @MM@_K_ACTIVE;")
            self.emit(1, "fcx->ctx.main.frames[1].plain_before_pending = 0;")
        regions = RegionRows(self.out)
        for i, r in enumerate(machine_layout.plan.regions):
            self.emit(1, f"slot = &fcx->ctx.regions[{i}];")
            self.emit(
                1,
                f"if (slot->region_mode == @MM@_K_POST_CHILD_EXIT) goto finished_{i};",
            )
            self.emit(1, "switch (!slot->size ? -1 : slot->frames[0].state) {")
            self.emit(1, "case -1:")
            self.row(i, r, None)
            for s in r.substates.values():
                self.emit(1, f"case {machine_layout.ids[s.path]}:")
                self.row(i, r, s)
            self.emit(1, "default: return 0;")
            self.emit(1, "}")
            self.emit(0, f"finished_{i}:;")
            regions.finish()
        self.emit(1, "return 1;")
        self.emit(0, "}")
        require(self.calls and self.checks, "no runtime error checks")
        body, folded = factor(regions, machine_layout)
        require(len(body) < 270000, "excessive check duplication")
        body = body.replace("fcx->ctx.", "target->").replace("&fcx->ctx+", "target+")
        valid = "1" not in self.checks and len(self.checks) <= 12
        predicate = (
            " || ".join("(" + s + ")" for s in sorted(self.checks)) if valid else "1"
        )
        diagnostics = (
            """static int @P@invalid_mod(@M@ *machine, int index)
{
    static const char *const reason[] = {
        """
            + ",\n        ".join(self.diags)
            + """
    };
    @P@set_error(machine, "%s", reason[index]);
    return 0;
}
"""
        )

        short = compressed(self.diags)
        if short:
            diagnostics = (
                diagnostics[: diagnostics.index("    static const")]
                + short
                + "\n    return 0;\n}\n"
            )
        cycle = (
            """
static int @P@run_cycle(@T@Priv *fcx)
{
    @M@ *machine = @P@pub(fcx);
    int need = """
            + predicate
            + """;
    (void)machine;
    if (need) fcx->snapshot = fcx->ctx;
"""
        )
        cycle += """    if (!@P@advance_checked(fcx, &fcx->ctx)) {
        if (need) fcx->ctx = fcx->snapshot;
        return 0;
    }
"""
        cycle += """    fcx->started = 1;
    return 1;
}"""
        return machine_layout.fill(
            helpers(machine_layout, False, False) + diagnostics + body + cycle
        ), dict(
            features=[
                "checked_rows",
                "guarded_snapshot",
            ],
            slots=0,
            snapshot=True,
            factored=folded,
            paths=self.paths,
            checks=len(self.calls),
            unique_checks=len(self.checks),
            preflight=valid,
            direct_chars=len(body),
        )


def lower(machine_layout, poll):
    return Fallible(machine_layout, poll).compile()

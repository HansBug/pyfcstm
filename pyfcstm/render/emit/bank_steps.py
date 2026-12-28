"""Encode repeated branch steps while retaining individual edge identifiers."""

from dataclasses import dataclass
from string import Template
from typing import Tuple

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render.c_kernel import _fill, iter_action_items
from pyfcstm.render.c_kernel_engine import (
    _ENTER_STATE,
    _EXECUTION_STEPS,
    _REGION_GUARDS,
    _bounded_helpers,
)

from .arrays import data_column
from .speculative import NO_ASPECTS


@dataclass(frozen=True)
class EncodedEdges:
    """Bit fields and arguments shared by both kinds of structural step."""

    target_bits: int
    kind_bits: int
    arguments: Tuple[str, ...]


def _argument(values):
    first = values[0]
    step = values[1] - first if len(values) > 1 else 0
    if any(value != first + i * step for i, value in enumerate(values)):
        return None
    if not step:
        return f"{first}ul"
    # Every endpoint is in [0, 2^32). The product also fits unsigned long.
    sign = "+" if step > 0 else "-"
    return f"({first}ul {sign} (unsigned long)unit * {abs(step)}ul)"


@dataclass(frozen=True)
class StepColumns:
    """A root entry and all call sites of one homogeneous region loop."""

    rows: Tuple[Tuple[int, ...], ...]
    arguments: Tuple[str, ...]

    def bind(self, body, encoding=None):
        arguments = self.arguments if encoding is None else encoding.arguments
        return _fill(body, {f"EDGE_{i}": value for i, value in enumerate(arguments)})

    def encode(self, targets, kinds, ranks):
        if len(targets) < 320 or any(len(row) > 512 for row in self.rows):
            return None
        if len(targets) != len(kinds) or len(targets) != len(ranks):
            raise ValueError("inconsistent target and action counts")
        shift = (max(targets) + 2).bit_length()
        bits = max(kinds).bit_length()
        if bits + shift + max(ranks).bit_length() > 32 or shift > 15:
            return None
        packed = [
            (target + 2) | ((kind | (rank << bits)) << shift)
            for target, kind, rank in zip(targets, kinds, ranks)
        ]
        arguments = []
        for row in self.rows:
            argument = _argument([packed[index] for index in row])
            if argument is None:
                return None
            arguments.append(argument)
        return EncodedEdges(shift, bits, tuple(arguments))


class StepCalls:
    """Record call arguments at emission, before literal columns are folded."""

    def __init__(self, size):
        self.root = []
        self.regions = [[] for _ in range(size)]

    def record(self, stack, tid):
        if stack < 0:
            self.root.append(tid)
            return "@EDGE_0@"
        row = self.regions[stack]
        row.append(tid)
        return f"@EDGE_{len(row)}@"

    def columns(self):
        if len(self.root) != 1 or len({len(row) for row in self.regions}) != 1:
            return None
        rows = (tuple(self.root), *zip(*self.regions))
        arguments = []
        for row in rows:
            declaration, value = data_column(row, "step", "unit")
            if declaration:
                return None
            arguments.append(value)
        return StepColumns(rows, tuple(arguments))


def eligible(machine_layout):
    if machine_layout.plan.hooks or machine_layout.aspects:
        return False
    if any(True for _ in iter_action_items(machine_layout.model)):
        return False
    root = machine_layout.root
    if root.regions or len(root.substates) != 1 or len(root.init_transitions) != 1:
        return False
    outer = next(iter(root.substates.values()))
    if (
        not outer.regions
        or outer.transitions_from
        or root.init_transitions[0].to_state != outer.name
    ):
        return False
    if (
        len(outer.regions) != len(machine_layout.plan.regions)
        or machine_layout.ids[outer.path] != 1
    ):
        return False
    for reg in machine_layout.plan.regions:
        if not all(s.is_stoppable or s.is_pseudo for s in reg.substates.values()):
            return False
    # The synthetic root exit can run only after the region owner ends.
    # Each region stays in this owner forever. Require that every pseudo
    # has a successor, and the owner has no transition of its own.
    if any(s.is_pseudo and not s.transitions_from for s in machine_layout.states):
        return False
    return all(
        (src is root and not initial) == (t.to_state is EXIT_STATE)
        for src, initial, t in machine_layout.ordered
    )


@dataclass(frozen=True)
class BankSteps:
    """Bind one complete guarded loop to the compact transition representation."""

    scan: str
    body: str
    columns: StepColumns
    flat: bool

    def emit(self, layout, effect_column, encoding):
        if encoding is None:
            parameter = "int tid"
            lookup = ""
            target = "@P@targets[tid]"
            effect = "@P@run_action(m, c, " + effect_column.format("tid") + ")"
        else:
            parameter = "unsigned long edge"
            mask = (1 << encoding.target_bits) - 1
            lookup = f"    int target = (int)(edge & {mask}ul) - 2;\n"
            target = "target"
            effect = f"@P@combined_effects(m,c,edge >> {encoding.target_bits})"
        steps = _FLAT if self.flat else _EXECUTION_STEPS
        code = steps.substitute(
            parameter=parameter,
            lookup=lookup,
            target=target,
            effect=effect,
            observe="",
            **_REGION_GUARDS,
        )
        helpers = _bounded_helpers(NO_ASPECTS + "\n\n", False, _ENTER_STATE + code)
        return layout.fill(self.scan + helpers + self.columns.bind(self.body, encoding))


# A flat bank has neither lifecycle actions nor exits. Effects still run on
# the selected destination and only the root can enter a composite target.
_SLOT = """    slot = &c->regions[stack];
    slot->size = 1;
    slot->region_mode = @MM@_K_ACTIVE;
    slot->plain_before_pending = 0;
    slot->frames[0].state = (short)${target};
    slot->frames[0].plain_before_pending = 0;
    slot->frames[0].mode = @MM@_K_AFTER_ENTRY;
    return 0;
}

"""

_FLAT = Template(
    """/* The top is a waiting composite or a region frame. */
static int @P@execute_initial(@T@Priv *m, @T@Ctx *c, int stack, ${parameter})
{
${lookup}    @T@RegionStack *slot;
    if (${effect} != 0) {
        return -1;
    }
    if (stack < 0) {
        int k;
        c->main.size = 2;
        c->main.frames[0].plain_before_pending = 0;
        c->main.frames[0].mode = @MM@_K_ACTIVE;
        c->main.frames[1].state = 1;
        c->main.frames[1].mode = @MM@_K_INIT_WAIT;
        c->main.frames[1].plain_before_pending = 1;
        for (k = 0; k < @NR@; ++k) {
            c->regions[k].size = 0;
            c->regions[k].region_mode = @MM@_K_RM_NONE;
            c->regions[k].plain_before_pending = 0;
        }
        return 0;
    }
"""
    + _SLOT
    + """/* 1 when the machine ended, 0 otherwise, -1 on error. */
static int @P@execute_transition(@T@Priv *m, @T@Ctx *c, int stack, ${parameter})
{
${lookup}    @T@RegionStack *slot;
    if (${effect} != 0) {
        return -1;
    }
"""
    + _SLOT
)

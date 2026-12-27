"""Conservative keys for composite entry: multiple guarded initial alternatives per arm."""

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from typing import Tuple

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.model.model import Operation
from pyfcstm.render.c_kernel import _resolve, iter_action_items

from .breakpoints import locate
from .classify import can_raise
from .columns import column
from .entry_key import InputKey
from .indexed import require
from .layout import Unsupported
from .ranges import conjunction


@dataclass(frozen=True)
class Partition:
    """Candidate transition indices in declaration order for each input interval."""

    source: int
    key: InputKey
    cuts: Tuple[int, ...]
    buckets: Tuple[Tuple[int, ...], ...]


def constraints(machine_layout, g, constants):
    result = {}

    def constant(expr):
        if isinstance(expr, Integer):
            return expr.value
        if isinstance(expr, Variable):
            return constants.get(expr.name)
        return None

    for x in conjunction(g):
        if not isinstance(x, BinaryOp) or x.op not in ("==", ">", "<", ">=", "<="):
            continue
        k, op, value = InputKey.parse(machine_layout, x.x), x.op, constant(x.y)
        if not k:
            k, value = InputKey.parse(machine_layout, x.y), constant(x.x)
            op = {"<": ">", ">": "<", "<=": ">=", ">=": "<=", "==": "=="}[op]
        if not k or value is None or not 0 <= value < 2147483000:
            continue
        a, b = result.get(k, (None, None))
        if op in ("==", ">", ">="):
            lo = value + int(op == ">")
            a = max(a, lo) if a is not None else lo
        if op in ("==", "<", "<="):
            hi = value + int(op != "<")
            b = min(b, hi) if b is not None else hi
        result[k] = (a, b)
    return result


def analyze(machine_layout, source=None):
    require(
        (
            not machine_layout.aspects
            and not machine_layout.plan.regions
            and (
                not machine_layout.plan.hooks
                or (
                    machine_layout.native_proof
                    and not any(
                        t.event is not None for _, _, t in machine_layout.ordered
                    )
                )
            )
            and machine_layout.within_limits
        ),
        "no lossless input shortlist",
    )
    sources = (
        [source]
        if source
        else [
            s
            for s in machine_layout.states
            if s.is_stoppable and len(s.transitions_from) >= 7
        ]
    )
    from .expansion_bounds import shallow_dispatch

    wide = shallow_dispatch(machine_layout)
    require(
        len(sources) == 1
        and len(sources[0].transitions_from) <= (1025 if wide else 512)
        and not can_raise(machine_layout),
        "no pure wide source",
    )
    src = sources[0]
    writes = defaultdict(list)
    for s, g, item in iter_action_items(machine_layout.model):
        if g == "enter":
            writes[s.path].extend(_resolve(item).operations)
    rows = []
    for i, t in enumerate(src.transitions_from):
        require(
            t.to_state is not EXIT_STATE and t.event is None,
            "an event has distinct polling obligations",
        )
        dest = src.parent.substates[t.to_state]
        if dest.is_stoppable and i == len(src.transitions_from) - 1 and t.guard is None:
            rows.append((i, {}))
            continue
        require(
            not dest.is_leaf_state and 1 <= len(dest.init_transitions) <= 8,
            "requires an entry group",
        )
        constants = {}
        for op in [*t.effects, *writes[dest.path]]:
            if not isinstance(op, Operation):
                constants.clear()
                continue
            if (
                isinstance(op.expr, Integer)
                and op.var_name in machine_layout.model.persistent_variables
                and machine_layout.model.persistent_variables[op.var_name].type == "int"
            ):
                constants[op.var_name] = op.expr.value
            else:
                constants.pop(op.var_name, None)
        for init in dest.init_transitions:
            require(
                init.event is None
                and init.to_state is not EXIT_STATE
                and dest.substates[init.to_state].is_stoppable,
                "multi-level entry",
            )
            # Both predicates are necessary. A later constraint on the same key
            # may replace an earlier one, which only widens the candidate set.
            limits = constraints(machine_layout, t.guard, {})
            limits.update(constraints(machine_layout, init.guard, constants))
            rows.append((i, limits))
    require(7 <= len(rows) <= (1100 if wide else 768), "branch specialization bound")
    common = (
        set.intersection(*(set(x) for _, x in rows if x))
        if any(x for _, x in rows)
        else set()
    )
    options = []
    for key in sorted(common, key=repr):
        ranges = [r.get(key, (None, None)) for _, r in rows]
        cuts = sorted({v for lo, hi in ranges for v in (lo, hi) if v is not None})
        if len(cuts) < 2:
            continue
        cells = [[] for _ in range(len(cuts) + 1)]
        for j, (a, b) in enumerate(ranges):
            for pos in range(
                0 if a is None else bisect_left(cuts, a) + 1,
                len(cells) if b is None else bisect_left(cuts, b) + 1,
            ):
                cells[pos].append(j)
        if max(map(len, cells)) <= min(20, len(rows) // 2):
            options.append(
                (max(map(len, cells)), sum(map(len, cells)), key, cuts, cells)
            )
    require(options, "no narrow composite entry ranges")
    _, _, key, cuts, cells = min(options, key=lambda p: p[:2])
    # Multiple initial edges can admit the same outer edge. Try the outer
    # transition once and leave all its inner guards in their original order.
    buckets = tuple(tuple(dict.fromkeys(rows[j][0] for j in cell)) for cell in cells)
    return Partition(machine_layout.ids[src.path], key, tuple(cuts), buckets)


def build(machine_layout):
    try:
        return analyze(machine_layout)
    except Unsupported:
        # The parent emitter keeps the full ordered search for other sources.
        return None


def iterator(plan, receiver="machine"):
    """Open a C loop over a bucket, assigning the outer transition index to i."""
    starts = [0]
    sequence = []
    for members in plan.buckets:
        sequence.extend(members)
        starts.append(len(sequence))
    require(sequence, "no reachable entry")

    decl, first = column(starts, "range_start", "segment")
    _, end = column(starts, "range_start", "(segment+1)")
    data, value = column(sequence, "range_items", "pos")
    lines = [
        "@M@Int key = " + plan.key.c_expression(receiver) + ";",
        *locate(plan.cuts),
        decl,
        data,
        f"int pos = {first}, end = {end};",
        "for (; pos<end; ++pos) {",
        f"i = {value};",
    ]
    return "\n".join(x for x in lines if x)

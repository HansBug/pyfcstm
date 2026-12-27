"""Bounded, priority-preserving candidate lists for generated Python runtimes."""

from collections import defaultdict

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model.expr import BinaryOp, Integer, Variable

from .breakpoints import bounds, column
from .entry_intervals import Partition, build
from .entry_key import regular
from .indexed import Path, require
from .layout import Unsupported


def event_index(state):
    choices = defaultdict(list)
    for i, t in enumerate(state.transitions_from):
        if t.event is None:
            return None
        choices[t.event.path_name].append(i)
    return {event: tuple(indices) for event, indices in choices.items()}


def lookup(machine_layout, state):
    if not state.is_stoppable or len(state.transitions_from) < 12:
        return None
    events = event_index(state)
    if events:
        return ("events", events, None, None)
    if any(t.event is not None for t in state.transitions_from):
        return None
    # An exact guard masks later rules only when the destination stops here.
    # Otherwise an inner entry can still decline. Require a complete path key.
    if any(
        t.to_state is EXIT_STATE
        or state.parent is None
        or not state.parent.substates[t.to_state].is_stoppable
        for t in state.transitions_from
    ):
        return None
    simple = {}
    key = None
    for i, t in enumerate(state.transitions_from):
        g = t.guard
        if (
            not isinstance(g, BinaryOp)
            or g.op != "=="
            or not isinstance(g.x, Variable)
            or not isinstance(g.y, Integer)
            or g.x.name not in machine_layout.model.inputs
            or (key and g.x.name != key)
        ):
            break
        key = g.x.name
        simple.setdefault(g.y.value, (i,))
    else:
        return ("map", simple, key, None)
    from .dispatch_keys import python_rows

    item = python_rows(machine_layout, state)
    if item:
        return item
    from .py_limits import plan

    item = plan(machine_layout, state)
    if item:
        return item
    try:
        rows = [
            bounds(machine_layout, Path(0, -1, t.guard, (), 0))
            for t in state.transitions_from
        ]
    except Unsupported:
        # Complex guards keep their full ordered predicate tests.
        return None
    options = []
    for key in sorted(set().union(*rows)):
        if sum(key in r for r in rows) < len(rows) // 2:
            continue
        candidate = column(rows, key)
        if candidate:
            options.append((candidate[0], key, candidate[1], candidate[2]))
    if not options:
        return None
    _, key, cuts, cells = min(options)
    return ("ranges", tuple(map(tuple, cells)), key, tuple(cuts))


def hierarchy(machine_layout, state):
    if state.is_pseudo:
        from .entry_intervals import analyze

        try:
            plan = analyze(machine_layout, state)
        except Unsupported:
            # A transient row is indexed only when every candidate has a necessary key.
            return None
    else:
        plan = regular(machine_layout) or build(machine_layout)
    if plan is None or plan.source != machine_layout.ids[state.path]:
        return None
    test = (
        state.parent.substates[state.transitions_from[0].to_state]
        .init_transitions[0]
        .guard
    )
    if isinstance(plan, Partition):
        key = plan.key
        from pyfcstm.render.c_runtime import readonly_value_identifier

        matched = [
            n
            for n in machine_layout.model.inputs
            if "_get_input_" + readonly_value_identifier(n) + "(machine)" in key
        ]
        require(len(matched) == 1, "input key translation")
        expr = "self.get_input_" + matched[0] + "()"
        if key.startswith("@P@floormod_i64("):
            expr = "(" + expr + " % " + str(int(key.rsplit(", ", 1)[1][:-1])) + ")"
        arms = [i for i, group in enumerate(plan.by_arm) for _ in group]
        buckets = tuple(
            tuple(dict.fromkeys(arms[k] for k in cell)) for cell in plan.buckets
        )
        return ("computed", buckets, expr, tuple(plan.cuts))
    name = test.x.x.name if isinstance(test.x, BinaryOp) else test.x.name
    expr = f"self.get_input_{name}()"
    if isinstance(test.x, BinaryOp):
        expr = f"({expr} % {test.x.y.value})"
    return (
        "computed-map",
        {i + plan.first: (i,) for i in range(len(plan.targets))},
        expr,
        None,
    )


def statements(tables, sid, plan):
    kind, cells, name, cuts = plan
    if kind == "joint":
        from .py_limits import prepare

        return prepare(tables, sid, cells, name, cuts)
    label = f"_CANDIDATES_{sid}"
    tables.append("    " + label + " = " + repr(cells))
    if kind == "events":
        return [
            "table = self." + label,
            "keys = sorted(k for e in events for k in table.get(e, ())) if events else ()",
        ]
    expr = name if kind.startswith("computed") else f"self.get_input_{name}()"
    if cuts is None:
        return [f"keys = self.{label}.get({expr}, ())"]
    if "    import bisect as _search" not in tables:
        tables.append("    import bisect as _search")
    tables.append(f"    _CUTS_{sid} = {cuts!r}")
    return [f"keys = self.{label}[self._search.bisect_right(self._CUTS_{sid}, {expr})]"]


def ordered_prefilter(rows):
    tables = []
    pre = []
    machine_layout = rows.l
    for sid, s in enumerate(machine_layout.states):
        if not (s.is_stoppable or s.is_pseudo) or len(s.transitions_from) < 6:
            continue
        if sid in machine_layout.event_grid:
            from .py_event_grid import selector

            table, code = selector(sid, machine_layout.event_grid[sid])
            tables.append(table)
            pre.append("        if not initial and sid == %d:" % sid)
            pre.extend("            " + line for line in code)
            continue
        plan = lookup(machine_layout, s)
        if not plan and not machine_layout.plan.regions:
            plan = hierarchy(machine_layout, s)
        if not plan:
            continue
        pre.append("        if not initial and sid == %d:" % sid)
        pre.extend("            " + line for line in statements(tables, sid, plan))
        pre.append("            options = map(options.__getitem__, keys)")
    # Bind the tuple before assigning the generator, avoiding a late-bound self-reference.
    code = "\n".join(pre)
    return "\n".join(tables), code

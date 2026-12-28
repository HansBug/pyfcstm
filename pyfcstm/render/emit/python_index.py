"""Plan ordered Python candidate indices for sampled inputs and events."""

from collections import defaultdict

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model.expr import BinaryOp, Integer, Variable
from pyfcstm.render.c_kernel import iter_action_items

from .entry_key import Partition, analyze, find
from .indexed import Path, code_test, skeleton
from .intervals import bounds, column, conjunction
from .layout import Unsupported, require
from .ordered_limits import jumps, limits


def prove(machine_layout):
    if (
        not machine_layout.plan.events
        or len(machine_layout.ordered) < 32
        or any(iter_action_items(machine_layout.model))
    ):
        return {}
    try:
        _, stable, _ = skeleton(machine_layout)
        result = {}
        for sid, paths in stable.items():
            if len(paths) < 12:
                continue
            grouped = defaultdict(dict)
            key = None
            for j, (p, t) in enumerate(
                zip(paths, machine_layout.states[sid].transitions_from)
            ):
                require(
                    p.trigger >= 0 and p.guard is not None,
                    "exact event and key required",
                )
                name, value, tail = code_test(machine_layout, p)
                require(
                    tail is None and (key is None or key == name),
                    "heterogeneous selector",
                )
                key = name
                grouped[value].setdefault(t.event.path_name, j)
            result[sid] = (key, dict(grouped))
        return result
    except Unsupported:
        # Mixed event predicates need the general candidate generator.
        return {}


def selector(sid, plan):
    key, cells = plan
    label = "_EVENT_MATRIX_" + str(sid)
    # First transition ids from one source have the same order as its row positions.
    # Pairing the event id and input avoids scanning unrelated predicates.
    txt = [f"table = self.{label}.get(self.get_input_{key}())"]
    txt += [
        "best = min((table[e] for e in events if e in table), default=None) if table and events else None"
    ]
    txt.append("options = (options[best],) if best is not None else ()")
    return "    " + label + " = " + repr(cells), txt


def value(machine_layout, x):
    if isinstance(x, Variable) and x.name.isidentifier():
        if x.name in machine_layout.model.inputs:
            return f"self.get_input_{x.name}()"
        if x.name in machine_layout.model.parameters:
            return f"self.get_param_{x.name}()"
    if isinstance(x, BinaryOp) and x.op == "-":
        return f"({value(machine_layout, x.x)} - {value(machine_layout, x.y)})"
    raise Unsupported("not a sampled input or parameter")


def query(machine_layout, state):
    paths = [Path(0, -1, t.guard, (), 0) for t in state.transitions_from]
    kinds, cuts, lower = limits(machine_layout, paths)
    expressions = list(conjunction(paths[0].guard))

    def sample(g):
        result = value(machine_layout, g.x)
        if isinstance(g.y, BinaryOp):
            adjustment = g.y.y if isinstance(g.y.x, Integer) else g.y.x
            result = f"({result} - {value(machine_layout, adjustment)})"
        return result

    key = sample(expressions[0])
    n = len(paths)
    cuts = tuple(v + int(kinds[0][2] == "<=") for v in cuts)
    if not lower:
        cells = tuple((i,) for i in range(n)) + ((),)
        return "computed", cells, key, cuts
    lo = tuple(v + int(kinds[1][2] == ">") for v in lower)
    return "joint", (lo, sample(expressions[1])), key, cuts


def plan(machine_layout, state):
    try:
        return query(machine_layout, state)
    except Unsupported:
        # Heterogeneous predicates use the general interval index.
        return None


def prepare(tables, sid, cells, key, cuts):
    lo, sample = cells
    n = len(lo)
    tag = "_BOUND_" + str(sid)
    if "    import bisect as _search" not in tables:
        tables.append("    import bisect as _search")
    tables.append(f"    {tag}_CUTS = {cuts!r}")
    tables.append(f"    {tag}_MIN = {lo!r}")
    body = [
        f"    def _limit_{sid}(self):",
        f"        k=self._search.bisect_right(self.{tag}_CUTS, {key})",
        f"        if k>={n}:return ()",
        f"        value={sample}",
        f"        if value>=self.{tag}_MIN[k]:return (k,)",
    ]
    links, depth = jumps(lo)
    if depth <= 10:
        tables.append(f"    {tag}_NEXT = {tuple(links)!r}")
        body.extend(
            [
                "        while True:",
                f"            k=self.{tag}_NEXT[k]",
                f"            if k>={n}:return ()",
                f"            if value>=self.{tag}_MIN[k]:return (k,)",
            ]
        )
    elif all(a >= b for a, b in zip(lo, lo[1:])):
        tables.append(f"    {tag}_DESC = {tuple(-x for x in lo)!r}")
        body.extend(
            [
                f"        k=self._search.bisect_left(self.{tag}_DESC,-value,k+1)",
                f"        return (k,) if k<{n} else ()",
            ]
        )
    else:
        size = 1 << (n - 1).bit_length()
        tree = [2147483647] * (size * 2)
        tree[size : size + n] = lo
        for i in range(size - 1, 0, -1):
            tree[i] = min(tree[2 * i], tree[2 * i + 1])
        tables.append(f"    {tag}_TREE = {tuple(tree)!r}")
        body.extend(
            [
                f"        tree=self.{tag}_TREE",
                f"        node={size}+k",
                "        while node>1 and (node&1 or value<tree[node+1]):node>>=1",
                "        if node==1:return ()",
                "        node+=1",
                f"        while node<{size}:",
                "            node*=2",
                "            if value<tree[node]:node+=1",
                f"        return (node-{size},) if node<{size + n} else ()",
            ]
        )
    tables.append("\n".join(body))
    return [f"keys = self._limit_{sid}()"]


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


def hierarchy(machine_layout, state, ordinary_entry):
    if state.is_pseudo:
        try:
            plan = analyze(machine_layout, state)
        except Unsupported:
            # A transient row is indexed only when every candidate has a necessary key.
            return None
    else:
        plan = ordinary_entry
    if plan is None or plan.source != machine_layout.ids[state.path]:
        return None
    expr = plan.key.python_expression()
    if isinstance(plan, Partition):
        return ("computed", plan.buckets, expr, plan.cuts)
    return (
        "computed-map",
        {i + plan.first: (i,) for i in range(plan.count)},
        expr,
        None,
    )


def statements(tables, sid, plan):
    kind, cells, name, cuts = plan
    if kind == "joint":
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
    ordinary_entry = None
    entry_checked = False
    for sid, s in enumerate(machine_layout.states):
        if not (s.is_stoppable or s.is_pseudo) or len(s.transitions_from) < 6:
            continue
        if sid in machine_layout.event_grid:
            table, code = selector(sid, machine_layout.event_grid[sid])
            tables.append(table)
            pre.append("        if not initial and sid == %d:" % sid)
            pre.extend("            " + line for line in code)
            continue
        plan = lookup(machine_layout, s)
        if not plan and not machine_layout.plan.regions:
            # find() searches the whole machine for a unique ordinary source.
            # Its failure applies to every such source. A pseudo state has a
            # separate proof that depends on its own outgoing transitions.
            if not s.is_pseudo and not entry_checked:
                ordinary_entry = find(machine_layout)
                entry_checked = True
            plan = hierarchy(machine_layout, s, ordinary_entry)
        if not plan:
            continue
        pre.append("        if not initial and sid == %d:" % sid)
        pre.extend("            " + line for line in statements(tables, sid, plan))
        pre.append("            options = map(options.__getitem__, keys)")
    # Bind the tuple before assigning the generator, avoiding a late-bound self-reference.
    code = "\n".join(pre)
    return "\n".join(tables), code

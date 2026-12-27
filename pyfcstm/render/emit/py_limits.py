"""Compile two monotone, parameter-relative tests into a priority query."""

from pyfcstm.model.expr import BinaryOp, Integer, Variable

from .indexed import Path
from .layout import Unsupported
from .ordered_limits import jumps, limits
from .ranges import conjunction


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

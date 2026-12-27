"""Describe the exact model-specific tables used by the reference C emitter."""

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.render import c_kernel as kernel
from pyfcstm.utils import to_c_public_identifier, to_c_public_macro_identifier


class Unsupported(ValueError):
    """An optimization precondition could not be established."""


def replace_one(s, old, new):
    if s.count(old) != 1:
        raise AssertionError(("unexpected code shape", old[:120], s.count(old)))
    return s.replace(old, new, 1)


class Layout:
    def __init__(self, model):
        # A data table can trade flash for a faster lookup. The Python
        # selector uses the narrower topology proof for its hook paths.
        self.plain_columns = False
        self.native_proof = True
        self.model = model
        self.cls = to_c_public_identifier(model.root_state.name, "Machine")
        self.macro = to_c_public_macro_identifier(model.root_state.name, "_MACHINE")
        self.plan = kernel._Plan(model)
        self.values = kernel._fill_values(self.plan, self.cls, self.macro)
        self.states = self.plan.states
        self.root = self.states[0]
        self.ids = self.plan.state_index
        self.ordered = []
        self.tids = {}
        self.aspects = any(
            list(s.list_on_during_aspects(aspect=kind))
            for s in [*self.states, *self.plan.regions]
            for kind in ("before", "after")
        )
        for s in [*self.states, *self.plan.regions]:
            groups = [(True, s.init_transitions)]
            if s.path in self.ids:
                groups.append((False, s.transitions_from))
            for init, group in groups:
                for i, t in enumerate(group):
                    target = "[*]" if t.to_state is EXIT_STATE else str(t.to_state)
                    label = f"{'.'.join(s.path)}::{i}::{t.from_state}->{target}"
                    self.tids[label] = len(self.ordered)
                    self.ordered.append((s, init, t))
        self.acyclic, self.max_work = self.bound_transient_search()
        self.within_limits = (
            self.acyclic
            and self.plan.main_depth <= 64
            and len(self.states) <= 4096
            and self.max_work + 5 <= self.plan.arena_capacity
            and self.max_work + 5 < 1000
        )

    def fill(self, text):
        return kernel._fill(text, self.values)

    def bound_transient_search(self):
        """Conservative upper bound. Stop at a stable leaf, distinguish enter and exit."""
        if self.plan.regions or len(self.states) > 4096:
            return False, 1001
        edges = {}
        for s, init, t in self.ordered:
            node = (s.path, init)
            dest = None
            if t.to_state is EXIT_STATE:
                if s.parent is not None and s.parent is not self.root:
                    dest = (s.parent.path, False)
            else:
                owner = s if init else s.parent
                if owner is None:
                    return False, 1001
                out = owner.substates[t.to_state]
                if not out.is_stoppable:
                    dest = (out.path, not out.is_leaf_state)
            edges.setdefault(node, []).append(dest)
        cost = {}
        visiting = set()

        def visit(node):
            if node is None:
                return 1
            if node in visiting or len(visiting) > 160:
                raise Unsupported("transient cycle")
            if node in cost:
                return cost[node]
            visiting.add(node)
            # A pseudo-state has both an after-entry and an active position.
            size = 2 + sum(visit(child) for child in edges.get(node, ()))
            visiting.remove(node)
            cost[node] = min(size, 10**9)
            return cost[node]

        try:
            # Only one root candidate is explored at a time; siblings below it can coexist.
            most = max((visit(d) for v in edges.values() for d in v), default=1)
        except Unsupported:
            # visit() found a back-edge: retain the original loop detector.
            return False, 1001
        return True, most

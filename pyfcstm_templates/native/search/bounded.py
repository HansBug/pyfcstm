"""Plan and emit checkpoints for bounded sequential and parallel trials."""

from dataclasses import dataclass
from typing import Optional, Tuple

from pyfcstm.dsl import EXIT_STATE
from pyfcstm.model.model import IfBlock, Operation
from pyfcstm.render.c_kernel import _resolve, iter_action_items
from pyfcstm.render.c_kernel_engine import _bounded_helpers, _scoped_actions
from pyfcstm.utils import to_c_identifier

from ...analysis.classify import can_raise, region_owner
from ...analysis.entry_key import Index, Partition, find
from ...analysis.layout import Unsupported
from ..columns.arrays import table_integer
from ..lookup.intervals import iterator
from ..requirements import Requirements
from .transaction import region_function, stable_function


def access_sets(machine_layout):
    """Collect persistent accesses, including conditional writes and referenced actions.

    A trial can commit after skipping an assignment. Its initial copy must
    include even write-only fields so the untaken branch retains their values.
    Inputs, parameters and block-local temporaries have separate lifetimes.
    """
    reads = set()
    writes = set()
    variables = machine_layout.model.persistent_variables

    def read(expr):
        if expr is not None:
            reads.update(var.name for var in expr.list_variables())

    def block(statements):
        for op in statements:
            if isinstance(op, Operation):
                writes.add(op.var_name)
                read(op.expr)
            elif isinstance(op, IfBlock):
                for branch in op.branches:
                    read(branch.condition)
                    block(branch.statements)
            else:
                raise Unsupported("unknown assignment in checkpoint")

    for _, _, item in iter_action_items(machine_layout.model):
        action = _resolve(item)
        if not action.is_abstract:
            block(action.operations)
    for _, _, transition in machine_layout.ordered:
        read(transition.guard)
        block(transition.effects)

    def fields(names):
        return tuple(
            sorted(to_c_identifier(name) for name in names if name in variables)
        )

    return fields(reads | writes), fields(writes)


@dataclass(frozen=True)
class TrialPlan:
    """A single-path search can copy fewer fields and replay only accepted hooks.

    Empty field lists select whole-context copies. A positive history size
    records a bounded list of transitions with callbacks suppressed. In that
    case the live execution of the list performs the commit itself.
    """

    saved: Tuple[str, ...] = ()
    written: Tuple[str, ...] = ()
    history: int = 0


def plan_trial(machine_layout, slots, polling):
    """Only a single silent continuation permits selective checkpointing."""
    if slots != 1 or polling:
        if machine_layout.plan.hooks:
            raise Unsupported("nonlinear callback replay")
        return TrialPlan()
    history = 0
    if machine_layout.plan.hooks:
        history = machine_layout.max_work + 2
        if history > 32:
            raise Unsupported("large hook history")
    count = len(machine_layout.plan.var_names)
    if count >= 16 and not machine_layout.aspects:
        copied, stored = access_sets(machine_layout)
        if len(copied) <= 32 and len(copied) * 3 <= count:
            common = ("main", "ended")
            return TrialPlan(
                common + tuple("vars." + key for key in copied),
                common + tuple("vars." + key for key in stored),
                history,
            )
    return TrialPlan(history=history)


def helpers(machine_layout, stages, predicate, *, aspects=None):
    """Select only the helper functions required by a bounded traversal."""
    if not stages:
        return _bounded_helpers(None, False)
    if aspects is None:
        aspects = (
            _scoped_actions()
            if machine_layout.aspects
            else machine_layout.sections.probes.no_aspects(machine_layout.values)
            + "\n\n"
        )
    return _bounded_helpers(aspects, predicate)


def peak_slots(machine_layout, eager):
    edges = {}
    possible = []
    for s, initial, t in machine_layout.ordered:
        if s is machine_layout.root and not initial and not s.is_stoppable:
            continue
        owner = s if initial else s.parent
        target = None
        if t.to_state is EXIT_STATE:
            if s.parent is not None and s.parent is not machine_layout.root:
                target = (s.parent.path, False)
        else:
            dst = owner.substates[t.to_state]
            if dst.is_stoppable:
                edges.setdefault((s.path, initial), []).append(None)
                continue
            target = (dst.path, not dst.is_leaf_state)
        possible.append(target)
        edges.setdefault((s.path, initial), []).append(target)
    sizes = {None: 0}

    def visit(key):
        if key not in sizes:
            group = edges.get(key, [])
            added = (len(group) if eager else 1) if len(group) > 1 else 0
            sizes[key] = added + max(map(visit, group), default=0)
        return sizes[key]

    return max((1 + visit(node) for node in possible), default=0)


@dataclass(frozen=True)
class Walk:
    """A bounded sequential search with ordered checks and optional live replay."""

    root: int
    slots: int
    trial: TrialPlan
    eager: bool
    fallible: bool
    snapshot: bool
    aspects: bool
    hooks: bool
    stable: str
    index: Optional[Index]
    partition: Optional[Partition]
    access: str

    @property
    def last(self):
        return self.index.first + self.index.count - 1

    @property
    def word(self):
        return table_integer((self.index.first, self.last))


def dynamic(machine_layout, poll, ranking, budget):
    """Emit a bounded traversal or decline a proof that cannot preserve observations."""
    owner = region_owner(machine_layout)
    if owner is None and not machine_layout.within_limits:
        raise Unsupported("graph budget")
    fallible = can_raise(machine_layout)
    if owner is not None:
        if fallible or (poll and machine_layout.plan.events):
            raise Unsupported("observable group probe")
        code = (
            helpers(machine_layout, True, True)
            + region_function(machine_layout, owner)
            + """\nstatic int @P@run_cycle(@T@Priv *m)
{
    if (@P@flat_group(m) != @MM@_K_O_STABLE) return 0;
    m->started = 1;
    return 1;
}"""
        )
        return machine_layout.fill(code), Requirements(transition_rows=True), None
    polling = bool(poll and machine_layout.plan.events)
    eager = fallible or polling
    slots = peak_slots(machine_layout, eager)
    if slots > machine_layout.plan.arena_capacity:
        raise Unsupported("worklist bound")
    root_writes = any(
        s is machine_layout.root and group == "enter"
        for s, group, item in iter_action_items(machine_layout.model)
    )
    if machine_layout.plan.hooks and (fallible or root_writes):
        raise Unsupported("hooks need silent pass")
    snapshot = fallible or root_writes
    code = helpers(
        machine_layout, True, True
    ) + machine_layout.sections.probes.candidates(machine_layout.values)
    trial = plan_trial(machine_layout, slots, polling) if slots else TrialPlan()
    key = find(machine_layout) if slots else None
    index = key if isinstance(key, Index) else None
    partition = key if isinstance(key, Partition) else None
    stable = access = ""
    if index:
        access = index.key.c_expression("@P@pub(m)")
    elif partition:
        access = iterator(partition, "@P@pub(m)")
    else:
        stable, needs_trial = stable_function(machine_layout, ranking, budget)
        assert not (stable and needs_trial and not slots)
    walk = Walk(
        root=machine_layout.ids[machine_layout.root.path],
        slots=slots,
        trial=trial,
        eager=eager,
        fallible=fallible,
        snapshot=snapshot,
        aspects=machine_layout.aspects,
        hooks=bool(machine_layout.plan.hooks),
        stable=machine_layout.fill(stable or ""),
        index=index,
        partition=partition,
        access=machine_layout.fill(access),
    )
    facts = Requirements(slots=slots, snapshot=snapshot, transition_rows=True)
    return machine_layout.fill(code), facts, walk

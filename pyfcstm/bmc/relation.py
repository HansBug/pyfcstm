"""Build solver-level BMC core trace relations.

This module lowers the solver-independent BMC preparation and macro-step
handoff objects into the first SMT formula layer.  The public entry point
:func:`build_bmc_core_formula` consumes a
:class:`pyfcstm.bmc.engine.BmcPreparedContext`, allocates bounded frame / step
symbols, expands macro-step cases, and constructs the core formula
``Core_N = D_N ∧ I_0 ∧ T_N ∧ ENV_N``.

The relation builder deliberately stops before property compilation.  It does
not decide whether a query is reachable, forbidden, covered, or healthy; later
layers can add objective predicates, witness decoding, and optional health or
runtime-error observations on top of the returned core formula.  Semantic
no-progress observations that are part of the core transition relation are
exposed directly as ``Delta_i`` and ``Gamma_i`` symbols.

Public concepts:

* :class:`BmcTraceSymbols` - Z3 symbols for frames, event inputs, and case
  selectors.
* :class:`BmcCaseRelation` - One lowered macro-step case implication.
* :class:`BmcStepRelation` - All case implications for one symbolic step.
* :class:`BmcCoreFormula` - The complete ``D_N`` / ``I_0`` / ``T_N`` /
  ``ENV_N`` bundle.

Example::

    >>> from pyfcstm.bmc import BmcEngine, build_bmc_core_formula
    >>> from pyfcstm.model import load_state_machine_from_text
    >>> model = load_state_machine_from_text('state Root;')
    >>> context = BmcEngine(model).prepare('check reach <= 1: terminated();')
    >>> core = build_bmc_core_formula(context)
    >>> core.to_canonical()['node']
    'bmc_core_formula'
"""

from __future__ import annotations

import functools
import hashlib
import math
import re
from dataclasses import dataclass, field, replace
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Mapping,
    Optional,
    Sequence,
    Set,
    Tuple,
    Union,
)

import z3

from .ast import (
    Active,
    BmcCondExpr,
    BmcNumExpr,
    BoolLiteral,
    CallCount,
    Called,
    Case,
    CondBinaryOp,
    CondConditionalOp,
    CondUnaryOp,
    Cycle,
    Event,
    FloatLiteral,
    FrameVar,
    IntLiteral,
    MathConst,
    NameRef,
    NumBinaryOp,
    NumConditionalOp,
    NumUnaryOp,
    NumericComparison,
    Terminated,
    UFuncCall,
)
from .slicing import ConeSlice, build_cone_slice, slice_operations
from .binding import BoundAssumption
from .domain import (
    STATE_INIT_ID,
    STATE_TERMINATE_ID,
    BmcDomain,
    ModelStateIndex,
    model_state_index,
)
from .engine import BmcPreparedContext
from .errors import BmcBuildError, UnsupportedBmcQuery
from .region_pattern import active_over, parse_active_pattern, pattern_predicate
from .expand import expand_macro_step_cases
from .macro import (
    ActionBlock,
    BoolTemplate,
    CycleCase,
    GuardRequirement,
    MacroStepFormal,
)
from .query import EventCardinalityAssumption, FrameAssumption
from .source import (
    entry_source,
    init_source,
    source_from_initial_spec,
    stable_leaf_source,
    terminated_source,
)
from .provenance import BmcTrackedConstraint
from .step_template import (
    StepTemplate,
    StepTemplateUnsupported,
    first_difference,
    must_check_step,
    register_rebuilt,
    register_shared,
    step_instantiation_mode,
)
from pyfcstm.dsl.role import VariableRole
from pyfcstm.model import Expr
from pyfcstm.semantics import ir
from pyfcstm.semantics.symbolic import (
    power_warning_count,
    SymbolicFailure,
    SymbolicInterpretation,
    SymbolicSession,
    translate,
)
from pyfcstm.solver.domain import DomainConstraint, DomainSource, translate_expr_domain
from pyfcstm.solver.logical import answer_memo
from pyfcstm.solver.operation import execute_operations_domain
from pyfcstm.solver.term import (
    and_terms,
    eq_term,
    implies_term,
    int_term,
    is_int_term,
    not_term,
    or_terms,
)

_CanonicalDict = Dict[str, Any]
_Z3Expr = Union[z3.ArithRef, z3.BoolRef]
_CallCountLowerer = Callable[[CallCount, int, Optional[int]], _Z3Expr]
_EVENT_ATOM_PREFIX = "event:"
_GUARD_ATOM_PREFIX = "guard:"
_ACCEPTED_ATOM_PREFIX = "accepted:"
_REGION_ATOM_PREFIX = "region:"
_ISSUE_URL = "https://github.com/HansBug/pyfcstm/issues"


@dataclass(frozen=True)
class _RelationFrameDomain:
    frame0_state_ids: Tuple[int, ...]
    recurrence_state_ids: Tuple[int, ...]


@dataclass(frozen=True)
class BmcAbstractCallRecord:
    """Lowered abstract-call occurrence with call-time symbolic snapshot.

    :param ordinal: Zero-based call order within the lowered case.
    :type ordinal: int
    :param action_name: Resolved abstract action name.
    :type action_name: str
    :param stage: Coarse public call stage, one of ``enter``, ``during``, or
        ``exit``.  Transition effects are intentionally grouped under
        ``during`` at this coarse layer; use ``role`` for exact runtime-role
        filtering.
    :type stage: str
    :param role: Runtime role that produced the call.
    :type role: str
    :param state_path: Host state path passed to the handler context.
    :type state_path: str
    :param active_leaf_path: Runtime state path where the call executed:
        the innermost non-pseudo leaf on the frontier stack when one is
        active, otherwise the host state path.
    :type active_leaf_path: str
    :param named_ref: Path of the named ``ref`` action at the callsite;
        an anonymous callsite reports ``None`` even when the ``ref``
        chain passes through a named action. Defaults to ``None``.
    :type named_ref: str, optional
    :param snapshot: Mapping from persistent variable names to call-time Z3
        expressions.
    :type snapshot: Mapping[str, z3.ArithRef]
    :param scope_path: Path of the state or region that declares the action, only
        for a model with regions; the handler of an aspect reports the deepest
        state that aspect wraps, which depends on what runs at that moment, so
        a witness needs the scope to work it out.  Defaults to ``None`` and is
        then left out of the canonical form.
    :type scope_path: str, optional
    :param stack_states: Paths of the states on the stack of the unit that made
        the call, outermost first, only for a model with regions; defaults to
        ``None`` and is then left out of the canonical form.
    :type stack_states: Tuple[str, ...], optional

    Example::

        >>> import z3
        >>> BmcAbstractCallRecord(0, 'A', 'during', 'leaf_during', 'Root', 'Root', None, {'x': z3.Int('x')}).to_canonical()['action_name']
        'A'
    """

    ordinal: int
    action_name: str
    stage: str
    role: str
    state_path: str
    active_leaf_path: str
    named_ref: Optional[str]
    snapshot: Mapping[str, z3.ArithRef]
    scope_path: Optional[str] = None
    stack_states: Optional[Tuple[str, ...]] = None

    def __post_init__(self) -> None:
        if isinstance(self.ordinal, bool) or not isinstance(self.ordinal, int):
            raise BmcBuildError("call record ordinal must be an integer.")
        if self.ordinal < 0:
            raise BmcBuildError("call record ordinal must be non-negative.")
        for field_name in (
            "action_name",
            "stage",
            "role",
            "state_path",
            "active_leaf_path",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value:
                raise BmcBuildError("%s must be a non-empty string." % field_name)
        if self.named_ref is not None and (
            not isinstance(self.named_ref, str) or not self.named_ref
        ):
            raise BmcBuildError("named_ref must be None or a non-empty string.")
        snapshot = dict(self.snapshot)
        if not all(isinstance(name, str) and name for name in snapshot):
            raise BmcBuildError("call snapshot keys must be non-empty strings.")
        if not all(z3.is_arith(value) for value in snapshot.values()):
            raise BmcBuildError(
                "call snapshot values must be arithmetic Z3 expressions."
            )
        object.__setattr__(self, "snapshot", snapshot)
        if self.scope_path is not None and (
            not isinstance(self.scope_path, str) or not self.scope_path
        ):
            raise BmcBuildError("scope_path must be None or a non-empty string.")
        if self.stack_states is not None:
            object.__setattr__(self, "stack_states", tuple(self.stack_states))

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable call-record summary.

        ``scope_path`` and ``stack_states`` appear only when they are set, so
        the record of a model without regions keeps its earlier shape.

        :return: Canonical call record.
        :rtype: Dict[str, object]

        Example::

            >>> import z3
            >>> record = BmcAbstractCallRecord(0, 'A', 'during', 'leaf_during', 'Root', 'Root', None, {'x': z3.Int('x')})
            >>> sorted(record.to_canonical())[:3]
            ['action_name', 'active_leaf_path', 'named_ref']
            >>> 'scope_path' in record.to_canonical()
            False
        """
        canonical = {
            "node": "bmc_abstract_call_record",
            "ordinal": self.ordinal,
            "action_name": self.action_name,
            "stage": self.stage,
            "role": self.role,
            "state_path": self.state_path,
            "active_leaf_path": self.active_leaf_path,
            "named_ref": self.named_ref,
            "snapshot": {
                name: _z3_text(expr) for name, expr in sorted(self.snapshot.items())
            },
        }
        if self.scope_path is not None:
            canonical["scope_path"] = self.scope_path
        if self.stack_states is not None:
            canonical["stack_states"] = list(self.stack_states)
        return canonical


def _internal_bmc_error(detail: str) -> BmcBuildError:
    return BmcBuildError(
        "internal BMC bug: %s This indicates that pyfcstm's BMC relation "
        "builder received an inconsistent internal object or missed a required "
        "precondition; please report this with the FCSTM input, .fbmcq query, "
        "and traceback at %s." % (detail, _ISSUE_URL)
    )


def _require_context(context: object) -> BmcPreparedContext:
    if not isinstance(context, BmcPreparedContext):
        raise BmcBuildError("context must be BmcPreparedContext.")
    if context.domain.model is not context.model:
        raise BmcBuildError(
            "context.domain must be built from context.model for relation building."
        )
    return context


def _z3_text(expr: z3.ExprRef) -> str:
    return str(expr)


def _canonical_metadata(value: object) -> object:
    """Convert tracked metadata into JSON-compatible values."""
    if isinstance(value, Mapping):
        return {str(key): _canonical_metadata(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_canonical_metadata(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)  # pragma: no cover - validated refs are JSON-compatible.


def _tracked_group_to_canonical(group: BmcTrackedConstraint) -> _CanonicalDict:
    """Return the stable JSON representation of one tracked group."""
    return {
        "stable_id": group.stable_id,
        "stage": group.stage,
        "category": group.category,
        "expressions": [_z3_text(expression) for expression in group.expressions],
        "source_ref": group.source_ref.to_canonical(),
        "refs": _canonical_metadata(group.refs),
    }


def _and(items: Iterable[z3.ExprRef]) -> z3.BoolRef:
    values = tuple(items)
    if not values:
        return z3.BoolVal(True)
    if len(values) == 1:
        return values[0]
    return and_terms(values)


def _or(items: Iterable[z3.ExprRef]) -> z3.BoolRef:
    values = tuple(items)
    if not values:  # pragma: no cover - relation callers pass non-empty domains.
        return z3.BoolVal(False)
    if len(values) == 1:  # pragma: no cover - current state domains include sentinels.
        return values[0]
    return or_terms(values)


def _state_in(symbol: z3.ArithRef, state_ids: Sequence[int]) -> z3.BoolRef:
    ids = tuple(state_ids)
    if not ids:  # pragma: no cover - BmcDomain validates allowed state sets.
        raise _internal_bmc_error("state domain set is empty while building D_N.")
    return _or(eq_term(symbol, int_term(state_id)) for state_id in ids)


def _safe_symbol_fragment(value: str) -> str:
    body = re.sub(r"[^0-9A-Za-z_]+", "_", value).strip("_") or "item"
    # The whole digest, not a prefix of it.  The body is truncated and has its
    # unsafe characters replaced, so the digest is the only thing distinguishing
    # two names that survive into the same body -- and at forty bits a colliding
    # pair is easy to write down.  Two variables sharing one symbol makes the
    # relation state something the model does not: independent assumptions on
    # each are reported as a conflict, so a satisfiable scenario comes back
    # infeasible.
    digest = hashlib.sha1(value.encode("utf-8")).hexdigest()
    return "%s_%s" % (body[:80], digest)


def _formula_from_groups(
    groups: Sequence[BmcTrackedConstraint],
) -> z3.BoolRef:
    """Rebuild one aggregate formula from ordered source groups.

    Each source group represents one domain-level fact and may contain more
    than one Boolean expression. Flattening groups in registration order
    preserves the relation builder's existing S-expression shape while making
    the tracked partition the source of the aggregate formula.

    :param groups: Ordered source groups for one formula component.
    :type groups: Sequence[pyfcstm.bmc.provenance.BmcTrackedConstraint]
    :return: Conjunction of all group expressions.
    :rtype: z3.BoolRef

    Example::

        >>> import z3
        >>> from pyfcstm.bmc.provenance import BmcSourceRef, BmcTrackedConstraint
        >>> group = BmcTrackedConstraint(
        ...     "x", "kernel", "domain.frame_state", (z3.Bool("x"),),
        ...     BmcSourceRef("generated", None, None),
        ... )
        >>> str(_formula_from_groups((group,)))
        'x'
    """
    return _and(expression for group in groups for expression in group.expressions)


def _definedness_refs(item: DomainConstraint, **refs: Any) -> Dict[str, Any]:
    """Attach the guarded operation to a definedness group's published refs.

    The domain condition alone cannot say which operation produced it: a divisor
    check and a non-negativity check both compare one operand against zero.  The
    lowering records the operation on the constraint's source, and this carries it
    through so an explanation names the real operation rather than guessing one.
    A constraint whose source did not record an operation contributes no key, so a
    consumer sees its absence instead of a default that might be wrong.

    :param item: The lowered definedness constraint.
    :type item: pyfcstm.solver.domain.DomainConstraint
    :param refs: Builder metadata already known for this group.
    :return: The published refs mapping for the group.
    :rtype: Dict[str, Any]

    Example::

        >>> import z3
        >>> from pyfcstm.solver.domain import DomainConstraint, DomainSource
        >>> item = DomainConstraint(
        ...     z3.Int("d") != 0, DomainSource(label="assumption", operation="division")
        ... )
        >>> _definedness_refs(item, frame=0)["operation"]
        'division'
        >>> "operation" in _definedness_refs(DomainConstraint(z3.BoolVal(True)), frame=0)
        False
    """
    published = dict(refs)
    operation = None if item.source is None else item.source.operation
    if operation is not None:
        published["operation"] = operation
    return published


def _append_tracked_group(
    groups: List[BmcTrackedConstraint],
    *,
    stable_id: str,
    stage: str,
    category: str,
    expressions: Iterable[z3.ExprRef],
    source_ref,
    refs: Optional[Mapping[str, object]] = None,
) -> None:
    """Register one non-empty source group at its formula creation site.

    The relation layer owns the Z3-specific validation while the provenance
    module remains solver-independent.  Keeping registration adjacent to the
    original conjunct construction prevents a later AST walk from guessing
    which generated expression came from which domain fact.

    :param groups: Mutable target group list.
    :type groups: List[BmcTrackedConstraint]
    :param stable_id: Deterministic group identifier.
    :type stable_id: str
    :param stage: Formula stage.
    :type stage: str
    :param category: Domain group category.
    :type category: str
    :param expressions: Boolean Z3 expressions for the group.
    :type expressions: Iterable[z3.ExprRef]
    :param source_ref: BMC source reference.
    :type source_ref: pyfcstm.bmc.provenance.BmcSourceRef
    :param refs: Stable frame/step/case metadata, defaults to ``None``.
    :type refs: Optional[Mapping[str, object]], optional
    :return: ``None``.
    :rtype: None
    :raises pyfcstm.bmc.errors.BmcBuildError: If an expression is not Boolean.

    Example::

        >>> import z3
        >>> from pyfcstm.bmc.provenance import BmcSourceRef
        >>> groups = []
        >>> _append_tracked_group(
        ...     groups, stable_id="x", stage="kernel", category="domain.frame_state",
        ...     expressions=(z3.BoolVal(True),),
        ...     source_ref=BmcSourceRef("generated", None, None),
        ... )
        >>> groups[0].stable_id
        'x'
    """
    values = tuple(expressions)
    if not values:
        raise BmcBuildError("tracked group expressions must be non-empty.")
    if not all(z3.is_bool(value) for value in values):
        raise BmcBuildError("tracked group expressions must be Boolean.")
    groups.append(
        BmcTrackedConstraint(
            stable_id=stable_id,
            stage=stage,
            category=category,
            expressions=values,
            source_ref=source_ref,
            refs=refs or {},
        )
    )


def _case_transition_labels(case: CycleCase) -> Tuple[str, ...]:
    """Return distinct model-transition labels recorded by one macro case."""
    labels = {
        item.transition_label
        for item in case.guard_requirements
        if item.transition_label is not None
    }
    labels.update(
        item.transition_label
        for item in case.action_blocks
        if item.transition_label is not None
    )
    return tuple(sorted(labels))


def _model_index(context: BmcPreparedContext) -> Optional[ModelStateIndex]:
    """Return the state index of the context's model, when its domain has it."""
    if context.domain.model is context.model:
        return model_state_index(context.domain)
    return None  # pragma: no cover - a prepared context shares its domain's model.


def _model_state_by_path(context: BmcPreparedContext, path: str):
    index = _model_index(context)
    if index is not None:
        return index.states_by_path.get(path)
    return next(  # pragma: no cover - a prepared context shares its domain's model.
        (
            state
            for state in context.model.walk_states()
            if ".".join(state.path) == path
        ),
        None,
    )


def _transitions_from(context: BmcPreparedContext, state) -> Sequence[Any]:
    index = _model_index(context)
    if index is not None:
        return index.transitions_from(state)
    return state.transitions_from  # pragma: no cover - see _model_index.


def _state_path_prefixes(path: str) -> Tuple[str, ...]:
    """Return model-state prefixes from the nearest owner to the root."""
    if not path or path.startswith("__"):
        return ()
    parts = tuple(path.split("."))
    return tuple(".".join(parts[:index]) for index in range(len(parts), 0, -1))


def _transition_target_path(owner, transition, *, initial: bool) -> Optional[str]:
    """Return the public target path represented by one model transition."""
    target = str(transition.to_state)
    if target == "EXIT_STATE" or not isinstance(transition.to_state, str):
        return None
    if initial:
        return ".".join(tuple(owner.path) + (target,))
    parent = owner.parent
    if parent is None:
        return None
    return ".".join(tuple(parent.path) + (target,))


def _case_target_matches_transition_target(
    case_target_path: str, transition_target_path: str
) -> bool:
    """Return whether a macro target is the transition target or its leaf."""
    return case_target_path == transition_target_path or case_target_path.startswith(
        transition_target_path + "."
    )


def _transition_candidates(
    context: BmcPreparedContext,
    case: CycleCase,
    event_paths: Optional[Set[str]] = None,
) -> Tuple[Any, ...]:
    """Find model transitions matching a case's public source and target."""
    candidates = []
    if case.kind == "initial":
        target_path = case.target_state_path
        for owner in context.model.walk_states():
            for transition in owner.init_transitions:
                candidate_path = _transition_target_path(
                    owner, transition, initial=True
                )
                if candidate_path is None:
                    continue
                if target_path == candidate_path or target_path.startswith(
                    candidate_path + "."
                ):
                    candidates.append(transition)
        return tuple(candidates)
    if case.kind != "transition":
        return ()

    # The owners are the source state and its ancestors.  A model walk meets
    # them root first, which is the order kept here.
    for owner_path in reversed(_state_path_prefixes(case.source_state_path)):
        owner = _model_state_by_path(context, owner_path)
        if owner is None:  # pragma: no cover - the owners of a case are states of its model.
            continue
        for transition in _transitions_from(context, owner):
            if str(transition.from_state) != owner.name:
                continue
            if event_paths is not None:
                if event_paths and (
                    transition.event is None
                    or transition.event.path_name not in event_paths
                ):
                    continue
                if not event_paths and transition.event is not None:
                    continue
            target_path = _transition_target_path(owner, transition, initial=False)
            if (
                target_path is not None
                and _case_target_matches_transition_target(
                    case.target_state_path, target_path
                )
            ) or (target_path is None and case.target_state_id == STATE_TERMINATE_ID):
                candidates.append(transition)
    return tuple(candidates)


def _case_trigger_event_paths(case: CycleCase) -> Tuple[str, ...]:
    """Return trigger-event paths in the order consumed by one case."""
    if case.consumed_events:
        return tuple(case.consumed_events)
    return tuple(
        item.path
        for item in case.used_events
        if item.polarity == "positive" and item.reason == "trigger"
    )


def _unique_event_transition(context: BmcPreparedContext, case: CycleCase):
    """Return an event-only model transition when the source is unambiguous."""
    if case.kind != "transition":
        return None
    event_paths = set(_case_trigger_event_paths(case))
    if len(event_paths) != 1:
        return None
    matches = _transition_candidates(context, case, event_paths)
    return matches[0] if len(matches) == 1 else None


def _unique_case_transition(context: BmcPreparedContext, case: CycleCase):
    """Return a uniquely source/target-matched plain or initial transition."""
    if case.kind == "transition" and _case_trigger_event_paths(case):
        return None
    candidates = _transition_candidates(context, case, event_paths=set())
    if len(candidates) != 1:
        return None
    return candidates[0]


def _unique_combo_transition(context: BmcPreparedContext, case: CycleCase):
    """Return the first edge of one uniquely matched combo-transition chain."""
    event_paths = _case_trigger_event_paths(case)
    if case.kind != "transition" or not event_paths:
        return None

    routes = [(case.source_state_path, (), None, 0)]
    matches = []
    visited = set()
    while routes:
        current_path, chain, origin_id, event_index = routes.pop()
        visit_key = (current_path, origin_id, event_index, len(chain))
        if visit_key in visited:
            continue
        visited.add(visit_key)
        if event_index == len(event_paths) and _case_target_matches_transition_target(
            case.target_state_path, current_path
        ):
            if chain:
                matches.append(chain)
            continue

        owner = _model_state_by_path(context, current_path)
        if owner is None:
            continue
        for transition in _transitions_from(context, owner):
            origin_refs = tuple(getattr(transition, "combo_origin_refs", ()))
            if not origin_refs:
                continue
            origin_ids = {item.origin_id for item in origin_refs}
            spans = {item.transition_span for item in origin_refs}
            if len(origin_ids) != 1 or len(spans) != 1:
                continue
            candidate_origin_id = next(iter(origin_ids))
            if origin_id is not None and candidate_origin_id != origin_id:
                continue
            target_path = _transition_target_path(owner, transition, initial=False)
            if target_path is None:
                continue

            if transition.event is None:
                routes.append(
                    (
                        target_path,
                        chain + (transition,),
                        candidate_origin_id,
                        event_index,
                    )
                )
                continue
            if event_index == len(event_paths):
                continue
            if transition.event.path_name != event_paths[event_index]:
                continue
            routes.append(
                (
                    target_path,
                    chain + (transition,),
                    candidate_origin_id,
                    event_index + 1,
                )
            )

    # The case can contain multiple generated routes when several authored
    # combos share the same event sequence and target; only an unambiguous
    # route may claim one source span.
    if len(matches) != 1:
        return None
    return matches[0][0]


def _case_source_reference(
    context: BmcPreparedContext,
    case: CycleCase,
    generated_ref,
) -> Tuple[Any, Tuple[str, ...], Optional[str]]:
    """Resolve a uniquely transition-backed case to its model source span.

    Macro cases may combine several micro-transitions or contain only synthetic
    fallback control.  Such cases deliberately retain the generated reference;
    provenance must never pretend that one source span explains a composite or
    synthetic formula.
    """
    labels = _case_transition_labels(case)
    if not labels:
        transition = _unique_event_transition(context, case)
        inference = "unique_event" if transition is not None else None
        if transition is None:
            transition = _unique_case_transition(context, case)
            if transition is not None:
                inference = (
                    "unique_initial" if case.kind == "initial" else "unique_transition"
                )
        if transition is None:
            transition = _unique_combo_transition(context, case)
            if transition is not None:
                inference = "unique_combo"
        if transition is not None:
            reference = context._source_registry.model_reference(transition)
            if reference.path is not None or reference.span is not None:
                return reference, labels, inference
        return generated_ref, labels, None
    if len(labels) != 1:
        transition = _unique_combo_transition(context, case)
        if transition is not None:
            reference = context._source_registry.model_reference(transition)
            if reference.path is not None or reference.span is not None:
                return reference, labels, "unique_combo"
        return generated_ref, labels, None

    # Every shape check below falls back to the generated reference, and none of
    # them is reachable from authored input: the labels handed to this function
    # come from the encoder that built them, so their shape is the encoder's own.
    # They are kept as stated defensive code -- a future label format would
    # degrade to a generated reference instead of mis-attributing a source span.
    parts = labels[0].rsplit("::", 2)
    if len(parts) != 3:
        return (
            generated_ref,
            labels,
            None,
        )  # pragma: no cover - encoder-built labels always parse.
    owner_path, index_text, _edge = parts
    try:
        transition_index = int(index_text)
    except ValueError:  # pragma: no cover - encoder-built labels always parse.
        return (
            generated_ref,
            labels,
            None,
        )  # pragma: no cover - encoder-built labels always parse.
    if transition_index < 0:
        return (
            generated_ref,
            labels,
            None,
        )  # pragma: no cover - encoder-built labels always parse.

    owner = _model_state_by_path(context, owner_path)
    if owner is None:
        return (
            generated_ref,
            labels,
            None,
        )  # pragma: no cover - encoder-built labels always parse.
    edge_parts = _edge.split("->", 1)
    if len(edge_parts) != 2:
        return (
            generated_ref,
            labels,
            None,
        )  # pragma: no cover - encoder-built labels always parse.
    from_state, target_state = (part.strip() for part in edge_parts)
    if not from_state or not target_state:
        return (
            generated_ref,
            labels,
            None,
        )  # pragma: no cover - encoder-built labels always parse.
    transitions = (
        tuple(owner.init_transitions)
        if from_state == "INIT_STATE"
        else tuple(_transitions_from(context, owner))
    )
    if transition_index >= len(transitions):
        return (
            generated_ref,
            labels,
            None,
        )  # pragma: no cover - encoder-built labels always parse.

    transition = transitions[transition_index]
    expected_target = (
        "[*]" if str(transition.to_state) == "EXIT_STATE" else str(transition.to_state)
    )
    if str(transition.from_state) != from_state or expected_target != target_state:
        return (
            generated_ref,
            labels,
            None,
        )  # pragma: no cover - encoder-built labels always parse.
    reference = context._source_registry.model_reference(transition)
    if reference.path is None and reference.span is None:
        return generated_ref, labels, None
    return reference, labels, None


def _domain_constraints_exprs(
    items: Sequence[DomainConstraint],
) -> Tuple[z3.ExprRef, ...]:
    return tuple(item.constraint for item in items)


def _failure_message(kind: str, reason: str, label: str) -> str:
    return "unsupported_bmc_core: %s failed while lowering %s: %s" % (
        kind,
        label,
        reason,
    )


def _raise_expr_failure(result, label: str) -> None:
    failure = getattr(result, "failure", None)
    if failure is None:
        return
    message = _failure_message(failure.kind, failure.reason, label)
    if failure.kind in {"not_implemented", "z3_error", "type_error", "value_error"}:
        raise UnsupportedBmcQuery(message)
    raise BmcBuildError(
        message
    )  # pragma: no cover - current translators use known failure kinds.


def _expect_bool(expr: _Z3Expr, label: str) -> z3.BoolRef:
    if not z3.is_bool(expr):  # pragma: no cover - binder/model typing prevents this.
        raise UnsupportedBmcQuery("%s must lower to a Boolean expression." % label)
    return expr


def _expect_arith(expr: _Z3Expr, label: str) -> z3.ArithRef:
    if not z3.is_arith(expr):  # pragma: no cover - binder/model typing prevents this.
        raise UnsupportedBmcQuery("%s must lower to a numeric expression." % label)
    return expr


@dataclass(frozen=True)
class _LoweredValue:
    expr: _Z3Expr
    definedness_constraints: Tuple[DomainConstraint, ...] = ()


@dataclass(frozen=True)
class _LoweredBoolTemplate:
    expr: z3.BoolRef
    definedness_constraints: Tuple[DomainConstraint, ...] = ()


@dataclass(frozen=True)
class BmcTraceSymbols:
    """Z3 symbols for one bounded BMC trace.

    :param domain: Domain snapshot that owns the symbols.
    :type domain: pyfcstm.bmc.domain.BmcDomain
    :param frame_states: State-id symbols for ``F_0..F_N``.
    :type frame_states: Tuple[z3.ArithRef, ...]
    :param frame_vars: Per-frame persistent-variable symbols.
    :type frame_vars: Tuple[Mapping[str, z3.ArithRef], ...]
    :param step_inputs: Independent input symbols for each of the N steps.
    :type step_inputs: Tuple[Mapping[str, z3.ArithRef], ...]
    :param parameters: Parameter symbols shared by every frame and step.
    :type parameters: Mapping[str, z3.ArithRef]
    :param event_inputs: Per-step event-input symbols.
    :type event_inputs: Tuple[Mapping[str, z3.BoolRef], ...]
    :param delta_flags: Per-step semantic-delta observation symbols.
    :type delta_flags: Tuple[z3.BoolRef, ...]
    :param gamma_flags: Per-step fallback observation symbols.
    :type gamma_flags: Tuple[z3.BoolRef, ...]
    :param case_selectors: Per-step case-selector symbols.
    :type case_selectors: Tuple[Mapping[str, z3.BoolRef], ...]
    :param region_positions: Per-frame position symbols of every region, keyed by
        region path; empty for a model without regions.
    :type region_positions: Tuple[Mapping[str, z3.ArithRef], ...]

    Example::

        >>> from pyfcstm.bmc.domain import build_bmc_domain
        >>> from pyfcstm.model import load_state_machine_from_text
        >>> domain = build_bmc_domain(load_state_machine_from_text('state Root;'), 1)
        >>> symbols = BmcTraceSymbols.allocate(domain, {0: ('case0',)})
        >>> symbols.frame_state(0).sort().name()
        'Int'
        >>> 'case0' in symbols.case_selectors[0]
        True
    """

    domain: BmcDomain
    frame_states: Tuple[z3.ArithRef, ...]
    frame_vars: Tuple[Mapping[str, z3.ArithRef], ...]
    event_inputs: Tuple[Mapping[str, z3.BoolRef], ...]
    delta_flags: Tuple[z3.BoolRef, ...]
    gamma_flags: Tuple[z3.BoolRef, ...]
    case_selectors: Tuple[Mapping[str, z3.BoolRef], ...] = field(default_factory=tuple)
    step_inputs: Tuple[Mapping[str, z3.ArithRef], ...] = field(default_factory=tuple)
    parameters: Mapping[str, z3.ArithRef] = field(default_factory=dict)
    region_positions: Tuple[Mapping[str, z3.ArithRef], ...] = field(
        default_factory=tuple
    )

    def __post_init__(self) -> None:
        if not isinstance(self.domain, BmcDomain):
            raise BmcBuildError("domain must be BmcDomain.")
        if len(self.frame_states) != self.domain.bound + 1:
            raise BmcBuildError("frame_states must contain bound + 1 symbols.")
        if len(self.frame_vars) != self.domain.bound + 1:
            raise BmcBuildError("frame_vars must contain bound + 1 mappings.")
        if len(self.event_inputs) != self.domain.bound:
            raise BmcBuildError("event_inputs must contain bound mappings.")
        if len(self.delta_flags) != self.domain.bound:
            raise BmcBuildError("delta_flags must contain bound symbols.")
        if len(self.gamma_flags) != self.domain.bound:
            raise BmcBuildError("gamma_flags must contain bound symbols.")
        if not all(z3.is_bool(item) for item in self.delta_flags):
            raise BmcBuildError("delta_flags must contain Z3 Boolean expressions.")
        if not all(z3.is_bool(item) for item in self.gamma_flags):
            raise BmcBuildError("gamma_flags must contain Z3 Boolean expressions.")
        if len(self.case_selectors) != self.domain.bound:
            raise BmcBuildError("case_selectors must contain bound mappings.")
        step_inputs = self.step_inputs
        if not step_inputs and not self.domain.input_names:
            step_inputs = tuple({} for _ in self.domain.steps)
        if len(step_inputs) != self.domain.bound:
            raise BmcBuildError("step_inputs must contain bound mappings.")
        for values in step_inputs:
            if set(values) != set(self.domain.input_names):
                raise BmcBuildError(
                    "step_inputs must contain exactly the input names."
                )
        if set(self.parameters) != set(self.domain.parameter_names):
            raise BmcBuildError(
                "parameters must contain exactly the parameter names."
            )
        object.__setattr__(
            self, "step_inputs", tuple(dict(values) for values in step_inputs)
        )
        object.__setattr__(self, "parameters", dict(self.parameters))
        object.__setattr__(
            self,
            "frame_vars",
            tuple(
                {key: value for key, value in mapping.items()}
                for mapping in self.frame_vars
            ),
        )
        object.__setattr__(
            self,
            "event_inputs",
            tuple(
                {key: value for key, value in mapping.items()}
                for mapping in self.event_inputs
            ),
        )
        object.__setattr__(
            self,
            "case_selectors",
            tuple(
                {key: value for key, value in mapping.items()}
                for mapping in self.case_selectors
            ),
        )

    @classmethod
    def allocate(
        cls,
        domain: BmcDomain,
        case_labels_by_step: Optional[Mapping[int, Sequence[str]]] = None,
    ) -> "BmcTraceSymbols":
        """Allocate trace symbols for ``domain``.

        :param domain: Domain snapshot to allocate for.
        :type domain: pyfcstm.bmc.domain.BmcDomain
        :param case_labels_by_step: Optional mapping from step index to case
            labels that need selector symbols, defaults to ``None``.
        :type case_labels_by_step: Optional[Mapping[int, Sequence[str]]], optional
        :return: Allocated symbol bundle.
        :rtype: BmcTraceSymbols
        :raises pyfcstm.bmc.errors.BmcBuildError: If the domain is malformed.

        Example::

            >>> from pyfcstm.bmc.domain import build_bmc_domain
            >>> from pyfcstm.model import load_state_machine_from_text
            >>> domain = build_bmc_domain(load_state_machine_from_text('state Root;'), 1)
            >>> BmcTraceSymbols.allocate(domain).to_canonical()['node']
            'bmc_trace_symbols'
        """
        if not isinstance(domain, BmcDomain):
            raise BmcBuildError("domain must be BmcDomain.")
        labels_by_step = case_labels_by_step or {}
        frame_states = tuple(
            z3.Int("F_%d_state" % frame.index) for frame in domain.frames
        )
        frame_vars = []
        for frame in domain.frames:
            mapping = {}
            for var in domain.variables:
                if var.name not in domain.persistent_variable_names:
                    continue
                symbol_name = "F_%d_%s" % (frame.index, _safe_symbol_fragment(var.name))
                if var.declared_type == "int":
                    mapping[var.name] = z3.Int(symbol_name)
                elif var.declared_type == "float":
                    mapping[var.name] = z3.Real(symbol_name)
                else:  # pragma: no cover - BmcDomain only admits int/float vars.
                    raise BmcBuildError(
                        "Unsupported persistent variable type for BMC relation: %r."
                        % var.declared_type
                    )
            frame_vars.append(mapping)
        step_inputs = tuple(
            {
                var.name: (z3.Int if var.declared_type == "int" else z3.Real)(
                    "I_%d_%s" % (step.index, _safe_symbol_fragment(var.name))
                )
                for var in domain.variables
                if var.role == VariableRole.INPUT
            }
            for step in domain.steps
        )
        parameters = {
            var.name: (z3.Int if var.declared_type == "int" else z3.Real)(
                "P_%s" % _safe_symbol_fragment(var.name)
            )
            for var in domain.variables
            if var.role == VariableRole.PARAM
        }
        event_inputs = []
        for step in domain.steps:
            mapping = {}
            for event in domain.events:
                mapping[event.path] = z3.Bool(
                    "E_%d_event_%d_%s"
                    % (step.index, event.id, _safe_symbol_fragment(event.path))
                )
            event_inputs.append(mapping)
        delta_flags = tuple(z3.Bool("Delta_%d" % step.index) for step in domain.steps)
        gamma_flags = tuple(z3.Bool("Gamma_%d" % step.index) for step in domain.steps)
        case_selectors = []
        # Later steps repeat the labels of the first recurrence step, and the
        # fragment of a label is a digest, so each label is digested once.
        fragments: Dict[str, str] = {}
        for step in domain.steps:
            labels = tuple(labels_by_step.get(step.index, ()))
            if len(set(labels)) != len(labels):
                raise _internal_bmc_error(
                    "duplicate case labels supplied for step %d." % step.index
                )
            for label in labels:
                if label not in fragments:
                    fragments[label] = _safe_symbol_fragment(label)
            case_selectors.append(
                {
                    label: z3.Bool("C_%d_%s" % (step.index, fragments[label]))
                    for label in labels
                }
            )
        region_positions = tuple(
            {
                region.path: z3.Int(
                    "F_%d_region_%s" % (frame.index, _safe_symbol_fragment(region.path))
                )
                for region in domain.regions
            }
            for frame in domain.frames
        ) if domain.regions else ()
        return cls(
            domain=domain,
            frame_states=frame_states,
            frame_vars=tuple(frame_vars),
            step_inputs=step_inputs,
            parameters=parameters,
            event_inputs=tuple(event_inputs),
            delta_flags=delta_flags,
            gamma_flags=gamma_flags,
            case_selectors=tuple(case_selectors),
            region_positions=region_positions,
        )

    def region_position(self, frame_index: int, region_path: str) -> z3.ArithRef:
        """Return the position symbol of a region in a frame.

        The symbol holds the id of the state the region's branch rests in, or
        :data:`pyfcstm.bmc.domain.REGION_DONE_ID` once the region finished, or
        :data:`pyfcstm.bmc.domain.REGION_INACTIVE_ID` while the state that owns
        the region is not resting in the frame.

        :param frame_index: Frame index in ``0..N``.
        :type frame_index: int
        :param region_path: Dot-separated region path, for example ``"Root.Run.A"``.
        :type region_path: str
        :return: Position symbol of the region.
        :rtype: z3.ArithRef
        :raises pyfcstm.bmc.errors.BmcBuildError: If the frame or the region is
            unknown, which includes every call on a model without regions.

        Example::

            >>> from pyfcstm.bmc.domain import build_bmc_domain
            >>> from pyfcstm.model import load_state_machine_from_text
            >>> model = load_state_machine_from_text('''
            ... state Root {
            ...     region A { [*] -> P; state P; }
            ...     region B { [*] -> Q; state Q; }
            ... }
            ... ''')
            >>> symbols = BmcTraceSymbols.allocate(build_bmc_domain(model, 1))
            >>> symbols.region_position(0, 'Root.A').decl().name().startswith('F_0_region_Root_A')
            True
        """
        if frame_index < 0 or frame_index >= len(self.region_positions):
            raise BmcBuildError("frame index out of range: %r." % frame_index)
        try:
            return self.region_positions[frame_index][region_path]
        except KeyError as err:
            # KeyError: the path names no region of the domain.
            raise BmcBuildError("Unknown region path: %r." % region_path) from err

    def frame_state(self, frame_index: int) -> z3.ArithRef:
        """Return the state symbol for a frame.

        :param frame_index: Frame index in ``0..N``.
        :type frame_index: int
        :return: State-id symbol.
        :rtype: z3.ArithRef
        :raises pyfcstm.bmc.errors.BmcBuildError: If ``frame_index`` is invalid.

        Example::

            >>> from pyfcstm.bmc.domain import build_bmc_domain
            >>> from pyfcstm.model import load_state_machine_from_text
            >>> domain = build_bmc_domain(load_state_machine_from_text('state Root;'), 1)
            >>> BmcTraceSymbols.allocate(domain).frame_state(0).decl().name()
            'F_0_state'
        """
        if frame_index < 0 or frame_index >= len(self.frame_states):
            raise BmcBuildError("frame index out of range: %r." % frame_index)
        return self.frame_states[frame_index]

    def frame_var(self, frame_index: int, name: str) -> z3.ArithRef:
        """Return a persistent-variable symbol for a frame.

        :param frame_index: Frame index in ``0..N``.
        :type frame_index: int
        :param name: Persistent variable name.
        :type name: str
        :return: Variable symbol.
        :rtype: z3.ArithRef
        :raises pyfcstm.bmc.errors.BmcBuildError: If the frame or variable is
            unknown.

        Example::

            >>> from pyfcstm.bmc.domain import build_bmc_domain
            >>> from pyfcstm.model import load_state_machine_from_text
            >>> domain = build_bmc_domain(load_state_machine_from_text('def int x = 0; state Root;'), 1)
            >>> BmcTraceSymbols.allocate(domain).frame_var(0, 'x').sort().name()
            'Int'
        """
        if frame_index < 0 or frame_index >= len(self.frame_vars):
            raise BmcBuildError("frame index out of range: %r." % frame_index)
        try:
            return self.frame_vars[frame_index][name]
        except KeyError as err:
            # KeyError: the requested variable name is absent from this domain's
            # persistent-variable symbol mapping.
            raise BmcBuildError("Unknown frame variable: %r." % name) from err

    def step_input(self, step_index: int, name: str) -> z3.ArithRef:
        """Return the input sampled for one step in ``0..N-1``.

        :param step_index: Zero-based macro-step index, strictly less than bound.
        :param name: Assembled input name.
        :return: Int or Real input symbol for this step.
        :raises BmcBuildError: If the index or input name is invalid.
        """
        if (
            isinstance(step_index, bool)
            or not isinstance(step_index, int)
            or not 0 <= step_index < len(self.step_inputs)
        ):
            raise BmcBuildError("step index out of range: %r." % step_index)
        if name not in self.step_inputs[step_index]:
            raise BmcBuildError("Unknown input: %r." % name)
        return self.step_inputs[step_index][name]

    def parameter(self, name: str) -> z3.ArithRef:
        """Return a parameter symbol shared by the entire trace.

        :param name: Assembled parameter name.
        :return: The single Int or Real configuration symbol.
        :raises BmcBuildError: If the parameter name is unknown.
        """
        if name not in self.parameters:
            raise BmcBuildError("Unknown parameter: %r." % name)
        return self.parameters[name]

    def resolve_query_value(
        self, frame_index: int, step_index: Optional[int], name: str
    ) -> z3.ArithRef:
        """Resolve a bound query reference in its frame or input-step scope."""
        if name in self.parameters:
            return self.parameter(name)
        if step_index is not None and name in self.domain.input_names:
            return self.step_input(step_index, name)
        return self.frame_var(frame_index, name)

    def event_input(self, step_index: int, event_path: str) -> z3.BoolRef:
        """Return an event-input symbol for a step.

        :param step_index: Step index in ``0..N-1``.
        :type step_index: int
        :param event_path: Fully resolved event path.
        :type event_path: str
        :return: Event-input symbol.
        :rtype: z3.BoolRef
        :raises pyfcstm.bmc.errors.BmcBuildError: If the step or event is
            unknown.

        Example::

            >>> from pyfcstm.bmc.domain import build_bmc_domain
            >>> from pyfcstm.model import load_state_machine_from_text
            >>> model = load_state_machine_from_text('state Root { event Go; state A; [*] -> A; }')
            >>> domain = build_bmc_domain(model, 1)
            >>> BmcTraceSymbols.allocate(domain).event_input(0, 'Root.Go').sort().name()
            'Bool'
        """
        if step_index < 0 or step_index >= len(self.event_inputs):
            raise BmcBuildError("step index out of range: %r." % step_index)
        try:
            return self.event_inputs[step_index][event_path]
        except KeyError as err:
            # KeyError: the requested event path is absent from this domain's
            # per-step event-input mapping.
            raise BmcBuildError("Unknown event input: %r." % event_path) from err

    def delta_flag(self, step_index: int) -> z3.BoolRef:
        """Return the semantic-delta observation symbol for a step.

        :param step_index: Step index in ``0..N-1``.
        :type step_index: int
        :return: ``Delta_i`` observation symbol.
        :rtype: z3.BoolRef
        :raises pyfcstm.bmc.errors.BmcBuildError: If ``step_index`` is invalid.

        Example::

            >>> from pyfcstm.bmc.domain import build_bmc_domain
            >>> from pyfcstm.model import load_state_machine_from_text
            >>> domain = build_bmc_domain(load_state_machine_from_text('state Root;'), 1)
            >>> BmcTraceSymbols.allocate(domain).delta_flag(0).sort().name()
            'Bool'
        """
        if step_index < 0 or step_index >= len(self.delta_flags):
            raise BmcBuildError("step index out of range: %r." % step_index)
        return self.delta_flags[step_index]

    def gamma_flag(self, step_index: int) -> z3.BoolRef:
        """Return the fallback observation symbol for a step.

        :param step_index: Step index in ``0..N-1``.
        :type step_index: int
        :return: ``Gamma_i`` observation symbol.
        :rtype: z3.BoolRef
        :raises pyfcstm.bmc.errors.BmcBuildError: If ``step_index`` is invalid.

        Example::

            >>> from pyfcstm.bmc.domain import build_bmc_domain
            >>> from pyfcstm.model import load_state_machine_from_text
            >>> domain = build_bmc_domain(load_state_machine_from_text('state Root;'), 1)
            >>> BmcTraceSymbols.allocate(domain).gamma_flag(0).sort().name()
            'Bool'
        """
        if step_index < 0 or step_index >= len(self.gamma_flags):
            raise BmcBuildError("step index out of range: %r." % step_index)
        return self.gamma_flags[step_index]

    def active_state(self, frame_index: int, state_path: str) -> z3.BoolRef:
        """Return the ancestor-or-self active predicate for ``state_path``.

        :param frame_index: Frame index in ``0..N``.
        :type frame_index: int
        :param state_path: Model state path queried by ``active(...)``.
        :type state_path: str
        :return: Z3 predicate for public active-path observation.
        :rtype: z3.BoolRef
        :raises pyfcstm.bmc.errors.BmcBuildError: If the frame is invalid.
        :raises pyfcstm.bmc.errors.InvalidBmcDomain: If ``state_path`` is unknown.

        Example::

            >>> from pyfcstm.bmc.domain import build_bmc_domain
            >>> from pyfcstm.model import load_state_machine_from_text
            >>> domain = build_bmc_domain(load_state_machine_from_text('state Root;'), 1)
            >>> BmcTraceSymbols.allocate(domain).active_state(0, 'Root').sort().name()
            'Bool'
        """
        frame = self.frame_state(frame_index)
        if "{" in state_path:
            pattern = parse_active_pattern(self.domain, state_path)
            return pattern_predicate(
                self.domain,
                pattern,
                frame,
                lambda path: self.region_position(frame_index, path),
            )
        target = self.domain.state_by_path(state_path)
        if target.is_sentinel:
            return z3.BoolVal(False)
        target_path = target.path
        if self.region_positions:
            return self._region_active_state(frame_index, target)
        active_ids: List[int] = []
        for entry in self.domain.states:
            if entry.id == STATE_INIT_ID:
                if target.is_root:
                    active_ids.append(entry.id)
                continue
            if entry.id == STATE_TERMINATE_ID or entry.is_sentinel:
                continue
            current = entry.path
            while True:
                if current == target_path:
                    active_ids.append(entry.id)
                    break
                parent = self.domain.state_by_path(current).parent_path
                if parent is None:
                    break
                current = parent
        return _or(frame == z3.IntVal(state_id) for state_id in active_ids)

    def _region_active_state(self, frame_index: int, target) -> z3.BoolRef:
        """Return the active predicate of a state of a model with regions.

        See :func:`pyfcstm.bmc.region_pattern.active_over`, which is the one
        definition of it over any positions; here the positions are the ones of a
        frame.
        """
        return active_over(
            self.domain,
            target.path,
            self.frame_state(frame_index),
            lambda path: self.region_position(frame_index, path),
        )

    def case_selector(self, step_index: int, label: str) -> z3.BoolRef:
        """Return a case-selector symbol for a step.

        :param step_index: Step index in ``0..N-1``.
        :type step_index: int
        :param label: Macro-step case label.
        :type label: str
        :return: Case-selector symbol.
        :rtype: z3.BoolRef
        :raises pyfcstm.bmc.errors.BmcBuildError: If the selector is unknown.

        Example::

            >>> from pyfcstm.bmc.domain import build_bmc_domain
            >>> from pyfcstm.model import load_state_machine_from_text
            >>> domain = build_bmc_domain(load_state_machine_from_text('state Root;'), 1)
            >>> symbols = BmcTraceSymbols.allocate(domain, {0: ('Root::fallback::Root::0',)})
            >>> symbols.case_selector(0, 'Root::fallback::Root::0').sort().name()
            'Bool'
        """
        if step_index < 0 or step_index >= len(self.case_selectors):
            raise BmcBuildError("step index out of range: %r." % step_index)
        try:
            return self.case_selectors[step_index][label]
        except KeyError as err:
            # KeyError: the requested case label is absent from this step's
            # selector mapping.
            raise BmcBuildError("Unknown case selector: %r." % label) from err

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable symbol summary.

        :return: Canonical symbol dictionary.
        :rtype: Dict[str, object]

        Example::

            >>> from pyfcstm.bmc.domain import build_bmc_domain
            >>> from pyfcstm.model import load_state_machine_from_text
            >>> domain = build_bmc_domain(load_state_machine_from_text('state Root;'), 1)
            >>> BmcTraceSymbols.allocate(domain).to_canonical()['frame_states'][0]
            'F_0_state'
        """
        canonical = {
            "node": "bmc_trace_symbols",
            "bound": self.domain.bound,
            "frame_states": [_z3_text(item) for item in self.frame_states],
            "frame_vars": [
                {name: _z3_text(expr) for name, expr in sorted(mapping.items())}
                for mapping in self.frame_vars
            ],
            "step_inputs": [
                {name: _z3_text(expr) for name, expr in mapping.items()}
                for mapping in self.step_inputs
            ],
            "parameters": {
                name: _z3_text(expr) for name, expr in self.parameters.items()
            },
            "event_inputs": [
                {name: _z3_text(expr) for name, expr in sorted(mapping.items())}
                for mapping in self.event_inputs
            ],
            "delta_flags": [_z3_text(item) for item in self.delta_flags],
            "gamma_flags": [_z3_text(item) for item in self.gamma_flags],
            "case_selectors": [
                {name: _z3_text(expr) for name, expr in sorted(mapping.items())}
                for mapping in self.case_selectors
            ],
        }
        if self.region_positions:
            canonical["region_positions"] = [
                {name: _z3_text(expr) for name, expr in sorted(mapping.items())}
                for mapping in self.region_positions
            ]
        return canonical


@dataclass(frozen=True)
class BmcRuntimeErrorSite:
    """One place where a runtime error can stop a bounded execution.

    :param step: Index of the macro step evaluating the operation, or ``None``
        for a variable initializer evaluated before the first step.
    :type step: Optional[int]
    :param kind: Catalog error kind, such as ``"division_by_zero"`` or
        ``"writeback_non_integral"``.
    :type kind: str
    :param location: Human-readable location of the operation, such as
        ``"guard g0 in transition Root.A::0::A->B"``.
    :type location: str
    :param condition: Z3 condition under which the runtime evaluates the
        operation and the operation raises the error; not compared.
    :type condition: z3.BoolRef

    Example::

        >>> import z3
        >>> site = BmcRuntimeErrorSite(0, "division_by_zero", "guard g0", z3.Bool("e"))
        >>> site.to_canonical()
        {'kind': 'division_by_zero', 'location': 'guard g0', 'step': 0}
    """

    step: Optional[int]
    kind: str
    location: str
    condition: z3.BoolRef = field(compare=False, repr=False)

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable description of the site.

        :return: Step, kind and location.
        :rtype: Dict[str, object]

        Example::

            >>> import z3
            >>> BmcRuntimeErrorSite(None, "math_domain", "initializer for x", z3.BoolVal(False)).to_canonical()['step'] is None
            True
        """
        return {"kind": self.kind, "location": self.location, "step": self.step}


def _error_site(
    step: Optional[int], item: DomainConstraint, condition: z3.BoolRef
) -> BmcRuntimeErrorSite:
    # Every definedness constraint carries the label of the operation that
    # produced it and the catalog kind of the error it rules out.
    return BmcRuntimeErrorSite(step, item.kind, item.source.label, condition)


@dataclass(frozen=True)
class BmcCaseRelation:
    """Lowered relation for one macro-step case.

    :param step_index: Step index owning this case.
    :type step_index: int
    :param case: Macro-step case that was lowered.
    :type case: pyfcstm.bmc.macro.CycleCase
    :param selector: Case-selector symbol bound to ``antecedent``.  The
        relation builder treats macro-step partition validity as an upstream
        contract: selector equality exposes selected cases but does not
        independently diagnose malformed partitions.
    :type selector: z3.BoolRef
    :param antecedent: Source guard and lowered case condition.
    :type antecedent: z3.BoolRef
    :param consequent: Target-state, post-var, and definedness constraints.
    :type consequent: z3.BoolRef
    :param implication: ``z3.Implies(antecedent, consequent)``.
    :type implication: z3.BoolRef
    :param selector_constraint: Equality between selector and antecedent.
    :type selector_constraint: z3.BoolRef
    :param post_var_exprs: Final expression for every persistent variable.
    :type post_var_exprs: Mapping[str, z3.ArithRef]
    :param guard_terms: Lowered guard terms keyed by requirement id.
    :type guard_terms: Mapping[str, z3.BoolRef]
    :param definedness_constraints: Runtime-definedness constraints in source
        order.
    :type definedness_constraints: Tuple[pyfcstm.solver.domain.DomainConstraint, ...]

    Example::

        >>> import z3
        >>> from pyfcstm.bmc.macro import BoolTemplate, CycleCase
        >>> case = CycleCase('fallback', 0, 'Root', 0, 'Root', 'Root::fallback::Root::0', BoolTemplate.true(), ())
        >>> rel = BmcCaseRelation(0, case, z3.Bool('c'), z3.BoolVal(True), z3.BoolVal(True), z3.BoolVal(True), z3.BoolVal(True), {}, {}, ())
        >>> rel.to_canonical()['case_label']
        'Root::fallback::Root::0'
    """

    step_index: int
    case: CycleCase
    selector: z3.BoolRef
    antecedent: z3.BoolRef
    consequent: z3.BoolRef
    implication: z3.BoolRef
    selector_constraint: z3.BoolRef
    post_var_exprs: Mapping[str, z3.ArithRef]
    guard_terms: Mapping[str, z3.BoolRef]
    definedness_constraints: Tuple[DomainConstraint, ...] = ()
    call_records: Tuple[BmcAbstractCallRecord, ...] = ()

    def __post_init__(self) -> None:
        if isinstance(self.step_index, bool) or not isinstance(self.step_index, int):
            raise BmcBuildError("step_index must be an integer.")
        if self.step_index < 0:
            raise BmcBuildError("step_index must be non-negative.")
        if not isinstance(self.case, CycleCase):
            raise BmcBuildError("case must be CycleCase.")
        for name in (
            "selector",
            "antecedent",
            "consequent",
            "implication",
            "selector_constraint",
        ):
            if not z3.is_bool(getattr(self, name)):
                raise BmcBuildError("%s must be a Z3 Boolean expression." % name)
        post_vars = {key: value for key, value in self.post_var_exprs.items()}
        if not all(z3.is_arith(value) for value in post_vars.values()):
            raise BmcBuildError(
                "post_var_exprs must contain Z3 arithmetic expressions."
            )
        guard_terms = {key: value for key, value in self.guard_terms.items()}
        if not all(z3.is_bool(value) for value in guard_terms.values()):
            raise BmcBuildError("guard_terms must contain Z3 Boolean expressions.")
        if not all(
            isinstance(item, DomainConstraint) for item in self.definedness_constraints
        ):
            raise BmcBuildError(
                "definedness_constraints must contain DomainConstraint objects."
            )
        if not all(
            isinstance(item, BmcAbstractCallRecord) for item in self.call_records
        ):
            raise BmcBuildError(
                "call_records must contain BmcAbstractCallRecord objects."
            )
        object.__setattr__(self, "post_var_exprs", post_vars)
        object.__setattr__(self, "guard_terms", guard_terms)
        object.__setattr__(
            self, "definedness_constraints", tuple(self.definedness_constraints)
        )
        object.__setattr__(self, "call_records", tuple(self.call_records))

    @property
    def formula(self) -> z3.BoolRef:
        """Return selector binding and implication for this case.

        :return: Case formula.
        :rtype: z3.BoolRef

        Example::

            >>> import z3
            >>> from pyfcstm.bmc.macro import BoolTemplate, CycleCase
            >>> case = CycleCase('fallback', 0, 'Root', 0, 'Root', 'Root::fallback::Root::0', BoolTemplate.true(), ())
            >>> rel = BmcCaseRelation(0, case, z3.Bool('c'), z3.BoolVal(True), z3.BoolVal(True), z3.BoolVal(True), z3.BoolVal(True), {}, {}, ())
            >>> rel.formula.sort().name()
            'Bool'
        """
        # The conjunction is asked for once by the step formula and once by the
        # case ledger, and a step instantiated from another step already has it.
        cached = self.__dict__.get("_formula")
        if cached is None:
            cached = _and((self.selector_constraint, self.implication))
            object.__setattr__(self, "_formula", cached)
        return cached

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable case-relation dictionary.

        :return: Canonical case relation.
        :rtype: Dict[str, object]

        Example::

            >>> import z3
            >>> from pyfcstm.bmc.macro import BoolTemplate, CycleCase
            >>> case = CycleCase('fallback', 0, 'Root', 0, 'Root', 'Root::fallback::Root::0', BoolTemplate.true(), ())
            >>> rel = BmcCaseRelation(0, case, z3.Bool('c'), z3.BoolVal(True), z3.BoolVal(True), z3.BoolVal(True), z3.BoolVal(True), {}, {}, ())
            >>> rel.to_canonical()['node']
            'bmc_case_relation'
        """
        return {
            "node": "bmc_case_relation",
            "step_index": self.step_index,
            "case_label": self.case.label,
            "case_kind": self.case.kind,
            "source_state_id": self.case.source_state_id,
            "target_state_id": self.case.target_state_id,
            "consumed_events": list(self.case.consumed_events),
            "selector": _z3_text(self.selector),
            "antecedent": _z3_text(self.antecedent),
            "consequent": _z3_text(self.consequent),
            "implication": _z3_text(self.implication),
            "selector_constraint": _z3_text(self.selector_constraint),
            "post_var_exprs": {
                name: _z3_text(expr)
                for name, expr in sorted(self.post_var_exprs.items())
            },
            "guard_terms": {
                name: _z3_text(expr) for name, expr in sorted(self.guard_terms.items())
            },
            "definedness_constraints": [
                _z3_text(item.constraint) for item in self.definedness_constraints
            ],
            "call_records": [item.to_canonical() for item in self.call_records],
        }


@dataclass(frozen=True)
class BmcStepRelation:
    """Lowered relation for one symbolic BMC step.

    :param step_index: Step index in ``0..N-1``.
    :type step_index: int
    :param formals: Macro-step formals consumed by this step.
    :type formals: Tuple[pyfcstm.bmc.macro.MacroStepFormal, ...]
    :param case_relations: Lowered case relations.
    :type case_relations: Tuple[BmcCaseRelation, ...]
    :param formula: Conjunction of selector bindings, implications, and step
        observation constraints.
    :type formula: z3.BoolRef
    :param delta_constraint: Equality tying ``Delta_i`` to delta antecedents.
    :type delta_constraint: z3.BoolRef
    :param gamma_constraint: Equality tying ``Gamma_i`` to fallback antecedents.
    :type gamma_constraint: z3.BoolRef
    :param progress_mutex_constraint: Mutual exclusion of delta and gamma.
    :type progress_mutex_constraint: z3.BoolRef
    :param runtime_error_sites: Operations of this step that can raise a
        runtime error, in runtime evaluation order; empty for a core whose
        cone slice dropped variables; not compared, defaults to ``()``.
    :type runtime_error_sites: Tuple[BmcRuntimeErrorSite, ...], optional

    Example::

        >>> import z3
        >>> step = BmcStepRelation(0, (), (), z3.BoolVal(True))
        >>> step.to_canonical()['step_index']
        0
    """

    step_index: int
    formals: Tuple[MacroStepFormal, ...]
    case_relations: Tuple[BmcCaseRelation, ...]
    formula: z3.BoolRef
    delta_constraint: z3.BoolRef = field(default_factory=lambda: z3.BoolVal(True))
    gamma_constraint: z3.BoolRef = field(default_factory=lambda: z3.BoolVal(True))
    progress_mutex_constraint: z3.BoolRef = field(
        default_factory=lambda: z3.BoolVal(True)
    )
    runtime_error_sites: Tuple[BmcRuntimeErrorSite, ...] = field(
        default=(), compare=False, repr=False
    )

    def __post_init__(self) -> None:
        if isinstance(self.step_index, bool) or not isinstance(self.step_index, int):
            raise BmcBuildError("step_index must be an integer.")
        if self.step_index < 0:
            raise BmcBuildError("step_index must be non-negative.")
        if not all(isinstance(item, MacroStepFormal) for item in self.formals):
            raise BmcBuildError("formals must contain MacroStepFormal objects.")
        if not all(isinstance(item, BmcCaseRelation) for item in self.case_relations):
            raise BmcBuildError("case_relations must contain BmcCaseRelation objects.")
        if not z3.is_bool(self.formula):
            raise BmcBuildError("formula must be a Z3 Boolean expression.")
        for name in (
            "delta_constraint",
            "gamma_constraint",
            "progress_mutex_constraint",
        ):
            if not z3.is_bool(getattr(self, name)):
                raise BmcBuildError("%s must be a Z3 Boolean expression." % name)
        object.__setattr__(self, "formals", tuple(self.formals))
        object.__setattr__(self, "case_relations", tuple(self.case_relations))

    @property
    def case_registry(self) -> Mapping[str, BmcCaseRelation]:
        """Return lowered cases keyed by label for this step.

        :return: Case-label mapping.
        :rtype: Mapping[str, BmcCaseRelation]

        Example::

            >>> import z3
            >>> BmcStepRelation(0, (), (), z3.BoolVal(True)).case_registry
            {}
        """
        return {item.case.label: item for item in self.case_relations}

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable step-relation dictionary.

        :return: Canonical step relation.
        :rtype: Dict[str, object]

        Example::

            >>> import z3
            >>> BmcStepRelation(0, (), (), z3.BoolVal(True)).to_canonical()['node']
            'bmc_step_relation'
        """
        return {
            "node": "bmc_step_relation",
            "step_index": self.step_index,
            "source_count": len(self.formals),
            "case_count": len(self.case_relations),
            "formula": _z3_text(self.formula),
            "delta_constraint": _z3_text(self.delta_constraint),
            "gamma_constraint": _z3_text(self.gamma_constraint),
            "progress_mutex_constraint": _z3_text(self.progress_mutex_constraint),
            "cases": [item.to_canonical() for item in self.case_relations],
        }


@dataclass(frozen=True)
class BmcCoreFormula:
    """Complete solver-level core formula for a bounded trace.

    :param context: Prepared BMC context consumed by the builder.
    :type context: pyfcstm.bmc.engine.BmcPreparedContext
    :param symbols: Trace symbols used by the formulas.
    :type symbols: BmcTraceSymbols
    :param domain_formula: ``D_N`` domain constraints.
    :type domain_formula: z3.BoolRef
    :param initial_formula: ``I_0`` initial-frame constraints.
    :type initial_formula: z3.BoolRef
    :param transition_formula: ``T_N`` transition relation.
    :type transition_formula: z3.BoolRef
    :param environment_formula: ``ENV_N`` environment assumptions.
    :type environment_formula: z3.BoolRef
    :param core: ``D_N ∧ I_0 ∧ T_N ∧ ENV_N``.
    :type core: z3.BoolRef
    :param steps: Lowered step relations.
    :type steps: Tuple[BmcStepRelation, ...]
    :param diagnostics: Build-time diagnostics, including reasons requested
        slicing was skipped, defaults to ``()``.
    :type diagnostics: Tuple[str, ...], optional
    :param cone_slice: Conservative variable partition when slicing was
        requested; ``None`` when disabled.
    :type cone_slice: pyfcstm.bmc.slicing.ConeSlice, optional
    :param region_steps: Lowered paths of every step of a model that has regions,
        as :class:`pyfcstm.bmc.region_relation.RegionStepRelation` objects; empty
        for a model without regions, whose paths are in ``steps``.
    :type region_steps: Tuple[pyfcstm.bmc.region_relation.RegionStepRelation, ...], optional

    Example::

        >>> from pyfcstm.bmc import BmcEngine, build_bmc_core_formula
        >>> from pyfcstm.model import load_state_machine_from_text
        >>> model = load_state_machine_from_text('state Root;')
        >>> context = BmcEngine(model).prepare('check reach <= 1: terminated();')
        >>> build_bmc_core_formula(context).to_canonical()['bound']
        1
        >>> build_bmc_core_formula(context).region_steps
        ()
    """

    context: BmcPreparedContext
    symbols: BmcTraceSymbols
    domain_formula: z3.BoolRef
    initial_formula: z3.BoolRef
    transition_formula: z3.BoolRef
    environment_formula: z3.BoolRef
    core: z3.BoolRef
    steps: Tuple[BmcStepRelation, ...]
    diagnostics: Tuple[str, ...] = ()
    cone_slice: Optional[ConeSlice] = None
    _tracked_groups: Tuple[BmcTrackedConstraint, ...] = field(
        default_factory=tuple, repr=False, compare=False
    )
    _tracked_case_groups: Tuple[BmcTrackedConstraint, ...] = field(
        default_factory=tuple, repr=False, compare=False
    )
    _initial_error_sites: Tuple[BmcRuntimeErrorSite, ...] = field(
        default_factory=tuple, repr=False, compare=False
    )
    region_steps: Tuple[Any, ...] = field(default=(), repr=False, compare=False)

    def __post_init__(self) -> None:
        _require_context(self.context)
        if self.cone_slice is not None:
            if not isinstance(self.cone_slice, ConeSlice):
                raise BmcBuildError("cone_slice must be ConeSlice or None.")
            partition = set(self.cone_slice.retained_variables) | set(
                self.cone_slice.dropped_variables
            )
            if partition != set(self.context.domain.persistent_variable_names):
                raise BmcBuildError(
                    "cone_slice must partition the persistent variables."
                )
        if not isinstance(self.symbols, BmcTraceSymbols):
            raise BmcBuildError("symbols must be BmcTraceSymbols.")
        for name in (
            "domain_formula",
            "initial_formula",
            "transition_formula",
            "environment_formula",
            "core",
        ):
            if not z3.is_bool(getattr(self, name)):
                raise BmcBuildError("%s must be a Z3 Boolean expression." % name)
        if not all(isinstance(item, BmcStepRelation) for item in self.steps):
            raise BmcBuildError("steps must contain BmcStepRelation objects.")
        if not all(isinstance(item, str) for item in self.diagnostics):
            raise BmcBuildError("diagnostics must contain strings.")
        object.__setattr__(self, "steps", tuple(self.steps))
        object.__setattr__(self, "diagnostics", tuple(self.diagnostics))
        groups = tuple(self._tracked_groups)
        case_groups = tuple(self._tracked_case_groups)
        object.__setattr__(self, "_tracked_groups", groups)
        object.__setattr__(self, "_tracked_case_groups", case_groups)

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable core-formula summary.

        :return: Canonical core formula.
        :rtype: Dict[str, object]

        Example::

            >>> from pyfcstm.bmc import BmcEngine, build_bmc_core_formula
            >>> from pyfcstm.model import load_state_machine_from_text
            >>> model = load_state_machine_from_text('state Root;')
            >>> core = build_bmc_core_formula(BmcEngine(model).prepare('check reach <= 1: terminated();'))
            >>> core.to_canonical()['node']
            'bmc_core_formula'
        """
        return {
            "node": "bmc_core_formula",
            "bound": self.context.bound,
            "formulas": {
                "D_N": _z3_text(self.domain_formula),
                "I_0": _z3_text(self.initial_formula),
                "T_N": _z3_text(self.transition_formula),
                "ENV_N": _z3_text(self.environment_formula),
                "Core_N": _z3_text(self.core),
            },
            "symbols": self.symbols.to_canonical(),
            "steps": [item.to_canonical() for item in self.steps],
            "tracked_groups": [
                _tracked_group_to_canonical(item) for item in self._tracked_groups
            ],
            "tracked_case_groups": [
                _tracked_group_to_canonical(item) for item in self._tracked_case_groups
            ],
            "diagnostics": list(self.diagnostics),
        }


def _resolve_frame(frame_selector: object, current_frame: int, bound: int) -> int:
    if frame_selector == "current":
        return current_frame
    if isinstance(frame_selector, bool) or not isinstance(
        frame_selector, int
    ):  # pragma: no cover - binder validates selectors.
        raise BmcBuildError("Invalid frame selector: %r." % (frame_selector,))
    if (
        frame_selector < 0 or frame_selector > bound
    ):  # pragma: no cover - binder validates selectors.
        raise BmcBuildError("Frame selector out of range: %r." % frame_selector)
    return frame_selector  # pragma: no cover - binder disallows explicit frame selectors here.


def _resolve_step(selector: object, current_step: Optional[int], bound: int) -> int:
    if (
        selector == "current"
    ):  # pragma: no cover - relation callers currently use frame predicates.
        if (
            current_step is None
        ):  # pragma: no cover - frame-only callers have no step context.
            raise UnsupportedBmcQuery(
                "event(..., current) needs a transition step context."
            )
        return current_step
    if isinstance(selector, bool) or not isinstance(
        selector, int
    ):  # pragma: no cover - binder validates selectors.
        raise BmcBuildError("Invalid step selector: %r." % (selector,))
    if (
        selector < 0 or selector >= bound
    ):  # pragma: no cover - binder validates selectors.
        raise BmcBuildError("Step selector out of range: %r." % selector)
    return (
        selector  # pragma: no cover - relation callers currently use frame predicates.
    )


#: Operation label recorded on query definedness constraints, by error kind.
_QUERY_OPERATIONS = {
    "division_by_zero": "division",
    "modulo_by_zero": "division",
    "zero_negative_power": "power",
    "complex_result": "power",
    "math_domain": "sqrt",
}


@dataclass(frozen=True)
class _QueryScope:
    symbols: "BmcTraceSymbols"
    frame_index: int
    step_index: Optional[int]
    call_count_lowerer: Optional[_CallCountLowerer]


def _query_ir(expr) -> ir.Expr:
    """Translate an FBMCQ expression into the shared IR; atoms become host atoms."""
    if isinstance(expr, (IntLiteral, FloatLiteral, BoolLiteral)):
        return ir.Literal("q", expr, expr.value)
    if isinstance(expr, (NameRef, FrameVar)):
        return ir.Symbol("q", expr, expr.name)
    if isinstance(expr, MathConst):
        return ir.Literal("q", expr, {"pi": math.pi, "E": math.e, "tau": math.tau}[expr.name])
    if isinstance(expr, NumUnaryOp):
        return ir.Unary("q", expr, "unary" + expr.op, _query_ir(expr.operand))
    if isinstance(expr, CondUnaryOp):
        return ir.Unary("q", expr, expr.op, _query_ir(expr.operand))
    if isinstance(expr, (NumBinaryOp, NumericComparison, CondBinaryOp)):
        return ir.Binary("q", expr, expr.op, _query_ir(expr.left), _query_ir(expr.right))
    if isinstance(expr, (NumConditionalOp, CondConditionalOp)):
        return ir.Conditional(
            "q",
            expr,
            _query_ir(expr.condition),
            _query_ir(expr.if_true),
            _query_ir(expr.if_false),
        )
    if isinstance(expr, UFuncCall):
        return ir.Call("q", expr, expr.func, (_query_ir(expr.operand),))
    if isinstance(expr, Called):
        # ``called(f)`` is ``call_count(f) >= 1``; the comparison keeps its
        # catalog semantics.
        count = CallCount(expr.call_filter)
        return ir.Binary(
            "q",
            expr,
            ">=",
            ir.HostAtom("q", expr, "fbmcq.call_count", count),
            ir.Literal("q", expr, 1),
        )
    keys = {
        Cycle: "fbmcq.cycle",
        CallCount: "fbmcq.call_count",
        Active: "fbmcq.active",
        Terminated: "fbmcq.terminated",
        Event: "fbmcq.event",
        Case: "fbmcq.case",
    }
    return ir.HostAtom("q", expr, keys[type(expr)], expr)


class _QueryInterpretation(SymbolicInterpretation):
    """Symbolic interpretation of FBMCQ expressions over one trace frame."""

    def symbol(self, node, env: _QueryScope, ctx):
        return env.symbols.resolve_query_value(env.frame_index, env.step_index, node.reference)

    def host_atom(self, node, args, env: _QueryScope, ctx):
        expr, symbols = node.payload, env.symbols
        if node.key == "fbmcq.cycle":
            return z3.IntVal(env.frame_index)
        if node.key == "fbmcq.call_count":
            if env.call_count_lowerer is None:
                raise UnsupportedBmcQuery(
                    "%s needs property call-record context."
                    % ("called()" if isinstance(node.origin, Called) else "call_count()")
                )
            return env.call_count_lowerer(expr, env.frame_index, env.step_index)
        if node.key == "fbmcq.active":
            frame = _resolve_frame(expr.frame, env.frame_index, symbols.domain.bound)
            return symbols.active_state(frame, expr.state_path)
        if node.key == "fbmcq.terminated":
            frame = _resolve_frame(expr.frame, env.frame_index, symbols.domain.bound)
            return symbols.frame_state(frame) == z3.IntVal(STATE_TERMINATE_ID)
        if node.key == "fbmcq.event":  # pragma: no cover - environment assumptions lower event atoms separately.
            step = _resolve_step(expr.selector, env.step_index, symbols.domain.bound)
            return symbols.event_input(step, symbols.domain.event_by_path(expr.event_path).path)
        # fbmcq.case; the objective compiler owns case atoms.
        step = _resolve_step(expr.frame, env.step_index, symbols.domain.bound)  # pragma: no cover
        return symbols.case_selector(step, expr.label)  # pragma: no cover

    def decide(self, condition, node, ctx, role):
        # Query lowering runs no solver; literal conditions still select
        # their branch without building the other one.
        if z3.is_true(condition) or (z3.is_not(condition) and z3.is_false(condition.arg(0))):
            return True
        if z3.is_false(condition) or (z3.is_not(condition) and z3.is_true(condition.arg(0))):
            return False
        return None


_QUERY = _QueryInterpretation()


def _query_label(expr) -> str:
    kind = "numeric" if isinstance(expr, _NUMERIC_QUERY_NODES) else "condition"
    return "BMC %s expression %s" % (kind, expr)


_NUMERIC_QUERY_NODES = (
    IntLiteral,
    FloatLiteral,
    NameRef,
    FrameVar,
    Cycle,
    CallCount,
    MathConst,
    NumUnaryOp,
    NumBinaryOp,
    NumConditionalOp,
    UFuncCall,
)


def _lower_query_expr(
    expr,
    symbols: "BmcTraceSymbols",
    frame_index: int,
    step_index: Optional[int],
    call_count_lowerer: Optional[_CallCountLowerer],
    numeric: bool,
) -> _LoweredValue:
    label = _query_label(expr)
    scope = _QueryScope(symbols, frame_index, step_index, call_count_lowerer)
    session = SymbolicSession()
    try:
        value, _ = translate(_query_ir(expr), scope, session, _QUERY)
    except SymbolicFailure as err:
        # SymbolicFailure: the query uses an operation without an exact
        # encoding, such as a bitwise operator or a transcendental function.
        raise UnsupportedBmcQuery(_query_failure_message(err)) from err
    value = _expect_arith(value, label) if numeric else _expect_bool(value, label)
    return _LoweredValue(
        value,
        tuple(
            DomainConstraint(
                fact.constraint,
                DomainSource(
                    label=_query_label(fact.node.origin),
                    operation=_QUERY_OPERATIONS.get(fact.kind),
                ),
                kind=fact.kind,
            )
            for fact in session.definedness
        ),
    )


def _query_failure_message(err: SymbolicFailure) -> str:
    node = err.node
    if isinstance(node, ir.Call):
        return "%s uses unsupported function %r." % (_query_label(node.origin), node.func)
    if isinstance(node, ir.Binary):
        return "%s is unsupported for operator %s: %s" % (
            _query_label(node.origin),
            node.op,
            err.reason,
        )
    # The binder rejects every query failure except an unsupported function
    # or operator before lowering.
    return "BMC query expression is unsupported: %s" % (err.reason,)  # pragma: no cover


def _lower_bmc_num_expr(
    expr: BmcNumExpr,
    symbols: "BmcTraceSymbols",
    *,
    frame_index: int,
    step_index: Optional[int] = None,
    call_count_lowerer: Optional[_CallCountLowerer] = None,
) -> _LoweredValue:
    return _lower_query_expr(expr, symbols, frame_index, step_index, call_count_lowerer, True)


def _lower_bmc_cond_expr(
    expr: BmcCondExpr,
    symbols: "BmcTraceSymbols",
    *,
    frame_index: int,
    step_index: Optional[int] = None,
    call_count_lowerer: Optional[_CallCountLowerer] = None,
) -> _LoweredValue:
    return _lower_query_expr(expr, symbols, frame_index, step_index, call_count_lowerer, False)


def _translate_model_expr(expr: Expr, env: Mapping[str, _Z3Expr], label: str):
    result = translate_expr_domain(
        expr,
        dict(env),
        source=DomainSource(label=label),
        prune_unreachable=True,
    )
    _raise_expr_failure(result, label)
    if (
        result.z3_expr is None
    ):  # pragma: no cover - failures return through _raise_expr_failure.
        raise _internal_bmc_error("expression %s translated without a value." % label)
    return result


@dataclass(frozen=True)
class _CaseLowering:
    case: CycleCase
    guard_terms: Mapping[str, z3.BoolRef]
    guard_definedness: Mapping[str, Tuple[DomainConstraint, ...]]
    final_env: Mapping[str, z3.ArithRef]
    definedness_constraints: Tuple[DomainConstraint, ...]
    call_records: Tuple[BmcAbstractCallRecord, ...] = ()
    region_terms: Mapping[str, z3.BoolRef] = field(default_factory=dict)
    region_definedness: Mapping[str, Tuple[DomainConstraint, ...]] = field(
        default_factory=dict
    )
    priority_first: bool = False


def _only_acceptances(template: BoolTemplate) -> bool:
    """Return whether a condition is made of acceptance atoms and nothing else."""
    if template.kind == "atom":
        return template.name is not None and template.name.startswith(
            _ACCEPTED_ATOM_PREFIX
        )
    return (
        template.kind in ("not", "and", "or")
        and bool(template.operands)
        and all(_only_acceptances(item) for item in template.operands)
    )


class _AcceptanceMemo:
    """Lowered priority masks of one acceptance scope, kept by template.

    A priority mask is made of acceptance atoms and nothing else, so what it
    lowers to depends on the acceptance lookup of its scope and on no single
    path.  The expander hands every path that branches off below the same
    candidate the very same mask object, and each such mask lists the paths of
    all the candidates ranked above it; lowered once per path, a choice with
    ``k`` paths cost ``O(k**2)`` term constructions.  Kept here, each mask is
    lowered once per scope and every path gets the same terms back, so the
    formula does not change.

    A memo is only valid for one acceptance lookup: the lowered value of an
    acceptance atom is the lookup's, and two scopes gate it differently.  The
    templates are kept alongside their results, so the ids used as keys cannot
    be reused while the memo lives.
    """

    __slots__ = ("_only", "_lowered")

    def __init__(self) -> None:
        self._only: Dict[int, Tuple[bool, BoolTemplate]] = {}
        self._lowered: Dict[int, Tuple[_LoweredBoolTemplate, BoolTemplate]] = {}

    def only_acceptances(self, template: BoolTemplate) -> bool:
        """Return :func:`_only_acceptances` of ``template``, opening each node once."""
        key = id(template)
        found = self._only.get(key)
        if found is None:
            if template.kind == "atom":
                value = template.name is not None and template.name.startswith(
                    _ACCEPTED_ATOM_PREFIX
                )
            else:
                value = (
                    template.kind in ("not", "and", "or")
                    and bool(template.operands)
                    and all(self.only_acceptances(item) for item in template.operands)
                )
            found = (value, template)
            self._only[key] = found
        return found[0]

    def lowered(self, template: BoolTemplate) -> Optional[_LoweredBoolTemplate]:
        """Return the lowered value kept for ``template``, or ``None``."""
        found = self._lowered.get(id(template))
        return None if found is None else found[0]

    def keep(
        self, template: BoolTemplate, value: _LoweredBoolTemplate
    ) -> _LoweredBoolTemplate:
        """Keep the lowered value of ``template`` and return it."""
        self._lowered[id(template)] = (value, template)
        return value


def _guarded_domain_constraints(
    guard: z3.BoolRef,
    constraints: Sequence[DomainConstraint],
) -> Tuple[DomainConstraint, ...]:
    if z3.is_true(guard):
        return tuple(constraints)
    return tuple(
        DomainConstraint(implies_term(guard, item.constraint), item.source, item.kind)
        for item in constraints
    )


def _append_guarded_constraints(
    target: List[DomainConstraint],
    guard: z3.BoolRef,
    constraints: Sequence[DomainConstraint],
) -> None:
    target.extend(_guarded_domain_constraints(guard, constraints))


def _lowered_key(subject: object, env: Mapping[str, _Z3Expr], *extra: object):
    """Name one lowering by its subject and the value objects it reads.

    The cases of a source state lower the same guards and the same action
    blocks over the same values, and the runtime-error sites lower them once
    more.  Lowering is a function of the subject and of those values, so the
    result of the first one serves the others.  Values are recognised by the
    Python object: a lowering hands its result on as objects, so a later block
    of the same path meets the same ones again.  Whoever stores under the key
    keeps the subject and the values alive, so no id is reused meanwhile.
    """
    return (id(subject), tuple(env), tuple(map(id, env.values()))) + tuple(
        map(id, extra)
    )


def _relabelled(
    items: Sequence[DomainConstraint], old: str, new: str
) -> Optional[Tuple[DomainConstraint, ...]]:
    """Return ``items`` with source label ``old`` replaced by ``new``.

    ``None`` means an item carries some other label, so the items cannot be
    handed to a place that words its labels differently.
    """
    if old == new:
        return tuple(items)
    renamed = []
    for item in items:
        # A lowering is stored with the label its constraints carry, so a
        # constraint without that label means the entry cannot be reworded.
        if (
            item.source is None or item.source.label != old
        ):  # pragma: no cover - a stored lowering carries the label it was stored under.
            return None
        renamed.append(
            DomainConstraint(
                item.constraint, replace(item.source, label=new), item.kind
            )
        )
    return tuple(renamed)


def _lower_guard_requirement(
    guard: GuardRequirement,
    env: Mapping[str, _Z3Expr],
    constraints: Sequence[DomainConstraint],
    where: str,
    terms: Optional["_StepTerms"] = None,
) -> Tuple[z3.BoolRef, Tuple[DomainConstraint, ...]]:
    label = "guard %s in %s" % (guard.requirement_id, where)
    key = entry = None
    if terms is not None:
        key = _lowered_key(guard.expr, env)
        entry = terms.lowered.get(key)
    own = None
    if entry is not None:
        own = _relabelled(entry[1], entry[2], label)
    if own is not None:
        value = entry[0]
    else:
        warned = power_warning_count()
        result = _translate_model_expr(guard.expr, env, label)
        value, own = result.z3_expr, result.definedness_constraints
        if key is not None and entry is None and power_warning_count() == warned:
            # The entry holds the expression and the values so that the ids in
            # its key stay theirs.  A translation that warned is not kept: it
            # has to run, and warn, wherever it is asked for.
            terms.lowered[key] = (value, own, label, guard.expr, tuple(env.values()))
    guard_expr = _expect_bool(value, label)
    if (
        guard.polarity == "negative"
    ):  # pragma: no cover - current expander emits positive guard requirements.
        guard_expr = z3.Not(guard_expr)
    elif (
        guard.polarity != "positive"
    ):  # pragma: no cover - GuardRequirement validates polarity.
        raise _internal_bmc_error("unknown guard polarity %r." % guard.polarity)
    return guard_expr, (*constraints, *own)


_RUNTIME_ROLE_TO_STAGE = {
    "state_enter": "enter",
    "state_exit": "exit",
    "leaf_during": "during",
    "plain_during_before": "during",
    "plain_during_after": "during",
    "aspect_during_before": "during",
    "aspect_during_after": "during",
    "transition_effect": "during",
}


def _stage_from_runtime_role(role: str) -> str:
    try:
        return _RUNTIME_ROLE_TO_STAGE[role]
    except KeyError as err:
        # KeyError: forged ActionBlock-like inputs can bypass the public
        # ActionBlock runtime-role validation and reach this private helper.
        raise BmcBuildError("unknown action runtime role %r." % role) from err


def _block_label(block: ActionBlock, where: str) -> str:
    return "action block %s in %s" % (block.runtime_role, where)


def _writeback_source(name: str, block: ActionBlock, where: str) -> DomainSource:
    return DomainSource(
        label="writeback of %s after action block %s in %s"
        % (name, block.runtime_role, where)
    )


def _execute_action_block(
    block: ActionBlock,
    env: Mapping[str, _Z3Expr],
    where: str,
    persistent_names: Sequence[str],
    cone_slice: Optional[ConeSlice] = None,
    int_names: Sequence[str] = (),
    terms: Optional["_StepTerms"] = None,
) -> Tuple[
    Mapping[str, z3.ArithRef],
    Tuple[DomainConstraint, ...],
    Tuple[BmcAbstractCallRecord, ...],
]:
    if block.is_abstract:
        action_name = block.action_name
        if action_name is None:
            return dict(env), (), ()
        stage = _stage_from_runtime_role(block.runtime_role)
        snapshot = {
            name: _expect_arith(
                value, "call snapshot %s in %s" % (name, where)
            )
            for name, value in env.items()
            if name in persistent_names
        }
        record = BmcAbstractCallRecord(
            0,
            action_name,
            stage,
            block.runtime_role,
            block.execution_state_path or block.owner_state_path,
            block.active_leaf_path or block.owner_state_path,
            block.named_ref,
            snapshot,
            block.owner_state_path if block.stack_states is not None else None,
            block.stack_states,
        )
        return dict(env), (), (record,)
    key = entry = None
    if terms is not None:
        key = _lowered_key(block, env, cone_slice, int_names)
        entry = terms.lowered.get(key)
        if entry is not None:
            executed = _relabelled(entry[1], entry[3], _block_label(block, where))
            written = tuple(
                DomainConstraint(
                    item.constraint, _writeback_source(name, block, where), item.kind
                )
                for name, item in entry[2]
            )
            if executed is not None:  # pragma: no branch - see _relabelled.
                return dict(entry[0]), executed + written, ()
    warned = power_warning_count()
    execution = execute_operations_domain(
        list(
            slice_operations(block.operations, cone_slice)
            if cone_slice is not None
            else block.operations
        ),
        dict(env),
        source=DomainSource(label=_block_label(block, where)),
        prune_unreachable=True,
    )
    if execution.failure is not None:
        failure = execution.failure
        message = _failure_message(
            failure.kind,
            failure.reason,
            "action block %s in %s" % (block.runtime_role, where),
        )
        raise UnsupportedBmcQuery(message)
    definedness = list(execution.definedness_constraints)
    written = []
    for name in int_names:
        value = execution.env[name]
        if is_int_term(value):
            continue
        # The runtime normalizes persistent variables after every block; an
        # int variable rejects a non-integral value with a writeback error.
        # Once that is ruled out the value equals its integer, so it stays as
        # computed and the assignment keeps the shape provenance reads.
        written.append(
            (
                name,
                DomainConstraint(
                    z3.IsInt(value),
                    _writeback_source(name, block, where),
                    kind="writeback_non_integral",
                ),
            )
        )
    if key is not None and entry is None and power_warning_count() == warned:
        # The entry holds the block, the values, the slice and the names so
        # that the ids in its key stay theirs.  An execution that warned is not
        # kept: it has to run, and warn, wherever it is asked for.
        terms.lowered[key] = (
            dict(execution.env),
            tuple(definedness),
            tuple(written),
            _block_label(block, where),
            block,
            tuple(env.values()),
            cone_slice,
            int_names,
        )
    definedness.extend(item for _name, item in written)
    return dict(execution.env), tuple(definedness), ()


def _prepare_case_lowering(
    case: CycleCase,
    pre_env: Mapping[str, _Z3Expr],
    persistent_names: Sequence[str],
    cone_slice: Optional[ConeSlice] = None,
    int_names: Sequence[str] = (),
    terms: Optional["_StepTerms"] = None,
) -> _CaseLowering:
    guards_by_anchor: Dict[int, List[GuardRequirement]] = {}
    for guard in case.guard_requirements:
        guards_by_anchor.setdefault(guard.after_action_block_index, []).append(guard)
    env = dict(pre_env)
    guard_terms: Dict[str, z3.BoolRef] = {}
    guard_definedness: Dict[str, Tuple[DomainConstraint, ...]] = {}
    definedness: List[DomainConstraint] = []
    call_records: List[BmcAbstractCallRecord] = []
    for anchor in range(len(case.action_blocks) + 1):
        for guard in sorted(
            guards_by_anchor.get(anchor, ()), key=lambda item: item.requirement_id
        ):
            term, new_definedness = _lower_guard_requirement(
                guard, env, definedness, "case %s" % case.label, terms
            )
            guard_terms[guard.requirement_id] = term
            guard_definedness[guard.requirement_id] = tuple(new_definedness)
            definedness = list(new_definedness)
        if anchor < len(case.action_blocks):
            env, block_definedness, block_call_records = _execute_action_block(
                case.action_blocks[anchor],
                env,
                "case %s" % case.label,
                persistent_names,
                cone_slice,
                int_names,
                terms,
            )
            definedness.extend(block_definedness)
            for record in block_call_records:
                call_records.append(
                    BmcAbstractCallRecord(
                        len(call_records),
                        record.action_name,
                        record.stage,
                        record.role,
                        record.state_path,
                        record.active_leaf_path,
                        record.named_ref,
                        record.snapshot,
                        record.scope_path,
                        record.stack_states,
                    )
                )
    return _CaseLowering(
        case=case,
        guard_terms=guard_terms,
        guard_definedness=guard_definedness,
        final_env=env,
        definedness_constraints=tuple(definedness),
        call_records=tuple(call_records),
    )


class _StepTerms:
    """Terms that the cases of one step build over and over.

    A priority mask folds the accepted cases ranked above a candidate, so the
    masks of later candidates repeat the folds of earlier ones, and every case
    of a source state compares the frame state with the same id.  Z3 returns
    the same term for the same operands, so each is built once and handed out
    again.  A fold is recognised by its operand objects, which the entry keeps
    alive; a pair that was not seen before is simply built.
    """

    __slots__ = ("true", "false", "_folds", "_state_terms", "lowered")

    def __init__(self) -> None:
        self.true = z3.BoolVal(True)
        self.false = z3.BoolVal(False)
        self._folds: Dict[Tuple[bool, int, int], Tuple[Any, ...]] = {}
        self._state_terms: Dict[Tuple[int, int], z3.BoolRef] = {}
        #: Guards and action blocks already lowered in this step, by what was
        #: lowered and the values it was lowered over; see :func:`_lowered_key`.
        self.lowered: Dict[Tuple[Any, ...], Tuple[Any, ...]] = {}

    def conj(self, left: z3.BoolRef, right: z3.BoolRef) -> z3.BoolRef:
        """Return ``z3.And(left, right)``."""
        key = (True, id(left), id(right))
        entry = self._folds.get(key)
        if entry is None:
            entry = (and_terms((left, right)), left, right)
            self._folds[key] = entry
        return entry[0]

    def disj(self, left: z3.BoolRef, right: z3.BoolRef) -> z3.BoolRef:
        """Return ``z3.Or(left, right)``."""
        key = (False, id(left), id(right))
        entry = self._folds.get(key)
        if entry is None:
            entry = (or_terms((left, right)), left, right)
            self._folds[key] = entry
        return entry[0]

    def state_is(
        self, symbols: "BmcTraceSymbols", frame_index: int, state_id: int
    ) -> z3.BoolRef:
        """Return ``symbols.frame_state(frame_index) == z3.IntVal(state_id)``."""
        key = (frame_index, state_id)
        term = self._state_terms.get(key)
        if term is None:
            term = eq_term(symbols.frame_state(frame_index), int_term(state_id))
            self._state_terms[key] = term
        return term


def _lower_bool_template(
    template: BoolTemplate,
    lowering: _CaseLowering,
    accepted_lookup,
    active: Set[str],
    symbols: BmcTraceSymbols,
    step_index: int,
    terms: Optional[_StepTerms] = None,
    memo: Optional[_AcceptanceMemo] = None,
) -> _LoweredBoolTemplate:
    """Lower a case condition, reusing the priority masks ``memo`` already holds.

    ``memo`` must belong to the scope of ``accepted_lookup``; see
    :class:`_AcceptanceMemo`.  Without one every node is lowered where it
    occurs.
    """
    if terms is None:
        terms = _StepTerms()
    if (
        memo is not None
        and template.kind in ("not", "and", "or")
        and memo.only_acceptances(template)
    ):
        found = memo.lowered(template)
        if found is not None:
            return found
        return memo.keep(
            template,
            _lower_bool_node(
                template,
                lowering,
                accepted_lookup,
                active,
                symbols,
                step_index,
                terms,
                memo,
            ),
        )
    return _lower_bool_node(
        template, lowering, accepted_lookup, active, symbols, step_index, terms, memo
    )


def _lower_bool_node(
    template: BoolTemplate,
    lowering: _CaseLowering,
    accepted_lookup,
    active: Set[str],
    symbols: BmcTraceSymbols,
    step_index: int,
    terms: _StepTerms,
    memo: Optional[_AcceptanceMemo],
) -> _LoweredBoolTemplate:
    if template.kind == "true":
        return _LoweredBoolTemplate(terms.true)
    if (
        template.kind == "false"
    ):  # pragma: no cover - false macro paths are pruned before lowering.
        return _LoweredBoolTemplate(terms.false)
    if template.kind == "not":
        operand = _lower_bool_template(
            template.operands[0],
            lowering,
            accepted_lookup,
            active,
            symbols,
            step_index,
            terms,
            memo,
        )
        return _LoweredBoolTemplate(
            not_term(operand.expr), operand.definedness_constraints
        )
    if template.kind == "and":
        expr = terms.true
        definedness: List[DomainConstraint] = []
        operands = template.operands
        if lowering.priority_first:
            # The candidates that rank higher are tried, and may be taken,
            # before anything this path evaluates, so what a guard of this path
            # requires to be defined only matters where they were not taken.
            only = _only_acceptances if memo is None else memo.only_acceptances
            operands = tuple(sorted(operands, key=lambda item: 0 if only(item) else 1))
        for item in operands:
            lowered = _lower_bool_template(
                item,
                lowering,
                accepted_lookup,
                active,
                symbols,
                step_index,
                terms,
                memo,
            )
            if lowered.definedness_constraints:
                _append_guarded_constraints(
                    definedness, expr, lowered.definedness_constraints
                )
            expr = terms.conj(expr, lowered.expr)
        return _LoweredBoolTemplate(expr, tuple(definedness))
    if template.kind == "or":
        expr = terms.false
        definedness = []
        for item in template.operands:
            lowered = _lower_bool_template(
                item,
                lowering,
                accepted_lookup,
                active,
                symbols,
                step_index,
                terms,
                memo,
            )
            if lowered.definedness_constraints:
                _append_guarded_constraints(
                    definedness, not_term(expr), lowered.definedness_constraints
                )
            expr = terms.disj(expr, lowered.expr)
        return _LoweredBoolTemplate(expr, tuple(definedness))
    if template.kind == "atom":
        atom = template.name
        if atom is None:  # pragma: no cover - BoolTemplate validates atom names.
            raise _internal_bmc_error("BoolTemplate atom has no name.")
        if atom.startswith(_EVENT_ATOM_PREFIX):
            return _LoweredBoolTemplate(
                symbols.event_input(step_index, atom[len(_EVENT_ATOM_PREFIX) :])
            )
        if atom.startswith(_GUARD_ATOM_PREFIX):
            guard_id = atom[len(_GUARD_ATOM_PREFIX) :]
            try:
                return _LoweredBoolTemplate(
                    lowering.guard_terms[guard_id],
                    lowering.guard_definedness[guard_id],
                )
            except KeyError as err:  # pragma: no cover - macro validation pairs guard atoms and requirements.
                # KeyError: macro validation should have guaranteed that guard
                # atoms have matching guard requirements.
                raise _internal_bmc_error("missing guard term %r." % guard_id) from err
        if atom.startswith(_ACCEPTED_ATOM_PREFIX):
            label = atom[len(_ACCEPTED_ATOM_PREFIX) :]
            return accepted_lookup(label, active)
        if atom.startswith(_REGION_ATOM_PREFIX):
            try:
                return _LoweredBoolTemplate(
                    lowering.region_terms[atom],
                    lowering.region_definedness.get(atom, ()),
                )
            except KeyError as err:  # pragma: no cover - the region builder supplies every term.
                # KeyError: a region atom needs a term that the region relation
                # builder supplies for every case that carries one.
                raise _internal_bmc_error("missing region term %r." % atom) from err
        raise BmcBuildError(  # pragma: no cover - BoolTemplate atom namespace is validated by macro contract.
            "Unsupported macro condition atom namespace: %r." % atom
        )
    raise _internal_bmc_error(  # pragma: no cover - BoolTemplate validates kinds.
        "unsupported BoolTemplate kind %r." % template.kind
    )


def _build_case_relation(
    step_index: int,
    symbols: BmcTraceSymbols,
    lowering: _CaseLowering,
    antecedents: Mapping[str, _LoweredBoolTemplate],
    cone_slice: Optional[ConeSlice],
    terms: _StepTerms,
) -> BmcCaseRelation:
    case = lowering.case
    selector = symbols.case_selector(step_index, case.label)
    source_guard = terms.state_is(symbols, step_index, case.source_state_id)
    condition = antecedents[case.label].expr
    antecedent = _and((source_guard, condition))
    post_constraints: List[z3.ExprRef] = [
        terms.state_is(symbols, step_index + 1, case.target_state_id)
    ]
    if case.kind == "absorb":
        post_constraints.extend(
            not_term(symbols.event_input(step_index, event.path))
            for event in symbols.domain.events
        )
    post_var_exprs = {}
    persistent_names = symbols.domain.persistent_variable_names
    for var in symbols.domain.variables:
        if var.name not in persistent_names:
            continue
        if cone_slice is not None and var.name in cone_slice.dropped_variables:
            continue
        try:
            value = lowering.final_env[var.name]
        except (
            KeyError
        ) as err:  # pragma: no cover - operation executor preserves visible names.
            # KeyError: execute_operations_domain must preserve every variable
            # visible in the incoming persistent environment.
            raise _internal_bmc_error(
                "case %s did not produce a post expression for %s."
                % (case.label, var.name)
            ) from err
        if not isinstance(value, z3.ArithRef):  # pragma: no cover - see _expect_arith.
            _expect_arith(
                value, "post variable %s for case %s" % (var.name, case.label)
            )
        arith_value = value
        post_var_exprs[var.name] = arith_value
        post_constraints.append(
            eq_term(symbols.frame_var(step_index + 1, var.name), arith_value)
        )
    definedness_constraints = (
        *antecedents[case.label].definedness_constraints,
        *lowering.definedness_constraints,
    )
    post_constraints.extend(_domain_constraints_exprs(definedness_constraints))
    consequent = _and(post_constraints)
    implication = implies_term(antecedent, consequent)
    selector_constraint = eq_term(selector, antecedent)
    return BmcCaseRelation(
        step_index=step_index,
        case=case,
        selector=selector,
        antecedent=antecedent,
        consequent=consequent,
        implication=implication,
        selector_constraint=selector_constraint,
        post_var_exprs=post_var_exprs,
        guard_terms=lowering.guard_terms,
        definedness_constraints=definedness_constraints,
        call_records=lowering.call_records,
    )


def _build_step_relation(
    step_index: int,
    symbols: BmcTraceSymbols,
    formals: Sequence[MacroStepFormal],
    cone_slice: Optional[ConeSlice] = None,
) -> BmcStepRelation:
    case_list = [case for formal in formals for case in formal.cases]
    if len({case.label for case in case_list}) != len(
        case_list
    ):  # pragma: no cover - macro labels are unique.
        raise _internal_bmc_error("duplicate case labels in step %d." % step_index)
    pre_env = dict(symbols.frame_vars[step_index])
    pre_env.update(symbols.step_inputs[step_index])
    pre_env.update(symbols.parameters)
    int_names = tuple(
        name
        for name in symbols.domain.persistent_variable_names
        if name in symbols.frame_vars[step_index]
        and is_int_term(symbols.frame_vars[step_index][name])
        and (cone_slice is None or name not in cone_slice.dropped_variables)
    )
    terms = _StepTerms()
    persistent_names = symbols.domain.persistent_variable_names
    lowerings = {
        case.label: _prepare_case_lowering(
            case,
            pre_env,
            persistent_names,
            cone_slice,
            int_names,
            terms,
        )
        for case in case_list
    }
    condition_cache: Dict[str, _LoweredBoolTemplate] = {}
    # Priority masks name the same accepted cases over and over; each one is
    # lowered once per step instead of once per occurrence.
    accepted_cache: Dict[str, _LoweredBoolTemplate] = {}
    memo = _AcceptanceMemo()

    def accepted_lookup(label: str, active: Set[str]) -> _LoweredBoolTemplate:
        if label in accepted_cache:
            return accepted_cache[label]
        if (
            label not in lowerings
        ):  # pragma: no cover - macro validation keeps accepted labels local.
            raise _internal_bmc_error(
                "accepted atom references unknown case label %r in step %d."
                % (label, step_index)
            )
        accepted_case = lowerings[label].case
        source_guard = terms.state_is(
            symbols, step_index, accepted_case.source_state_id
        )
        condition = condition_for(label, active)
        accepted_cache[label] = _LoweredBoolTemplate(
            _and((source_guard, condition.expr)),
            _guarded_domain_constraints(
                source_guard, condition.definedness_constraints
            ),
        )
        return accepted_cache[label]

    def condition_for(label: str, active: Set[str]) -> _LoweredBoolTemplate:
        if label in condition_cache:
            return condition_cache[label]
        if (
            label in active
        ):  # pragma: no cover - macro validation rejects recursive accepted dependencies.
            raise _internal_bmc_error(
                "recursive accepted-case dependency while lowering %r." % label
            )
        active.add(label)
        lowering = lowerings[label]
        value = _lower_bool_template(
            lowering.case.condition,
            lowering,
            accepted_lookup,
            active,
            symbols,
            step_index,
            terms,
            memo,
        )
        active.remove(label)
        condition_cache[label] = value
        return value

    for case in case_list:
        condition_for(case.label, set())

    relations = tuple(
        _build_case_relation(
            step_index,
            symbols,
            lowerings[case.label],
            condition_cache,
            cone_slice,
            terms,
        )
        for case in case_list
    )
    delta_flag = symbols.delta_flag(step_index)
    gamma_flag = symbols.gamma_flag(step_index)
    delta_constraint = eq_term(
        delta_flag,
        _or(
            relation.antecedent
            for relation in relations
            if relation.case.kind == "delta"
        ),
    )
    gamma_constraint = eq_term(
        gamma_flag,
        _or(
            relation.antecedent
            for relation in relations
            if relation.case.kind == "fallback"
        ),
    )
    progress_mutex_constraint = not_term(and_terms((delta_flag, gamma_flag)))
    formula = _and(
        tuple(item.formula for item in relations)
        + (delta_constraint, gamma_constraint, progress_mutex_constraint)
    )
    # A core whose slice dropped variables also dropped operations, so it
    # cannot locate runtime errors; the runtime-safety check builds the
    # unsliced core instead.
    runtime_error_sites = (
        ()
        if cone_slice is not None and cone_slice.dropped_variables
        else tuple(
            site
            for formal in formals
            for site in _point_error_sites(
                formal,
                step_index,
                symbols,
                pre_env,
                int_names,
                accepted_lookup,
                terms,
                memo,
            )
        )
    )
    return BmcStepRelation(
        step_index=step_index,
        formals=tuple(formals),
        case_relations=relations,
        formula=formula,
        delta_constraint=delta_constraint,
        gamma_constraint=gamma_constraint,
        progress_mutex_constraint=progress_mutex_constraint,
        runtime_error_sites=runtime_error_sites,
    )


def _step_symbols(
    symbols: BmcTraceSymbols, step_index: int, labels: Sequence[str] = ()
) -> List[z3.ExprRef]:
    """Return every allocated symbol that belongs to one step, in a fixed order.

    A step reads the frame it starts from and its own inputs, events and flags,
    and writes the frame it leads to.  The order only depends on the domain, so
    the symbols of two steps line up one to one.

    :param symbols: Symbols of the trace.
    :type symbols: BmcTraceSymbols
    :param step_index: Step whose symbols are listed.
    :type step_index: int
    :param labels: Labels of the cases whose selectors belong to the step,
        defaults to ``()``.
    :type labels: Sequence[str], optional
    :return: Symbols of the step.
    :rtype: List[z3.ExprRef]
    """
    row: List[z3.ExprRef] = []
    for frame_index in (step_index, step_index + 1):
        row.append(symbols.frame_states[frame_index])
        row.extend(symbols.frame_vars[frame_index].values())
        if symbols.region_positions:
            row.extend(symbols.region_positions[frame_index].values())
    row.extend(symbols.step_inputs[step_index].values())
    row.extend(symbols.event_inputs[step_index].values())
    row.append(symbols.delta_flags[step_index])
    row.append(symbols.gamma_flags[step_index])
    selectors = symbols.case_selectors[step_index]
    row.extend(selectors[label] for label in labels)
    return row


def _same_tracked_groups(
    left: Sequence[BmcTrackedConstraint], right: Sequence[BmcTrackedConstraint]
) -> bool:
    """Return whether two ledgers hold the same groups over the same terms."""
    return len(left) == len(right) and all(
        type(one) is type(other)
        and one.stable_id == other.stable_id
        and one.stage == other.stage
        and one.category == other.category
        and one.source_ref == other.source_ref
        and type(one.refs) is type(other.refs)
        and list(one.refs.items()) == list(other.refs.items())
        and len(one.expressions) == len(other.expressions)
        and all(a.eq(b) for a, b in zip(one.expressions, other.expressions))
        for one, other in zip(left, right)
    )


def _instantiation_mismatch(  # pragma: no cover - only a defect in the template reaches it
    step_index: int, found: str
) -> BmcBuildError:
    return _internal_bmc_error(
        "step %d instantiated from a template differs from the step lowered "
        "directly at %s." % (step_index, found)
    )


def _build_step_relations(
    symbols: BmcTraceSymbols,
    formals_by_step: Sequence[Sequence[MacroStepFormal]],
    cone_slice: Optional[ConeSlice],
) -> Tuple[Tuple[BmcStepRelation, ...], Optional[int]]:
    """Lower every step, instantiating the steps that repeat an earlier one.

    The first step starts from the initial source.  Every later step starts
    from the same recurrence sources, so the second step is lowered once and
    the steps after it are that relation over the symbols of their own frames.
    When the lowered step cannot serve as a template every step is lowered.

    :param symbols: Symbols of the trace.
    :type symbols: BmcTraceSymbols
    :param formals_by_step: Formals of every step.
    :type formals_by_step: Sequence[Sequence[pyfcstm.bmc.macro.MacroStepFormal]]
    :param cone_slice: Slice that dropped variables, or ``None``.
    :type cone_slice: Optional[pyfcstm.bmc.slicing.ConeSlice]
    :return: Lowered relation of every step, and the index of the step every
        later step was instantiated from, or ``None`` when each was lowered.
    :rtype: Tuple[Tuple[BmcStepRelation, ...], Optional[int]]
    """
    mode = step_instantiation_mode()
    steps: List[BmcStepRelation] = []
    template: Optional[StepTemplate] = None
    template_formals: Optional[Sequence[MacroStepFormal]] = None
    labels: Tuple[str, ...] = ()
    last = len(formals_by_step) - 1
    for step_index, formals in enumerate(formals_by_step):
        if template is not None and formals is template_formals:
            step, formulas = template.instantiate(
                step_index, _step_symbols(symbols, step_index, labels)
            )
            for relation, formula in zip(step.case_relations, formulas):
                # The conjunction every case caches came with the template.
                object.__setattr__(relation, "_formula", formula)
            if must_check_step(mode, step_index, template.step_index + 1, last):
                direct = _build_step_relation(step_index, symbols, formals, cone_slice)
                found = first_difference(
                    (step, formulas),
                    (direct, tuple(item.formula for item in direct.case_relations)),
                    "step",
                )
                if (
                    found is not None
                ):  # pragma: no cover - only a defect in the template reaches it
                    raise _instantiation_mismatch(step_index, found)
            steps.append(step)
            continue
        warned = power_warning_count()
        step = _build_step_relation(step_index, symbols, formals, cone_slice)
        steps.append(step)
        if (
            mode != "off"
            and template is None
            and step_index >= 1
            and step_index + 1 < len(formals_by_step)
            and formals_by_step[step_index + 1] is formals
        ):
            if power_warning_count() != warned:
                # Lowering warned, and a lowered step warns again each time it
                # is lowered; instantiating the next ones would drop those
                # warnings, so every step is lowered.
                mode = "off"
                continue
            labels = tuple(item.case.label for item in step.case_relations)
            try:
                template = StepTemplate(
                    (step, tuple(item.formula for item in step.case_relations)),
                    step_index,
                    _step_symbols(symbols, step_index, labels),
                    symbols.parameters.values(),
                )
                template_formals = formals
            except (
                StepTemplateUnsupported
            ):  # pragma: no cover - no lowered step of a real model is refused.
                # StepTemplateUnsupported: the lowered step holds an object or a
                # symbol the template does not cover; every step is lowered.
                mode = "off"
    return tuple(steps), None if template is None else template.step_index


def _point_error_sites(
    formal: MacroStepFormal,
    step_index: int,
    symbols: BmcTraceSymbols,
    pre_env: Mapping[str, _Z3Expr],
    int_names: Sequence[str],
    accepted_lookup,
    terms: _StepTerms,
    memo: Optional[_AcceptanceMemo] = None,
) -> List[BmcRuntimeErrorSite]:
    # Each point is lowered once, on top of the values its parent left, so a
    # path shared by several cases and failed probes is executed only once.
    source_guard = terms.state_is(symbols, step_index, formal.source.source_state_id)
    envs: Dict[int, Mapping[str, _Z3Expr]] = {}
    point_terms: Dict[int, Mapping[str, z3.BoolRef]] = {}
    sites: List[BmcRuntimeErrorSite] = []
    for point in formal.evaluation_points:
        env = pre_env if point.parent is None else envs[id(point.parent)]
        guard_terms = {} if point.parent is None else point_terms[id(point.parent)]
        if point.guard is not None:
            term, own = _lower_guard_requirement(
                point.guard,
                env,
                (),
                "transition %s" % point.guard.transition_label,
                terms,
            )
            guard_terms = dict(guard_terms, **{point.guard.requirement_id: term})
        else:
            block = point.block
            env, own, _calls = _execute_action_block(
                block,
                env,
                "transition %s" % block.transition_label
                if block.transition_label is not None
                else "state %s" % block.owner_state_path,
                symbols.domain.persistent_variable_names,
                None,
                int_names,
                terms,
            )
        envs[id(point)] = env
        point_terms[id(point)] = guard_terms
        if not own:
            continue
        reached = _lower_bool_template(
            point.condition,
            _CaseLowering(None, guard_terms, {key: () for key in guard_terms}, env, ()),
            accepted_lookup,
            set(),
            symbols,
            step_index,
            terms,
            memo,
        ).expr
        sites.extend(
            _error_site(step_index, item, _and((source_guard, reached, not_term(item.constraint))))
            for item in own
        )
    return sites


def _initial_source(context: BmcPreparedContext):
    spec = context.bound_query.initial.source
    start = context.bound_query.initial.resolved_start
    if start is not None:
        # A hot start of a model with regions names a whole position; the source
        # of its first cycle is the state the machine rests in outside every region.
        spec = replace(spec, state_path=start.main)
    source = source_from_initial_spec(context.domain, spec)
    if context.bound_query.initial.mode == "state":
        if (
            context.bound_query.initial.resolved_state_id != source.source_state_id
        ):  # pragma: no cover - binder/source helpers share one domain.
            raise _internal_bmc_error(
                "bound initial state id does not match initial source id."
            )
    return source


def _relation_frame_domain(context: BmcPreparedContext) -> _RelationFrameDomain:
    source = _initial_source(context)
    recurrence_ids = set(context.domain.stable_state_ids)
    if source.allows_semantic_delta:
        recurrence_ids.add(source.source_state_id)
    return _RelationFrameDomain(
        frame0_state_ids=tuple(context.domain.frame0_state_ids),
        recurrence_state_ids=tuple(sorted(recurrence_ids)),
    )


def _recurrence_formals(
    domain: BmcDomain,
    frame_domain: _RelationFrameDomain,
) -> Tuple[MacroStepFormal, ...]:
    formals = []
    for state_id in frame_domain.recurrence_state_ids:
        if state_id == STATE_INIT_ID:
            source = init_source(domain, origin="recurrence")
        elif state_id == STATE_TERMINATE_ID:
            source = terminated_source(domain, origin="recurrence")
        else:
            entry = domain.state_by_id(state_id)
            if entry.is_stoppable:
                source = stable_leaf_source(domain, state_id, origin="recurrence")
            else:
                source = entry_source(domain, state_id, origin="recurrence")
        formals.append(expand_macro_step_cases(source))
    return tuple(formals)


def _formals_by_step(
    context: BmcPreparedContext,
    frame_domain: _RelationFrameDomain,
) -> Tuple[Tuple[MacroStepFormal, ...], ...]:
    initial = (expand_macro_step_cases(_initial_source(context)),)
    if context.bound == 1:
        return (initial,)
    recurrence = _recurrence_formals(context.domain, frame_domain)
    # Recurrence formals are step-invariant immutable macro contracts, so the
    # same tuple can be shared safely across recurrence steps.
    return (initial,) + tuple(recurrence for _ in range(1, context.bound))


def _build_domain_formula(
    symbols: BmcTraceSymbols,
    frame_domain: _RelationFrameDomain,
    groups: List[BmcTrackedConstraint],
    source_ref_factory,
) -> z3.BoolRef:
    constraints = [_state_in(symbols.frame_state(0), frame_domain.frame0_state_ids)]
    _append_tracked_group(
        groups,
        stable_id="domain.frame.0000.state",
        stage="kernel",
        category="domain.frame_state",
        expressions=(constraints[0],),
        source_ref=source_ref_factory(),
        refs={"frame": 0, "kind": "state"},
    )
    first: Optional[z3.BoolRef] = None
    for frame_index in range(1, symbols.domain.bound + 1):
        if first is None or step_instantiation_mode() == "off":
            constraint = _state_in(
                symbols.frame_state(frame_index), frame_domain.recurrence_state_ids
            )
            first = constraint
        else:
            # Every frame after the first ranges over the same states, so its
            # constraint is the one of frame 1 over another state symbol.
            constraint = z3.substitute(
                first, (symbols.frame_state(1), symbols.frame_state(frame_index))
            )
            if must_check_step(
                step_instantiation_mode(),
                frame_index,
                2,
                symbols.domain.bound,
            ) and not constraint.eq(
                _state_in(
                    symbols.frame_state(frame_index), frame_domain.recurrence_state_ids
                )
            ):  # pragma: no cover - only a defect in the template reaches it
                raise _instantiation_mismatch(frame_index, "the frame domain")
        constraints.append(constraint)
        _append_tracked_group(
            groups,
            stable_id="domain.frame.%04d.state" % frame_index,
            stage="kernel",
            category="domain.frame_state",
            expressions=(constraint,),
            source_ref=source_ref_factory(),
            refs={"frame": frame_index, "kind": "state"},
        )
    return _and(constraints)


def _build_initial_formula(
    context: BmcPreparedContext,
    symbols: BmcTraceSymbols,
    groups: List[BmcTrackedConstraint],
    error_sites: List[BmcRuntimeErrorSite],
) -> z3.BoolRef:
    source = _initial_source(context)
    constraints: List[z3.ExprRef] = []
    target_constraint = symbols.frame_state(0) == z3.IntVal(source.source_state_id)
    constraints.append(target_constraint)
    _append_tracked_group(
        groups,
        stable_id="initial.target",
        stage="initialization",
        category="initial.target",
        expressions=(target_constraint,),
        source_ref=context._source_registry.query_reference(
            context.query, context.query.initial
        ),
        refs={"frame": 0, "target": source.source_state_id},
    )
    env: Dict[str, _Z3Expr] = dict(symbols.frame_vars[0])
    env.update(symbols.parameters)
    havoc_names = set(context.bound_query.initial.havoc_names(context.domain))
    for var in context.domain.variables:
        if var.name in havoc_names:
            continue
        define = context.model.defines[var.name]
        if var.role == VariableRole.INPUT:
            # Inputs carry no declared initializer (the model layer
            # rejects one); each step input is free unless constrained by
            # an explicit assumption.
            continue
        result = _translate_model_expr(
            define.init, env, "initializer for %s" % var.name
        )
        value = _expect_arith(result.z3_expr, "initializer for %s" % var.name)
        define_ref = context._source_registry.model_reference(define)
        initializer_definedness = list(result.definedness_constraints)
        if z3.is_int(env[var.name]) and not z3.is_int(value):
            initializer_definedness.append(
                DomainConstraint(
                    z3.IsInt(value),
                    DomainSource(label="initializer for %s" % var.name),
                    kind="writeback_non_integral",
                )
            )
        # An initializer runs once every earlier initializer succeeded.
        prefix = tuple(constraints)
        error_sites.extend(
            _error_site(None, item, _and((*prefix, z3.Not(item.constraint))))
            for item in initializer_definedness
        )
        for defined_index, item in enumerate(initializer_definedness):
            constraints.append(item.constraint)
            _append_tracked_group(
                groups,
                stable_id="initial.variable.%s.definedness.%04d"
                % (var.name, defined_index),
                stage="initialization",
                category="definedness",
                expressions=(item.constraint,),
                source_ref=define_ref,
                refs=_definedness_refs(item, variable=var.name, kind="initializer"),
            )
        assignment = env[var.name] == value
        constraints.append(assignment)
        _append_tracked_group(
            groups,
            stable_id="initial.variable.%s" % var.name,
            stage="initialization",
            category="initial.variable",
            expressions=(assignment,),
            source_ref=define_ref,
            refs={"variable": var.name, "frame": 0},
        )
    predicate = context.bound_query.initial.predicate
    if predicate is not None:
        lowered = _lower_bmc_cond_expr(predicate, symbols, frame_index=0)
        predicate_ref = context._source_registry.query_reference(
            context.query, context.query.initial.predicate
        )
        for defined_index, item in enumerate(lowered.definedness_constraints):
            constraints.append(item.constraint)
            _append_tracked_group(
                groups,
                stable_id="initial.where.definedness.%04d" % defined_index,
                stage="initialization",
                category="definedness",
                expressions=(item.constraint,),
                source_ref=predicate_ref,
                refs=_definedness_refs(item, frame=0, kind="where"),
            )
        where_constraint = _expect_bool(lowered.expr, "initial where predicate")
        constraints.append(where_constraint)
        _append_tracked_group(
            groups,
            stable_id="initial.where",
            stage="initialization",
            category="initial.where",
            expressions=(where_constraint,),
            source_ref=predicate_ref,
            refs={"frame": 0},
        )
    return _and(constraints)


def _assumption_input_names(context: BmcPreparedContext, index: int) -> Tuple[str, ...]:
    """Return input reads bound within one assumption, in declaration order."""
    names = {
        ref.name
        for ref in context.bound_query.references
        if ref.kind == "variable"
        and ref.path.startswith("assumptions[%d].predicate" % index)
    }
    return tuple(name for name in context.domain.input_names if name in names)


def _build_environment_formula(
    context: BmcPreparedContext,
    symbols: BmcTraceSymbols,
    groups: List[BmcTrackedConstraint],
) -> z3.BoolRef:
    constraints: List[z3.ExprRef] = []
    for assumption_index, assumption in enumerate(context.bound_query.assumptions):
        if not isinstance(
            assumption, BoundAssumption
        ):  # pragma: no cover - BoundBmcQuery validates assumptions.
            raise _internal_bmc_error(
                "bound assumptions contain a non-BoundAssumption object."
            )
        if assumption.kind == "frame":
            source = assumption.source
            if not isinstance(
                source, FrameAssumption
            ):  # pragma: no cover - binder preserves source type.
                raise _internal_bmc_error(
                    "frame bound assumption has wrong source type."
                )
            uses_inputs = bool(_assumption_input_names(context, assumption_index))
            frames = (
                range(context.bound if uses_inputs else context.bound + 1)
                if source.kind == "always"
                else (assumption.frame,)
            )
            for frame in frames:
                if (
                    frame is None
                ):  # pragma: no cover - binder sets frame for at-assumptions.
                    raise _internal_bmc_error("frame assumption has no frame index.")
                lowered = _lower_bmc_cond_expr(
                    source.predicate,
                    symbols,
                    frame_index=frame,
                    step_index=frame if uses_inputs else None,
                )
                source_ref = context._source_registry.query_reference(
                    context.query, source
                )
                for defined_index, item in enumerate(lowered.definedness_constraints):
                    constraints.append(item.constraint)
                    _append_tracked_group(
                        groups,
                        stable_id="assumption.%04d.frame.%04d.definedness.%04d"
                        % (assumption_index, frame, defined_index),
                        stage="assumptions",
                        category="definedness",
                        expressions=(item.constraint,),
                        source_ref=source_ref,
                        refs=_definedness_refs(
                            item, assumption=assumption_index, frame=frame
                        ),
                    )
                frame_constraint = _expect_bool(lowered.expr, "frame assumption")
                constraints.append(frame_constraint)
                _append_tracked_group(
                    groups,
                    stable_id="assumption.%04d.frame.%04d" % (assumption_index, frame),
                    stage="assumptions",
                    category="assumption.frame",
                    expressions=(frame_constraint,),
                    source_ref=source_ref,
                    refs={"assumption": assumption_index, "frame": frame},
                )
            continue
        if assumption.kind == "event":
            if (
                len(assumption.resolved_event_ids) != 1
            ):  # pragma: no cover - binder resolves one event per event assumption.
                raise _internal_bmc_error(
                    "event assumption must resolve exactly one event id."
                )
            event = context.domain.event_by_id(assumption.resolved_event_ids[0])
            expected = bool(getattr(assumption.source, "expected"))
            source_ref = context._source_registry.query_reference(
                context.query, assumption.source
            )
            for cycle in assumption.cycles:
                event_expr = symbols.event_input(cycle, event.path)
                event_constraint = event_expr if expected else z3.Not(event_expr)
                constraints.append(event_constraint)
                _append_tracked_group(
                    groups,
                    stable_id="assumption.%04d.event.%04d" % (assumption_index, cycle),
                    stage="assumptions",
                    category="assumption.event",
                    expressions=(event_constraint,),
                    source_ref=source_ref,
                    refs={"assumption": assumption_index, "step": cycle},
                )
            continue
        if assumption.kind == "event_cardinality":
            source = assumption.source
            if not isinstance(
                source, EventCardinalityAssumption
            ):  # pragma: no cover - binder preserves source type.
                raise _internal_bmc_error(
                    "event-cardinality assumption has wrong source type."
                )
            if source.kind == "any":
                continue
            if (
                source.kind != "at_most_one"
            ):  # pragma: no cover - query model validates cardinality kinds.
                raise UnsupportedBmcQuery(
                    "Unsupported event cardinality kind: %r." % source.kind
                )
            events = [
                context.domain.event_by_id(event_id)
                for event_id in assumption.resolved_event_ids
            ]
            for step in range(context.bound):
                cardinality_constraint = z3.AtMost(
                    *[symbols.event_input(step, event.path) for event in events], 1
                )
                constraints.append(cardinality_constraint)
                _append_tracked_group(
                    groups,
                    stable_id="assumption.%04d.cardinality.%04d"
                    % (assumption_index, step),
                    stage="assumptions",
                    category="assumption.cardinality",
                    expressions=(cardinality_constraint,),
                    source_ref=context._source_registry.query_reference(
                        context.query, assumption.source
                    ),
                    refs={"assumption": assumption_index, "step": step},
                )
            continue
        raise _internal_bmc_error(  # pragma: no cover - BoundAssumption validates known kinds.
            "unknown bound assumption kind %r." % assumption.kind
        )
    return _and(constraints)


def _remembering_answers(function):
    """Open :func:`pyfcstm.solver.logical.answer_memo` around a construction.

    :param function: Construction function to wrap.
    :type function: Callable[..., Any]
    :return: Wrapper with the signature and documentation of ``function``.
    :rtype: Callable[..., Any]
    """

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        with answer_memo():
            return function(*args, **kwargs)

    return wrapper


@_remembering_answers
def build_bmc_core_formula(context: BmcPreparedContext) -> BmcCoreFormula:
    """Build ``Core_N`` for a prepared BMC context.

    The returned formula is exactly the core relation layer:
    ``D_N ∧ I_0 ∧ T_N ∧ ENV_N``.  Health gates, objective predicates,
    solving, and witness replay are intentionally left to later layers.

    A model that declares regions is lowered by
    :func:`pyfcstm.bmc.region_relation.build_region_core_formula`: every region
    has its own position symbol and the regions advance in declaration order
    inside one step.  Such a model supports a cold start only, and
    :func:`pyfcstm.bmc.properties.compile_bmc_property` does not accept the
    result yet.

    :param context: Prepared BMC context from :class:`pyfcstm.bmc.BmcEngine`.
    :type context: pyfcstm.bmc.engine.BmcPreparedContext
    :return: Solver-level core formula bundle.
    :rtype: BmcCoreFormula
    :raises pyfcstm.bmc.errors.BmcBuildError: If the prepared context or macro
        handoff data is internally inconsistent.
    :raises pyfcstm.bmc.errors.UnsupportedBmcQuery: If a well-formed query or
        action uses a solver feature not supported by this relation builder,
        or if the model has regions and the query starts from a hot-start
        state.

    Example::

        >>> from pyfcstm.bmc import BmcEngine, build_bmc_core_formula
        >>> from pyfcstm.model import load_state_machine_from_text
        >>> model = load_state_machine_from_text('state Root;')
        >>> context = BmcEngine(model).prepare('check reach <= 1: terminated();')
        >>> build_bmc_core_formula(context).core.sort().name()
        'Bool'
        >>> regional = load_state_machine_from_text('''
        ... state Root {
        ...     region A { [*] -> P; state P; }
        ...     region B { [*] -> Q; state Q; }
        ... }
        ... ''')
        >>> core = build_bmc_core_formula(
        ...     BmcEngine(regional).prepare('check reach <= 1: terminated();'))
        >>> len(core.region_steps)
        1
    """
    prepared = _require_context(context)
    if prepared.domain.regions:
        from .region_relation import build_region_core_formula

        return build_region_core_formula(prepared)
    cone_slice = build_cone_slice(prepared) if prepared.options.cone_slicing else None
    effective_slice = (
        cone_slice if cone_slice is not None and cone_slice.dropped_variables else None
    )
    frame_domain = _relation_frame_domain(prepared)
    formals_by_step = _formals_by_step(prepared, frame_domain)
    case_labels_by_step = {
        step_index: tuple(case.label for formal in formals for case in formal.cases)
        for step_index, formals in enumerate(formals_by_step)
    }
    symbols = BmcTraceSymbols.allocate(prepared.domain, case_labels_by_step)
    groups: List[BmcTrackedConstraint] = []
    steps, template_step = _build_step_relations(
        symbols, formals_by_step, effective_slice
    )
    generated_ref = prepared._source_registry.reference("generated", None, None)

    domain_start = len(groups)
    _build_domain_formula(
        symbols,
        frame_domain,
        groups,
        lambda: generated_ref,
    )
    domain_formula = _formula_from_groups(groups[domain_start:])

    initial_start = len(groups)
    initial_error_sites: List[BmcRuntimeErrorSite] = []
    _build_initial_formula(prepared, symbols, groups, initial_error_sites)
    initial_formula = _formula_from_groups(groups[initial_start:])

    transition_start = len(groups)
    for step in steps:
        _append_tracked_group(
            groups,
            stable_id="transition.step.%04d" % step.step_index,
            stage="kernel",
            category="transition.step",
            expressions=(step.formula,),
            source_ref=generated_ref,
            refs={"step": step.step_index},
        )
    transition_formula = _formula_from_groups(groups[transition_start:])

    # Keep case-level provenance in a separate ledger.  It describes individual
    # cases but is not itself a conjunct of the canonical transition formula.
    case_groups: List[BmcTrackedConstraint] = []
    # Where a case comes from does not depend on the step it is lowered for.
    case_sources: Dict[int, Tuple[Any, Tuple[str, ...], Optional[str]]] = {}
    template_groups: Tuple[BmcTrackedConstraint, ...] = ()
    mode = step_instantiation_mode()
    for step in steps:
        restamped: Optional[List[BmcTrackedConstraint]] = None
        if template_step is not None and step.step_index > template_step:
            # The step repeats the template step case by case, so its ledger is
            # the ledger of that step with the step index and the formula
            # exchanged.
            restamped = [
                group.restamped(
                    "transition.case.%04d.%04d" % (step.step_index, case_index),
                    (case_relation.formula,),
                    step.step_index,
                )
                for case_index, (group, case_relation) in enumerate(
                    zip(template_groups, step.case_relations)
                )
            ]
            if not must_check_step(
                mode, step.step_index, template_step + 1, len(steps) - 1
            ):
                case_groups.extend(restamped)
                continue
        ledger_start = len(case_groups)
        for case_index, case_relation in enumerate(step.case_relations):
            source_key = id(case_relation.case)
            if source_key not in case_sources:
                case_sources[source_key] = _case_source_reference(
                    prepared, case_relation.case, generated_ref
                )
            source_ref, transition_labels, source_inference = case_sources[source_key]
            refs = {
                "step": step.step_index,
                "case_index": case_index,
                "case_label": case_relation.case.label,
                "case_kind": case_relation.case.kind,
                "transition_labels": tuple(transition_labels),
            }
            if source_inference is not None:
                refs["source_inference"] = source_inference
            _append_tracked_group(
                case_groups,
                stable_id="transition.case.%04d.%04d" % (step.step_index, case_index),
                stage="kernel",
                category="transition.case",
                expressions=(case_relation.formula,),
                source_ref=source_ref,
                refs=refs,
            )
        if restamped is not None and not _same_tracked_groups(
            restamped, case_groups[ledger_start:]
        ):  # pragma: no cover - only a defect in the template reaches it
            raise _instantiation_mismatch(step.step_index, "the case ledger")
        if step.step_index == template_step:
            template_groups = tuple(case_groups[ledger_start:])

    environment_start = len(groups)
    _build_environment_formula(prepared, symbols, groups)
    environment_formula = _formula_from_groups(groups[environment_start:])
    core = _and(
        (domain_formula, initial_formula, transition_formula, environment_formula)
    )
    return BmcCoreFormula(
        context=prepared,
        symbols=symbols,
        domain_formula=domain_formula,
        initial_formula=initial_formula,
        transition_formula=transition_formula,
        environment_formula=environment_formula,
        core=core,
        steps=steps,
        diagnostics=(
            ("slicing_skipped:" + cone_slice.skipped_reason,)
            if cone_slice is not None and cone_slice.skipped_reason
            else ()
        ),
        cone_slice=cone_slice,
        _tracked_groups=tuple(groups),
        _tracked_case_groups=tuple(case_groups),
        _initial_error_sites=tuple(initial_error_sites),
    )


register_rebuilt(
    BmcStepRelation,
    (
        "step_index",
        "formals",
        "case_relations",
        "formula",
        "delta_constraint",
        "gamma_constraint",
        "progress_mutex_constraint",
        "runtime_error_sites",
    ),
    ("step_index",),
)
register_rebuilt(
    BmcCaseRelation,
    (
        "step_index",
        "case",
        "selector",
        "antecedent",
        "consequent",
        "implication",
        "selector_constraint",
        "post_var_exprs",
        "guard_terms",
        "definedness_constraints",
        "call_records",
    ),
    ("step_index",),
)
register_rebuilt(
    BmcRuntimeErrorSite, ("step", "kind", "location", "condition"), ("step",)
)
register_rebuilt(
    BmcAbstractCallRecord,
    (
        "ordinal",
        "action_name",
        "stage",
        "role",
        "state_path",
        "active_leaf_path",
        "named_ref",
        "snapshot",
        "scope_path",
        "stack_states",
    ),
)
register_rebuilt(DomainConstraint, ("constraint", "source", "kind"))
register_shared(
    CycleCase,
    (
        "kind",
        "source_state_id",
        "source_state_path",
        "target_state_id",
        "target_state_path",
        "label",
        "condition",
        "action_blocks",
        "used_events",
        "guard_requirements",
        "priority_exclusions",
        "failed_conditions",
        "consumed_events",
        "domain",
        "transitions",
    ),
)
register_shared(
    MacroStepFormal,
    (
        "source",
        "success_cases",
        "delta_cases",
        "build_diagnostic_conditions",
        "evaluation_points",
    ),
)
register_shared(DomainSource, ("label", "step", "snapshot", "prefix_id", "operation"))


__all__ = [
    "BmcAbstractCallRecord",
    "BmcRuntimeErrorSite",
    "BmcTraceSymbols",
    "BmcCaseRelation",
    "BmcStepRelation",
    "BmcCoreFormula",
    "build_bmc_core_formula",
]

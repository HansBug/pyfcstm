"""Macro-step case contracts for FCSTM bounded model checking.

The macro contract layer defines the solver-independent data objects exchanged
between runtime-aligned macro-step expansion and later relation lowering.  It
records **which flat control path** a macro-step can take: source/target state
ids, event/guard control atoms, priority exclusions expressed through accepted
case labels, and the ordered model action blocks that would execute on that
path.  It deliberately does not lower operations into variable writeback
expressions, split action-local ``if`` blocks, or construct Z3 implications.

Design contracts:

* :class:`CycleCase.condition` contains only control-path atoms.  Valid atom
  prefixes are ``event:``, ``guard:``, and ``accepted:``; action-local control
  flow and variable writeback constraints belong to later lowering.
* :class:`GuardRequirement` stores the raw model guard plus the action-block
  anchor at which that guard is checked.  Later lowering interleaves action
  lowering and guard lowering instead of substituting guards in this layer.
* :class:`ActionBlock` preserves runtime action block boundaries and operation
  statement objects.  A block may contain an :class:`pyfcstm.model.IfBlock`, but
  that nested branch is not part of the case condition.
* :class:`PriorityExclusion` records declaration-order masks through
  ``accepted:<case_label>`` atoms.  The accepted atom denotes the already lowered
  antecedent of a prior accepted path, not a raw event or guard trigger.
* Partition verification is a build-time/test-time self-check.  It first accepts
  structural accepted/fallback masks that are disjoint by construction, then
  falls back to a bounded truth-table checker for small non-canonical shapes. It
  never produces clauses for ``Core_N`` or ``Phi_N``.

The module contains:

* :class:`BoolTemplate` - A small boolean recipe used by contract tests and
  partition self-checks.
* :class:`EventUse`, :class:`GuardRequirement`, :class:`ActionBlock`, and
  :class:`PriorityExclusion` - Metadata for the flat macro-step path plan.
* :class:`CycleCase` - One macro-step relation case before solver lowering.
* :class:`MacroStepFormal` - Source-local buckets of success, delta, and build
  diagnostic conditions.
* Helper constructors for absorb, fallback, semantic-delta, and partition
  checks.

Example::

    >>> from pyfcstm.bmc.domain import build_bmc_domain
    >>> from pyfcstm.bmc.macro import terminated_absorb_case
    >>> from pyfcstm.model import load_state_machine_from_text
    >>> domain = build_bmc_domain(load_state_machine_from_text('state Root;'), 1)
    >>> terminated_absorb_case(domain).label
    '__terminate__::absorb::__terminate__::0'
"""

from __future__ import annotations

import itertools
import json
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple

from .domain import STATE_INIT_ID, STATE_TERMINATE_ID, BmcDomain
from .errors import BmcBuildError, InvalidBmcDomain, InvalidBmcEncoding
from .source import (
    INIT_CASE_PATH,
    TERMINATE_CASE_PATH,
    MacroStepSource,
)
from pyfcstm.model import Expr, IfBlock, Operation, OperationStatement

_CanonicalDict = Dict[str, Any]
_BOOL_KINDS = {"true", "false", "atom", "not", "and", "or"}
_CASE_KINDS = {"transition", "fallback", "initial", "absorb", "delta"}
_ACCEPTED_CASE_KINDS = {"transition", "initial"}
_EVENT_POLARITIES = {"positive", "negative"}
_EVENT_REASONS = {"trigger", "priority", "fallback", "descent", "assumption"}
_GUARD_POLARITIES = {"positive", "negative"}
_GUARD_REASONS = {
    "transition_guard",
    "initial_guard",
    "pseudo_guard",
    "parent_continuation_guard",
    "priority",
    "fallback",
    "delta_exclusion",
}
_PRIORITY_REASONS = {"transition_priority", "initial_priority", "fallback", "delta"}
_ACTION_BLOCK_KINDS = {"state_action", "aspect_action", "transition_effect"}
_ACTION_RUNTIME_ROLES = {
    "state_enter",
    "state_exit",
    "leaf_during",
    "plain_during_before",
    "plain_during_after",
    "aspect_during_before",
    "aspect_during_after",
    "transition_effect",
}
_RESERVED_CASE_PATHS = {INIT_CASE_PATH, TERMINATE_CASE_PATH}
_SOURCE_STATE_ATOM_PREFIX = "__source_state__:"
_EVENT_ATOM_PREFIX = "event:"
_GUARD_ATOM_PREFIX = "guard:"
_ACCEPTED_ATOM_PREFIX = "accepted:"
_VALID_CONDITION_PREFIXES = (
    _EVENT_ATOM_PREFIX,
    _GUARD_ATOM_PREFIX,
    _ACCEPTED_ATOM_PREFIX,
)


def _internal_bmc_error(detail: str) -> BmcBuildError:
    return BmcBuildError(
        "internal error: %s This indicates a pyfcstm BMC bug or a corrupted "
        "internal object; please report this issue with the FCSTM input, BMC "
        "query or expansion source, and traceback at "
        "https://github.com/HansBug/pyfcstm/issues." % detail
    )


def _require_non_empty_string(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value:
        raise InvalidBmcEncoding("%s must be a non-empty string." % field_name)
    return value


def _validate_index(value: object, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidBmcEncoding("%s must be an integer." % field_name)
    return value


def _validate_choice(value: object, choices: Set[str], field_name: str) -> str:
    if not isinstance(value, str) or value not in choices:
        raise InvalidBmcEncoding("Unsupported %s: %r." % (field_name, value))
    return value


def _canonical_key(item: Any) -> str:
    if type(item) is BoolTemplate:
        # A template never changes, and reduction asks for the key of the same
        # operand once per conjunction or disjunction it joins, so the text is
        # kept on the instance.
        key = item.__dict__.get("_canonical_key_text")
        if key is None:
            key = json.dumps(item.to_canonical(), sort_keys=True, separators=(",", ":"))
            item.__dict__["_canonical_key_text"] = key
        return key
    if hasattr(item, "to_canonical"):
        value = item.to_canonical()
    else:
        value = item
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class BoolTemplate:
    """Solver-independent boolean condition recipe.

    ``BoolTemplate`` intentionally supports only constants, atoms, ``not``,
    ``and``, and ``or``.  That is enough for macro contract checks while later
    solver lowering can map the recorded event, guard, and accepted atoms into
    Z3 formulas.

    :param kind: ``"true"``, ``"false"``, ``"atom"``, ``"not"``,
        ``"and"``, or ``"or"``.
    :type kind: str
    :param name: Atom name for ``kind="atom"``, defaults to ``None``.
    :type name: str, optional
    :param operands: Child boolean templates for composite nodes, defaults to
        an empty tuple.
    :type operands: Tuple[BoolTemplate, ...], optional

    Example::

        >>> gamma = BoolTemplate.atom('event:Root.Go')
        >>> BoolTemplate.not_(gamma).evaluate({'event:Root.Go': False})
        True
    """

    kind: str
    name: Optional[str] = None
    operands: Tuple["BoolTemplate", ...] = ()

    def __post_init__(self) -> None:
        kind = _validate_choice(self.kind, _BOOL_KINDS, "boolean template kind")
        object.__setattr__(self, "kind", kind)
        operands = tuple(self.operands)
        if not all(isinstance(item, BoolTemplate) for item in operands):
            raise InvalidBmcEncoding("operands must contain BoolTemplate objects.")
        if kind == "atom":
            object.__setattr__(
                self,
                "name",
                _require_non_empty_string(self.name, "atom name"),
            )
            if operands:
                raise InvalidBmcEncoding("atom templates cannot have operands.")
        elif kind in {"true", "false"}:
            if self.name is not None:
                raise InvalidBmcEncoding("constant templates cannot have names.")
            if operands:
                raise InvalidBmcEncoding("constant templates cannot have operands.")
        elif kind == "not":
            if self.name is not None:
                raise InvalidBmcEncoding("not templates cannot have names.")
            if len(operands) != 1:
                raise InvalidBmcEncoding("not templates must have one operand.")
        else:
            if self.name is not None:
                raise InvalidBmcEncoding("compound templates cannot have names.")
            if not operands:
                raise InvalidBmcEncoding("compound templates must have operands.")
            operands = tuple(sorted(operands, key=_canonical_key))
        object.__setattr__(self, "operands", operands)

    @classmethod
    def true(cls) -> "BoolTemplate":
        """Return the constant true condition.

        :return: Constant true condition.
        :rtype: BoolTemplate

        Example::

            >>> BoolTemplate.true().evaluate({})
            True
        """
        return cls("true")

    @classmethod
    def false(cls) -> "BoolTemplate":
        """Return the constant false condition.

        :return: Constant false condition.
        :rtype: BoolTemplate

        Example::

            >>> BoolTemplate.false().evaluate({})
            False
        """
        return cls("false")

    @classmethod
    def atom(cls, name: str) -> "BoolTemplate":
        """Return an atom condition.

        :param name: Atom name.
        :type name: str
        :return: Atom condition.
        :rtype: BoolTemplate

        Example::

            >>> BoolTemplate.atom('guard:g0').variables
            ('guard:g0',)
        """
        return cls("atom", name=name)

    @classmethod
    def not_(cls, operand: "BoolTemplate") -> "BoolTemplate":
        """Return logical negation of ``operand``.

        :param operand: Operand condition.
        :type operand: BoolTemplate
        :return: Negated condition with simple identities reduced.
        :rtype: BoolTemplate

        Example::

            >>> BoolTemplate.not_(BoolTemplate.false()).evaluate({})
            True
        """
        if not isinstance(operand, BoolTemplate):
            raise InvalidBmcEncoding("operand must be BoolTemplate.")
        if operand.kind == "true":
            return cls.false()
        if operand.kind == "false":
            return cls.true()
        if operand.kind == "not":
            return operand.operands[0]
        return cls("not", operands=(operand,))

    @classmethod
    def and_(cls, *operands: "BoolTemplate") -> "BoolTemplate":
        """Return logical conjunction of ``operands``.

        :param operands: Operand conditions.
        :type operands: BoolTemplate
        :return: Reduced conjunction, or constant true for an empty input.
        :rtype: BoolTemplate

        Example::

            >>> BoolTemplate.and_().evaluate({})
            True
        """
        if not operands:
            return cls.true()
        if not all(isinstance(item, BoolTemplate) for item in operands):
            raise InvalidBmcEncoding("operands must contain BoolTemplate objects.")
        flattened = []
        pending = list(operands)
        while pending:
            operand = pending.pop(0)
            if operand.kind == "false":
                return cls.false()
            if operand.kind == "true":
                continue
            if operand.kind == "and":
                pending[:0] = operand.operands
            else:
                flattened.append(operand)
        by_key = {_canonical_key(item): item for item in flattened}
        reduced = tuple(by_key[key] for key in sorted(by_key))
        if not reduced:
            return cls.true()
        if len(reduced) == 1:
            return reduced[0]
        return cls("and", operands=reduced)

    @classmethod
    def or_(cls, *operands: "BoolTemplate") -> "BoolTemplate":
        """Return logical disjunction of ``operands``.

        :param operands: Operand conditions.
        :type operands: BoolTemplate
        :return: Reduced disjunction, or constant false for an empty input.
        :rtype: BoolTemplate

        Example::

            >>> BoolTemplate.or_().evaluate({})
            False
        """
        if not operands:
            return cls.false()
        if not all(isinstance(item, BoolTemplate) for item in operands):
            raise InvalidBmcEncoding("operands must contain BoolTemplate objects.")
        flattened = []
        pending = list(operands)
        while pending:
            operand = pending.pop(0)
            if operand.kind == "true":
                return cls.true()
            if operand.kind == "false":
                continue
            if operand.kind == "or":
                pending[:0] = operand.operands
            else:
                flattened.append(operand)
        by_key = {_canonical_key(item): item for item in flattened}
        reduced = tuple(by_key[key] for key in sorted(by_key))
        if not reduced:
            return cls.false()
        if len(reduced) == 1:
            return reduced[0]
        return cls("or", operands=reduced)

    @property
    def variables(self) -> Tuple[str, ...]:
        """Return atom names referenced by this template.

        :return: Sorted unique atom names.
        :rtype: Tuple[str, ...]

        Example::

            >>> BoolTemplate.or_(BoolTemplate.atom('b'), BoolTemplate.atom('a')).variables
            ('a', 'b')
        """
        if self.kind == "atom":
            return (self._atom_name(),)
        values = set()
        for operand in self.operands:
            values.update(operand.variables)
        return tuple(sorted(values))

    def _atom_name(self) -> str:
        name = self.name
        if name is None:
            raise _internal_bmc_error(
                "atom template is missing a name."
            )  # pragma: no cover
        return name

    def evaluate(self, values: Mapping[str, bool]) -> bool:
        """Evaluate this template on a boolean assignment.

        :param values: Mapping from atom names to booleans.
        :type values: Mapping[str, bool]
        :return: Evaluated boolean value.
        :rtype: bool
        :raises BmcBuildError: If an atom is missing or a value is not boolean.

        Example::

            >>> expr = BoolTemplate.and_(BoolTemplate.atom('a'), BoolTemplate.not_(BoolTemplate.atom('b')))
            >>> expr.evaluate({'a': True, 'b': False})
            True
        """
        if self.kind == "true":
            return True
        if self.kind == "false":
            return False
        if self.kind == "atom":
            name = self._atom_name()
            if name not in values:
                raise BmcBuildError("missing boolean assignment for %r." % name)
            value = values[name]
            if not isinstance(value, bool):
                raise BmcBuildError("boolean assignment %r must be bool." % name)
            return value
        if self.kind == "not":
            return not self.operands[0].evaluate(values)
        if self.kind == "and":
            return all(operand.evaluate(values) for operand in self.operands)
        if self.kind == "or":
            return any(operand.evaluate(values) for operand in self.operands)
        raise _internal_bmc_error(  # pragma: no cover
            "unsupported boolean template kind while evaluating: %r." % self.kind
        )

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable condition recipe.

        :return: Canonical condition dictionary.
        :rtype: Dict[str, object]

        Example::

            >>> BoolTemplate.atom('guard:g0').to_canonical()['name']
            'guard:g0'
        """
        result = {"node": "bool_template", "kind": self.kind}  # type: _CanonicalDict
        if self.kind == "atom":
            result["name"] = self._atom_name()
        if self.operands:
            result["operands"] = [item.to_canonical() for item in self.operands]
        return result


@dataclass(frozen=True)
class EventUse:
    """Event input usage metadata for one case.

    :param event_id: Domain event id.
    :type event_id: int
    :param path: Fully qualified event path.
    :type path: str
    :param polarity: ``"positive"`` or ``"negative"``.
    :type polarity: str
    :param reason: Usage reason such as ``"trigger"`` or ``"priority"``.
    :type reason: str

    Example::

        >>> EventUse(0, 'Root.Go', 'positive', 'trigger').polarity
        'positive'
    """

    event_id: int
    path: str
    polarity: str
    reason: str

    def __post_init__(self) -> None:
        event_id = _validate_index(self.event_id, "event_id")
        if event_id < 0:
            raise InvalidBmcEncoding("event_id must be non-negative.")
        object.__setattr__(self, "event_id", event_id)
        object.__setattr__(
            self, "path", _require_non_empty_string(self.path, "event path")
        )
        object.__setattr__(
            self,
            "polarity",
            _validate_choice(self.polarity, _EVENT_POLARITIES, "event polarity"),
        )
        object.__setattr__(
            self,
            "reason",
            _validate_choice(self.reason, _EVENT_REASONS, "event reason"),
        )

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable event-use dictionary.

        :return: Canonical event-use metadata.
        :rtype: Dict[str, object]

        Example::

            >>> EventUse(0, 'Root.Go', 'positive', 'trigger').to_canonical()['reason']
            'trigger'
        """
        return {
            "node": "event_use",
            "event_id": self.event_id,
            "path": self.path,
            "polarity": self.polarity,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class GuardRequirement:
    """Raw transition guard requirement anchored to an action-block prefix.

    :param requirement_id: Stable per-formal guard requirement id.
    :type requirement_id: str
    :param owner_state_id: Domain id of the state whose chooser owns the guard.
    :type owner_state_id: int
    :param owner_state_path: Dot-separated owner state path.
    :type owner_state_path: str
    :param transition_label: Human-readable transition label.
    :type transition_label: str
    :param expr: Raw model expression evaluated by the runtime guard check.
    :type expr: pyfcstm.model.Expr
    :param polarity: Guard polarity, normally ``"positive"``.
    :type polarity: str
    :param reason: Guard-use reason such as ``"transition_guard"``.
    :type reason: str
    :param after_action_block_index: Number of action blocks that have executed
        before the guard is checked.
    :type after_action_block_index: int

    Example::

        >>> from pyfcstm.model.expr import Boolean
        >>> GuardRequirement('g0', 0, 'Root', 'Root -> A', Boolean(True), 'positive', 'transition_guard', 0).atom_name
        'guard:g0'
    """

    requirement_id: str
    owner_state_id: int
    owner_state_path: str
    transition_label: str
    expr: Expr
    polarity: str
    reason: str
    after_action_block_index: int

    def __post_init__(self) -> None:
        owner_state_id = _validate_index(self.owner_state_id, "owner_state_id")
        if owner_state_id < 0:
            raise InvalidBmcEncoding("owner_state_id must be non-negative.")
        if not isinstance(self.expr, Expr):
            raise InvalidBmcEncoding("guard requirement expr must be Expr.")
        anchor = _validate_index(
            self.after_action_block_index, "after_action_block_index"
        )
        if anchor < 0:
            raise InvalidBmcEncoding("after_action_block_index must be non-negative.")
        object.__setattr__(
            self,
            "requirement_id",
            _require_non_empty_string(self.requirement_id, "requirement_id"),
        )
        object.__setattr__(self, "owner_state_id", owner_state_id)
        object.__setattr__(
            self,
            "owner_state_path",
            _require_non_empty_string(self.owner_state_path, "owner_state_path"),
        )
        object.__setattr__(
            self,
            "transition_label",
            _require_non_empty_string(self.transition_label, "transition_label"),
        )
        object.__setattr__(
            self,
            "polarity",
            _validate_choice(self.polarity, _GUARD_POLARITIES, "guard polarity"),
        )
        object.__setattr__(
            self,
            "reason",
            _validate_choice(self.reason, _GUARD_REASONS, "guard reason"),
        )
        object.__setattr__(self, "after_action_block_index", anchor)

    @property
    def atom_name(self) -> str:
        """Return the boolean atom name for this guard.

        :return: Atom name in the ``guard:<id>`` namespace.
        :rtype: str

        Example::

            >>> from pyfcstm.model.expr import Boolean
            >>> GuardRequirement('g0', 0, 'Root', 't', Boolean(True), 'positive', 'transition_guard', 0).atom_name
            'guard:g0'
        """
        return "%s%s" % (_GUARD_ATOM_PREFIX, self.requirement_id)

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable guard requirement dictionary.

        :return: Canonical guard requirement metadata.
        :rtype: Dict[str, object]

        Example::

            >>> from pyfcstm.model.expr import Boolean
            >>> GuardRequirement('g0', 0, 'Root', 't', Boolean(True), 'positive', 'transition_guard', 0).to_canonical()['atom']
            'guard:g0'
        """
        return {
            "node": "guard_requirement",
            "requirement_id": self.requirement_id,
            "atom": self.atom_name,
            "owner_state_id": self.owner_state_id,
            "owner_state_path": self.owner_state_path,
            "transition_label": self.transition_label,
            "expr": _expr_to_text(self.expr),
            "polarity": self.polarity,
            "reason": self.reason,
            "after_action_block_index": self.after_action_block_index,
        }


@dataclass(frozen=True)
class PriorityExclusion:
    """Priority mask that excludes previously accepted control paths.

    The event and guard-id fields are explanation metadata for the excluded
    accepted cases. They do not add conjuncts to the case condition. Lowering
    code must treat ``excluded_condition`` and ``CycleCase.condition`` as the
    truth sources and use the metadata only
    for witness/debug completeness.

    :param decision_id: Stable id for the chooser decision point.
    :type decision_id: str
    :param reason: Exclusion reason such as ``"transition_priority"``.
    :type reason: str
    :param excluded_case_labels: Case labels excluded by this mask.
    :type excluded_case_labels: Tuple[str, ...]
    :param excluded_condition: Boolean template over ``accepted:`` atoms.
    :type excluded_condition: BoolTemplate
    :param event_paths: Event paths read by excluded cases, defaults to ``()``.
    :type event_paths: Tuple[str, ...], optional
    :param guard_requirement_ids: Guard ids read by excluded cases, defaults to
        ``()``.
    :type guard_requirement_ids: Tuple[str, ...], optional

    Example::

        >>> mask = PriorityExclusion('d0', 'transition_priority', ('c0',), BoolTemplate.atom('accepted:c0'))
        >>> mask.excluded_case_labels
        ('c0',)
    """

    decision_id: str
    reason: str
    excluded_case_labels: Tuple[str, ...]
    excluded_condition: BoolTemplate
    event_paths: Tuple[str, ...] = ()
    guard_requirement_ids: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        labels = tuple(self.excluded_case_labels)
        if not labels:
            raise InvalidBmcEncoding("excluded_case_labels must not be empty.")
        if not all(isinstance(item, str) and item for item in labels):
            raise InvalidBmcEncoding(
                "excluded_case_labels must contain non-empty strings."
            )
        if not isinstance(self.excluded_condition, BoolTemplate):
            raise InvalidBmcEncoding("excluded_condition must be BoolTemplate.")
        for atom in self.excluded_condition.variables:
            if not atom.startswith(_ACCEPTED_ATOM_PREFIX):
                raise InvalidBmcEncoding(
                    "priority excluded_condition must use accepted atoms."
                )
        object.__setattr__(
            self,
            "decision_id",
            _require_non_empty_string(self.decision_id, "decision_id"),
        )
        object.__setattr__(
            self,
            "reason",
            _validate_choice(self.reason, _PRIORITY_REASONS, "priority reason"),
        )
        object.__setattr__(self, "excluded_case_labels", tuple(sorted(labels)))
        object.__setattr__(self, "event_paths", tuple(sorted(set(self.event_paths))))
        object.__setattr__(
            self,
            "guard_requirement_ids",
            tuple(sorted(set(self.guard_requirement_ids))),
        )

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable priority-exclusion dictionary.

        :return: Canonical priority metadata.
        :rtype: Dict[str, object]

        Example::

            >>> PriorityExclusion('d0', 'transition_priority', ('c0',), BoolTemplate.atom('accepted:c0')).to_canonical()['reason']
            'transition_priority'
        """
        return {
            "node": "priority_exclusion",
            "decision_id": self.decision_id,
            "reason": self.reason,
            "excluded_case_labels": list(self.excluded_case_labels),
            "excluded_condition": self.excluded_condition.to_canonical(),
            "event_paths": list(self.event_paths),
            "guard_requirement_ids": list(self.guard_requirement_ids),
        }


@dataclass(frozen=True)
class ActionBlock:
    """Runtime action block recorded for a macro-step path.

    :param block_kind: Public block kind: ``"state_action"``,
        ``"aspect_action"``, or ``"transition_effect"``.
    :type block_kind: str
    :param runtime_role: Runtime role explaining why the block executes, such as
        ``"state_enter"``, ``"leaf_during"``, ``"aspect_during_before"``, or
        ``"transition_effect"``.
    :type runtime_role: str
    :param owner_state_id: Domain id of the state that owns the block.
    :type owner_state_id: int
    :param owner_state_path: Dot-separated owner state path.
    :type owner_state_path: str
    :param operations: Ordered model statements in the block.
    :type operations: Tuple[pyfcstm.model.OperationStatement, ...]
    :param action_name: Optional model action function name, defaults to
        ``None``.
    :type action_name: str, optional
    :param transition_label: Optional transition label for effect blocks,
        defaults to ``None``.
    :type transition_label: str, optional
    :param is_abstract: Whether this block represents an abstract hook, defaults
        to ``False``.
    :type is_abstract: bool, optional
    :param active_leaf_path: Runtime state path where the block executes --
        the innermost non-pseudo leaf on the frontier stack when one is
        active, otherwise the block's host state path -- defaults to
        ``None`` for legacy callers.
    :type active_leaf_path: str, optional
    :param execution_state_path: Runtime public state path passed to abstract
        handler context, defaults to ``None`` and falls back to owner state.
    :type execution_state_path: str, optional
    :param named_ref: Path of the named ``ref`` action at the callsite, or
        ``None`` when the callsite is not a named ``ref``. A named action
        arrived at by following a ``ref`` is that reference's target and does
        not name the call, so a chain starting from an anonymous ``ref``
        reports ``None``. Defaults to ``None``.
    :type named_ref: str, optional
    :param stack_states: Paths of the states on the stack of the unit that runs
        the block, outermost first, while the block runs; regions are not
        states and are left out.  Only a model with regions records it, because
        only there the position of the machine at that moment is more than the
        path of one leaf; defaults to ``None`` and is then left out of the
        canonical form.
    :type stack_states: Tuple[str, ...], optional

    Example::

        >>> ActionBlock('state_action', 'leaf_during', 0, 'Root', ()).operations
        ()
        >>> block = ActionBlock('state_action', 'leaf_during', 0, 'Root', (),
        ...                     stack_states=('Root', 'Root.A'))
        >>> block.to_canonical()['stack_states']
        ['Root', 'Root.A']
    """

    block_kind: str
    runtime_role: str
    owner_state_id: int
    owner_state_path: str
    operations: Tuple[OperationStatement, ...]
    action_name: Optional[str] = None
    transition_label: Optional[str] = None
    is_abstract: bool = False
    active_leaf_path: Optional[str] = None
    execution_state_path: Optional[str] = None
    named_ref: Optional[str] = None
    stack_states: Optional[Tuple[str, ...]] = None

    def __post_init__(self) -> None:
        owner_state_id = _validate_index(self.owner_state_id, "owner_state_id")
        if owner_state_id < 0:
            raise InvalidBmcEncoding("owner_state_id must be non-negative.")
        operations = tuple(self.operations)
        if not all(isinstance(item, OperationStatement) for item in operations):
            raise InvalidBmcEncoding(
                "operations must contain OperationStatement objects."
            )
        if not isinstance(self.is_abstract, bool):
            raise InvalidBmcEncoding("is_abstract must be a boolean.")
        object.__setattr__(
            self,
            "block_kind",
            _validate_choice(self.block_kind, _ACTION_BLOCK_KINDS, "block_kind"),
        )
        object.__setattr__(
            self,
            "runtime_role",
            _validate_choice(self.runtime_role, _ACTION_RUNTIME_ROLES, "runtime_role"),
        )
        object.__setattr__(self, "owner_state_id", owner_state_id)
        object.__setattr__(
            self,
            "owner_state_path",
            _require_non_empty_string(self.owner_state_path, "owner_state_path"),
        )
        object.__setattr__(self, "operations", operations)
        if self.action_name is not None:
            object.__setattr__(
                self,
                "action_name",
                _require_non_empty_string(self.action_name, "action_name"),
            )
        if self.transition_label is not None:
            object.__setattr__(
                self,
                "transition_label",
                _require_non_empty_string(self.transition_label, "transition_label"),
            )
        if self.active_leaf_path is not None:
            object.__setattr__(
                self,
                "active_leaf_path",
                _require_non_empty_string(self.active_leaf_path, "active_leaf_path"),
            )
        if self.execution_state_path is not None:
            object.__setattr__(
                self,
                "execution_state_path",
                _require_non_empty_string(
                    self.execution_state_path, "execution_state_path"
                ),
            )
        if self.named_ref is not None:
            object.__setattr__(
                self,
                "named_ref",
                _require_non_empty_string(self.named_ref, "named_ref"),
            )
        if self.stack_states is not None:
            object.__setattr__(
                self,
                "stack_states",
                tuple(
                    _require_non_empty_string(item, "stack_states item")
                    for item in self.stack_states
                ),
            )

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable action-block dictionary.

        :return: Canonical action-block metadata.
        :rtype: Dict[str, object]

        Example::

            >>> ActionBlock('state_action', 'leaf_during', 0, 'Root', ()).to_canonical()['block_kind']
            'state_action'
        """
        canonical = {
            "node": "action_block",
            "block_kind": self.block_kind,
            "runtime_role": self.runtime_role,
            "owner_state_id": self.owner_state_id,
            "owner_state_path": self.owner_state_path,
            "action_name": self.action_name,
            "transition_label": self.transition_label,
            "is_abstract": self.is_abstract,
            "active_leaf_path": self.active_leaf_path,
            "execution_state_path": self.execution_state_path,
            "named_ref": self.named_ref,
            "operations": [_statement_to_canonical(item) for item in self.operations],
        }
        if self.stack_states is not None:
            canonical["stack_states"] = list(self.stack_states)
        return canonical


def _expr_to_text(expr: Expr) -> str:
    return str(expr.to_ast_node())


def _statement_to_canonical(statement: OperationStatement) -> _CanonicalDict:
    if isinstance(statement, Operation):
        return {
            "node": "operation",
            "var_name": statement.var_name,
            "expr": _expr_to_text(statement.expr),
        }
    if isinstance(statement, IfBlock):
        branches = []
        for branch in statement.branches:
            branches.append(
                {
                    "condition": _expr_to_text(branch.condition)
                    if branch.condition is not None
                    else None,
                    "statements": [
                        _statement_to_canonical(item) for item in branch.statements
                    ],
                }
            )
        return {"node": "if_block", "branches": branches}
    return {"node": type(statement).__name__}


def _expected_case_path(domain: BmcDomain, state_id: int) -> str:
    try:
        if state_id == STATE_INIT_ID:
            domain.state_by_id(STATE_INIT_ID)
            return INIT_CASE_PATH
        if state_id == STATE_TERMINATE_ID:
            domain.state_by_id(STATE_TERMINATE_ID)
            return TERMINATE_CASE_PATH
        entry = domain.state_by_id(state_id)
        if entry.path in _RESERVED_CASE_PATHS:
            raise InvalidBmcEncoding(
                "Model case path must not use reserved macro-step paths."
            )
        return entry.path
    except InvalidBmcDomain as err:
        # InvalidBmcDomain: BmcDomain lookup rejects unknown source or target ids
        # supplied by this macro-step case contract.
        raise InvalidBmcEncoding(str(err)) from err


def _validate_case_state(
    domain: BmcDomain, state_id: int, path: str, role: str
) -> None:
    expected = _expected_case_path(domain, state_id)
    if path != expected:
        raise InvalidBmcEncoding("%s path does not match %s id." % (role, role))


def _condition_atoms(condition: BoolTemplate) -> Tuple[str, ...]:
    return condition.variables


def _kept_atoms(condition: BoolTemplate, key: str, keep) -> Tuple[str, ...]:
    """Return the sorted atoms of ``condition`` that ``keep`` accepts, once per node.

    The case conditions of one choice share its priority masks, and every case
    is validated on its own; filtering each case's full atom list would walk
    the shared masks once per case.  The answer for a node is the union of the
    answers for its operands, so it is kept on the instance under ``key``, as
    the canonical key text is.
    """
    found = condition.__dict__.get(key)
    if found is None:
        if condition.kind == "atom":
            name = condition._atom_name()
            found = (name,) if keep(name) else ()
        else:
            values = set()
            for operand in condition.operands:
                values.update(_kept_atoms(operand, key, keep))
            found = tuple(sorted(values))
        condition.__dict__[key] = found
    return found


def _is_misplaced_atom(atom: str) -> bool:
    return atom.startswith(_SOURCE_STATE_ATOM_PREFIX) or not atom.startswith(
        _VALID_CONDITION_PREFIXES
    )


def _shared_references_known(cases: Sequence["CycleCase"], labels: Set[str]) -> bool:
    """Return whether every accepted atom and priority exclusion names a label.

    The cases of one choice share its priority masks and exclusions, so each
    shared condition node and exclusion is read once, not once per case.

    :param cases: Cases whose references are checked.
    :type cases: Sequence[CycleCase]
    :param labels: Known case labels.
    :type labels: Set[str]
    :return: ``True`` when every reference is known.
    :rtype: bool
    """
    seen: Set[int] = set()
    stack: List[BoolTemplate] = []
    for case in cases:
        stack.append(case.condition)
        stack.extend(case.failed_conditions)
        for priority in case.priority_exclusions:
            if id(priority) not in seen:
                seen.add(id(priority))
                if not labels.issuperset(priority.excluded_case_labels):
                    return False
    while stack:
        node = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        if node.kind == "atom":
            name = node._atom_name()
            if (
                name.startswith(_ACCEPTED_ATOM_PREFIX)
                and name[len(_ACCEPTED_ATOM_PREFIX) :] not in labels
            ):
                return False
        else:
            stack.extend(node.operands)
    return True


def _validate_condition_atom_prefixes(condition: BoolTemplate, field_name: str) -> None:
    # Only the atoms that fail a check are looked at, in the order the full
    # sorted list had them, so the first one reported is the same.
    for atom in _kept_atoms(condition, "_misplaced_atoms", _is_misplaced_atom):
        if atom.startswith(_SOURCE_STATE_ATOM_PREFIX):
            raise InvalidBmcEncoding(
                "%s uses reserved source-state atom namespace: %r." % (field_name, atom)
            )
        raise InvalidBmcEncoding(
            "%s uses unsupported macro condition atom namespace: %r."
            % (field_name, atom)
        )


def _validate_partition_atom_prefixes(
    conditions: Sequence[BoolTemplate],
    variables: Optional[Sequence[str]] = None,
) -> None:
    for condition in conditions:
        _validate_condition_atom_prefixes(condition, "partition bucket")
    if variables is None:
        return
    for atom in variables:
        if atom.startswith(_SOURCE_STATE_ATOM_PREFIX):
            raise BmcBuildError(
                "partition variables use reserved source-state atom namespace: %r."
                % atom
            )
        if not atom.startswith(_VALID_CONDITION_PREFIXES):
            raise BmcBuildError(
                "partition variables use unsupported macro condition atom namespace: %r."
                % atom
            )


def _event_atom_paths(condition: BoolTemplate) -> Tuple[str, ...]:
    # The kept atoms are sorted and share the prefix, so stripping it keeps
    # them sorted.
    return tuple(
        atom[len(_EVENT_ATOM_PREFIX) :]
        for atom in _kept_atoms(
            condition,
            "_atoms:" + _EVENT_ATOM_PREFIX,
            lambda atom: atom.startswith(_EVENT_ATOM_PREFIX),
        )
    )


def _guard_atom_ids(condition: BoolTemplate) -> Tuple[str, ...]:
    # The kept atoms are sorted and share the prefix, so stripping it keeps
    # them sorted.
    return tuple(
        atom[len(_GUARD_ATOM_PREFIX) :]
        for atom in _kept_atoms(
            condition,
            "_atoms:" + _GUARD_ATOM_PREFIX,
            lambda atom: atom.startswith(_GUARD_ATOM_PREFIX),
        )
    )


def _accepted_atom_labels(condition: BoolTemplate) -> Tuple[str, ...]:
    # The kept atoms are sorted and share the prefix, so stripping it keeps
    # them sorted.
    return tuple(
        atom[len(_ACCEPTED_ATOM_PREFIX) :]
        for atom in _kept_atoms(
            condition,
            "_atoms:" + _ACCEPTED_ATOM_PREFIX,
            lambda atom: atom.startswith(_ACCEPTED_ATOM_PREFIX),
        )
    )


def _excluded_accepted_labels(
    condition: BoolTemplate,
) -> Optional[Tuple[FrozenSet[str], ...]]:
    """Return the case labels ``condition`` rules out through top-level masks.

    A top-level conjunct ``not accepted:Y`` (or ``not (accepted:Y or ...)``)
    makes ``condition`` false whenever case ``Y`` holds, so the two buckets are
    disjoint.  An accepted atom anywhere else carries no such guarantee, and the
    shape is then not recognized.

    The labels come back as one set per mask rather than as their union: the
    cases of one choice share its masks, and a union would copy every shared
    mask once per case.

    :param condition: Case condition before accepted-atom resolution.
    :type condition: BoolTemplate
    :return: The non-empty excluded label sets of the top-level masks, or
        ``None`` for an unrecognized shape.
    :rtype: Optional[Tuple[FrozenSet[str], ...]]
    """
    conjuncts = condition.operands if condition.kind == "and" else (condition,)
    found = []
    for conjunct in conjuncts:
        excluded = _conjunct_exclusion(conjunct)
        if excluded is None:
            return None
        if excluded:
            found.append(excluded)
    return tuple(found)


def _conjunct_exclusion(conjunct: BoolTemplate) -> Optional[FrozenSet[str]]:
    # Kept on the node, as the canonical key is: one mask is a conjunct
    # of every case below its candidate.  A tuple wraps the answer so that an
    # unrecognized conjunct (None) is cached as well.
    cached = conjunct.__dict__.get("_exclusion")
    if cached is None:
        cached = (_compute_conjunct_exclusion(conjunct),)
        conjunct.__dict__["_exclusion"] = cached
    return cached[0]


def _compute_conjunct_exclusion(conjunct: BoolTemplate) -> Optional[FrozenSet[str]]:
    if conjunct.kind != "not":
        return None if _accepted_atom_labels(conjunct) else frozenset()
    inner = conjunct.operands[0]
    excluded: Set[str] = set()
    for item in inner.operands if inner.kind == "or" else (inner,):
        if item.kind == "atom" and item._atom_name().startswith(_ACCEPTED_ATOM_PREFIX):
            excluded.add(item._atom_name()[len(_ACCEPTED_ATOM_PREFIX) :])
        elif _accepted_atom_labels(item):
            return None
    return frozenset(excluded)


def _excludes(exclusions: Sequence[FrozenSet[str]], label: str) -> bool:
    return any(label in labels for labels in exclusions)


def _priority_ranking_separates_cases(
    cases: Sequence[CycleCase], exclusions: Mapping[str, Sequence[FrozenSet[str]]]
) -> bool:
    """Return whether the cases can be ranked so each excludes all before it.

    Such a ranking separates every pair, and a declaration-priority tree has
    one: each case excludes exactly the cases that expansion found before it.
    The cases are ranked by the summed size of their excluded sets, which under
    such a tree is the number of cases before them, and the ranking is then
    checked without visiting pairs: an excluded set whose cases hold
    consecutive ranks is an interval, and a case passes when its intervals
    cover every lower rank.  Each set is measured once however many cases
    share it.  The check is sound for any ranking, so a ``False`` answer only
    means this one did not work; the caller then compares pairs.

    :param cases: Accepted cases.
    :type cases: Sequence[CycleCase]
    :param exclusions: Excluded label sets of each case, by case label.
    :type exclusions: Mapping[str, Sequence[FrozenSet[str]]]
    :return: Whether the ranking proves every pair separated.
    :rtype: bool
    """
    cases = sorted(
        cases, key=lambda case: sum(len(labels) for labels in exclusions[case.label])
    )
    position = {case.label: index for index, case in enumerate(cases)}
    spans: Dict[int, Optional[Tuple[int, int]]] = {}
    for index, case in enumerate(cases):
        covered = []
        for labels in exclusions[case.label]:
            key = id(labels)
            if key not in spans:
                indexes = [position.get(label) for label in labels]
                span = None
                if None not in indexes:
                    low, high = min(indexes), max(indexes)
                    if high - low + 1 == len(indexes):
                        span = (low, high)
                spans[key] = span
            if spans[key] is not None:
                covered.append(spans[key])
        reach = 0
        for low, high in sorted(covered):
            if low > reach:
                break
            reach = max(reach, high + 1)
        if reach < index:
            return False
    return True


def _condition_uses_exact_accepted_complement(
    condition: BoolTemplate, labels: Sequence[str]
) -> bool:
    exclusions = [
        BoolTemplate.atom("%s%s" % (_ACCEPTED_ATOM_PREFIX, label)) for label in labels
    ]
    expected = (
        BoolTemplate.not_(BoolTemplate.or_(*exclusions))
        if exclusions
        else BoolTemplate.true()
    )
    return _canonical_key(condition) == _canonical_key(expected)


def _event_uses_from_paths(
    domain: BmcDomain, paths: Sequence[str], polarity: str, reason: str
) -> Tuple[EventUse, ...]:
    result = []
    for path in sorted(set(paths)):
        try:
            entry = domain.event_by_path(path)
        except InvalidBmcDomain as err:
            # InvalidBmcDomain: domain.event_by_path rejects event paths copied
            # from malformed macro control atoms.
            raise InvalidBmcEncoding(str(err)) from err
        result.append(EventUse(entry.id, entry.path, polarity, reason))
    return tuple(result)


def _event_uses_from_condition(
    condition: BoolTemplate, domain: BmcDomain, polarity: str, reason: str
) -> Tuple[EventUse, ...]:
    return _event_uses_from_paths(
        domain, _event_atom_paths(condition), polarity, reason
    )


def _normalize_accepted_cases(
    accepted_cases: Sequence["CycleCase"],
    source: MacroStepSource,
    helper_name: str,
    allowed_kinds: Sequence[str],
) -> Tuple["CycleCase", ...]:
    if not isinstance(accepted_cases, (list, tuple)):
        raise InvalidBmcEncoding("accepted_cases must be a sequence.")
    accepted = tuple(accepted_cases)
    allowed = tuple(allowed_kinds)
    if not allowed or not all(kind in _ACCEPTED_CASE_KINDS for kind in allowed):
        raise _internal_bmc_error(  # pragma: no cover
            "_normalize_accepted_cases only accepts ordinary macro case kind policies."
        )
    if not all(isinstance(item, CycleCase) for item in accepted):
        raise InvalidBmcEncoding("accepted_cases must contain CycleCase objects.")
    for case in accepted:
        if case.kind not in allowed:
            raise InvalidBmcEncoding(
                "accepted_cases for %s may only contain ordinary accepted cases with kinds %r."
                % (helper_name, allowed)
            )
        if not _is_model_or_terminate_target(case):
            raise InvalidBmcEncoding(
                "accepted_cases for %s must target model states or terminate."
                % helper_name
            )
        if case.source_state_id != source.source_state_id:
            raise InvalidBmcEncoding(
                "accepted case source id must match %s source." % helper_name
            )
        if case.source_state_path != source.source_state_path:
            raise InvalidBmcEncoding(
                "accepted case source path must match %s source." % helper_name
            )
    return accepted


@dataclass(frozen=True)
class EvaluationPoint:
    """One guard check or action block the runtime evaluates during a cycle.

    A formal lists its points in the order the runtime evaluates them.  That
    includes the eager candidate checks of speculative validation and points
    on paths that later fail, which never become a case.  A point is what can
    raise a runtime error: ``condition`` says when the runtime reaches it,
    and the chain of ``parent`` points says which values it sees.

    :param parent: Previous point on the same path, or ``None`` for the first
        point; not compared.
    :type parent: Optional[EvaluationPoint]
    :param condition: Condition under which the runtime evaluates the point.
    :type condition: BoolTemplate
    :param guard: Guard checked at this point, defaults to ``None``.
    :type guard: Optional[GuardRequirement], optional
    :param block: Action block executed at this point, defaults to ``None``.
    :type block: Optional[ActionBlock], optional
    :raises InvalidBmcEncoding: If the fields are inconsistent.

    Example::

        >>> from pyfcstm.model.expr import parse_expr
        >>> guard = GuardRequirement('g0', 0, 'Root', 'Root -> A', parse_expr('x > 0'), 'positive', 'transition_guard', 0)
        >>> EvaluationPoint(None, BoolTemplate.true(), guard=guard).guard.requirement_id
        'g0'
    """

    parent: Optional["EvaluationPoint"] = field(compare=False, repr=False)
    condition: BoolTemplate
    guard: Optional[GuardRequirement] = None
    block: Optional[ActionBlock] = None

    def __post_init__(self) -> None:
        if self.parent is not None and not isinstance(self.parent, EvaluationPoint):
            raise InvalidBmcEncoding("parent must be EvaluationPoint.")
        if not isinstance(self.condition, BoolTemplate):
            raise InvalidBmcEncoding("condition must be BoolTemplate.")
        if (self.guard is None) == (self.block is None):
            raise InvalidBmcEncoding("an evaluation point is either a guard or a block.")
        if self.guard is not None and not isinstance(self.guard, GuardRequirement):
            raise InvalidBmcEncoding("guard must be GuardRequirement.")
        if self.block is not None and not isinstance(self.block, ActionBlock):
            raise InvalidBmcEncoding("block must be ActionBlock.")


@dataclass(frozen=True)
class CycleCase:
    """One macro-step relation case before solver lowering.

    :param kind: Case kind such as ``"transition"``, ``"fallback"``,
        ``"absorb"``, or ``"delta"``.
    :type kind: str
    :param source_state_id: Domain state id of the source boundary.
    :type source_state_id: int
    :param source_state_path: Source path used by the case label.
    :type source_state_path: str
    :param target_state_id: Domain state id of the target boundary.
    :type target_state_id: int
    :param target_state_path: Target path used by the case label.
    :type target_state_path: str
    :param label: Stable label in ``source_path::case_kind::target_path::ordinal``
        form.
    :type label: str
    :param condition: Bare control-path condition without a source-state guard.
    :type condition: BoolTemplate
    :param action_blocks: Runtime action blocks executed by this path.
    :type action_blocks: Tuple[ActionBlock, ...]
    :param used_events: Event inputs read by this case, defaults to ``()``.
    :type used_events: Tuple[EventUse, ...], optional
    :param guard_requirements: Guard requirements read by this case, defaults to
        ``()``.
    :type guard_requirements: Tuple[GuardRequirement, ...], optional
    :param priority_exclusions: Priority masks applied by this case, defaults to
        ``()``.
    :type priority_exclusions: Tuple[PriorityExclusion, ...], optional
    :param failed_conditions: Diagnostic-only failed candidate conditions,
        defaults to ``()``.
    :type failed_conditions: Tuple[BoolTemplate, ...], optional
    :param consumed_events: Canonical event paths consumed by executed evented
        transitions in micro-step order. Paths may repeat when one Boolean
        event presence enables several transitions, defaults to ``()``.
    :type consumed_events: Tuple[str, ...], optional
    :param domain: Optional domain used for eager validation, defaults to
        ``None``.
    :type domain: BmcDomain, optional
    :param transitions: Labels of the transitions the path commits, in the order
        it commits them and in the format the simulator's execution trace uses
        (``owner::index::source->target``).  They are replay evidence, not part
        of the canonical form; defaults to ``()``.
    :type transitions: Tuple[str, ...], optional

    Example::

        >>> case = CycleCase('transition', 0, 'Root', 0, 'Root', 'Root::transition::Root::0', BoolTemplate.true(), ())
        >>> case.condition.evaluate({})
        True
        >>> case.transitions
        ()
    """

    kind: str
    source_state_id: int
    source_state_path: str
    target_state_id: int
    target_state_path: str
    label: str
    condition: BoolTemplate
    action_blocks: Tuple[ActionBlock, ...]
    used_events: Tuple[EventUse, ...] = ()
    guard_requirements: Tuple[GuardRequirement, ...] = ()
    priority_exclusions: Tuple[PriorityExclusion, ...] = ()
    failed_conditions: Tuple[BoolTemplate, ...] = ()
    consumed_events: Tuple[str, ...] = ()
    domain: Optional[BmcDomain] = field(default=None, repr=False, compare=False)
    transitions: Tuple[str, ...] = field(default=(), repr=False, compare=False)

    def __post_init__(self) -> None:
        kind = _validate_choice(self.kind, _CASE_KINDS, "case kind")
        source_id = _validate_index(self.source_state_id, "source_state_id")
        target_id = _validate_index(self.target_state_id, "target_state_id")
        source_path = _require_non_empty_string(
            self.source_state_path, "source_state_path"
        )
        target_path = _require_non_empty_string(
            self.target_state_path, "target_state_path"
        )
        label = _require_non_empty_string(self.label, "label")
        if not isinstance(self.condition, BoolTemplate):
            raise InvalidBmcEncoding("condition must be BoolTemplate.")
        _validate_condition_atom_prefixes(self.condition, "condition")
        action_blocks = tuple(self.action_blocks)
        if not all(isinstance(item, ActionBlock) for item in action_blocks):
            raise InvalidBmcEncoding("action_blocks must contain ActionBlock objects.")
        used_events = tuple(self.used_events)
        if not all(isinstance(item, EventUse) for item in used_events):
            raise InvalidBmcEncoding("used_events must contain EventUse objects.")
        guard_requirements = tuple(self.guard_requirements)
        if not all(isinstance(item, GuardRequirement) for item in guard_requirements):
            raise InvalidBmcEncoding(
                "guard_requirements must contain GuardRequirement objects."
            )
        priority_exclusions = tuple(self.priority_exclusions)
        if not all(isinstance(item, PriorityExclusion) for item in priority_exclusions):
            raise InvalidBmcEncoding(
                "priority_exclusions must contain PriorityExclusion objects."
            )
        failed_conditions = tuple(self.failed_conditions)
        if not all(isinstance(item, BoolTemplate) for item in failed_conditions):
            raise InvalidBmcEncoding(
                "failed_conditions must contain BoolTemplate objects."
            )
        for item in failed_conditions:
            _validate_condition_atom_prefixes(item, "failed_conditions")
        consumed_events = tuple(self.consumed_events)
        if not all(isinstance(item, str) and item for item in consumed_events):
            raise InvalidBmcEncoding(
                "consumed_events must contain non-empty event path strings."
            )
        positive_event_paths = {
            event_use.path
            for event_use in used_events
            if event_use.polarity == "positive"
        }
        if any(path not in positive_event_paths for path in consumed_events):
            raise InvalidBmcEncoding(
                "consumed event paths must have a positive EventUse."
            )

        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "source_state_id", source_id)
        object.__setattr__(self, "target_state_id", target_id)
        object.__setattr__(self, "source_state_path", source_path)
        object.__setattr__(self, "target_state_path", target_path)
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "action_blocks", action_blocks)
        event_by_key = {_canonical_key(item): item for item in used_events}
        object.__setattr__(
            self,
            "used_events",
            tuple(event_by_key[key] for key in sorted(event_by_key)),
        )
        object.__setattr__(
            self,
            "guard_requirements",
            tuple(sorted(guard_requirements, key=lambda item: item.requirement_id)),
        )
        object.__setattr__(
            self,
            "priority_exclusions",
            tuple(sorted(priority_exclusions, key=lambda item: item.decision_id)),
        )
        object.__setattr__(
            self,
            "failed_conditions",
            tuple(sorted(failed_conditions, key=_canonical_key)),
        )
        object.__setattr__(self, "consumed_events", consumed_events)
        self._validate_label()
        self._validate_kind_shape()
        self._validate_local_atom_links()
        if self.domain is not None:
            if not isinstance(self.domain, BmcDomain):
                raise InvalidBmcEncoding("domain must be BmcDomain.")
            self._validate_against_domain(self.domain)

    def _validate_label(self) -> None:
        parts = self.label.split("::")
        if len(parts) != 4:
            raise InvalidBmcEncoding("label must use source::kind::target::ordinal.")
        source_path, kind, target_path, ordinal = parts
        if source_path != self.source_state_path:
            raise InvalidBmcEncoding("label source path does not match case source.")
        if kind != self.kind:
            raise InvalidBmcEncoding("label case kind does not match case kind.")
        if target_path != self.target_state_path:
            raise InvalidBmcEncoding("label target path does not match case target.")
        if not ordinal or not all("0" <= char <= "9" for char in ordinal):
            raise InvalidBmcEncoding("label ordinal must be a decimal integer.")

    def _validate_kind_shape(self) -> None:
        if self.kind == "absorb":
            if self.source_state_id != self.target_state_id:
                raise InvalidBmcEncoding("absorb cases must self-loop.")
            if self.source_state_id != STATE_TERMINATE_ID:
                raise InvalidBmcEncoding(
                    "absorb cases must use the terminate sentinel."
                )
        if self.kind == "delta":
            if self.target_state_id != self.source_state_id:
                raise InvalidBmcEncoding("delta cases must self-loop source state.")
            if self.target_state_path != self.source_state_path:
                raise InvalidBmcEncoding("delta cases must self-loop source path.")

    def _validate_local_atom_links(self) -> None:
        condition_guard_ids = set(_guard_atom_ids(self.condition))
        for failed in self.failed_conditions:
            condition_guard_ids.update(_guard_atom_ids(failed))
        declared_guard_ids = {item.requirement_id for item in self.guard_requirements}
        missing = sorted(condition_guard_ids - declared_guard_ids)
        if missing:
            raise InvalidBmcEncoding(
                "guard atoms must have matching GuardRequirement: %r." % missing[0]
            )
        if len(declared_guard_ids) != len(self.guard_requirements):
            raise InvalidBmcEncoding("Duplicate guard requirement id.")
        condition_guard_ids = set(_guard_atom_ids(self.condition))
        if any(
            item.requirement_id in condition_guard_ids
            and item.after_action_block_index > len(self.action_blocks)
            for item in self.guard_requirements
        ):
            raise InvalidBmcEncoding("guard anchor exceeds action block count.")

    def _validate_against_domain(self, domain: BmcDomain) -> None:
        _validate_case_state(
            domain, self.source_state_id, self.source_state_path, "source"
        )
        _validate_case_state(
            domain, self.target_state_id, self.target_state_path, "target"
        )
        used_event_paths = set()
        for event_use in self.used_events:
            try:
                event = domain.event_by_id(event_use.event_id)
            except InvalidBmcDomain as err:
                # InvalidBmcDomain: BmcDomain lookup rejects unknown event ids
                # referenced by this case's event-use metadata.
                raise InvalidBmcEncoding(str(err)) from err
            if event.path != event_use.path:
                raise InvalidBmcEncoding("EventUse path does not match event id.")
            used_event_paths.add(event.path)
        for event_path in _event_atom_paths(self.condition) + tuple(
            path for item in self.failed_conditions for path in _event_atom_paths(item)
        ):
            try:
                domain.event_by_path(event_path)
            except InvalidBmcDomain as err:
                # InvalidBmcDomain: BmcDomain lookup rejects event atoms that
                # reference paths outside the case's domain snapshot.
                raise InvalidBmcEncoding(str(err)) from err
            if event_path not in used_event_paths:
                raise InvalidBmcEncoding(
                    "event atoms in case conditions must be listed in used_events."
                )
        for guard in self.guard_requirements:
            _validate_case_state(
                domain, guard.owner_state_id, guard.owner_state_path, "guard owner"
            )
        for block in self.action_blocks:
            _validate_case_state(
                domain, block.owner_state_id, block.owner_state_path, "action owner"
            )

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable case dictionary.

        :return: Canonical cycle-case dictionary.
        :rtype: Dict[str, object]

        Example::

            >>> case = CycleCase('transition', 0, 'Root', 0, 'Root', 'Root::transition::Root::0', BoolTemplate.true(), ())
            >>> case.to_canonical()['kind']
            'transition'
        """
        return {
            "node": "cycle_case",
            "kind": self.kind,
            "source_state_id": self.source_state_id,
            "source_state_path": self.source_state_path,
            "target_state_id": self.target_state_id,
            "target_state_path": self.target_state_path,
            "label": self.label,
            "used_events": [item.to_canonical() for item in self.used_events],
            "consumed_events": list(self.consumed_events),
            "guard_requirements": [
                item.to_canonical() for item in self.guard_requirements
            ],
            "priority_exclusions": [
                item.to_canonical() for item in self.priority_exclusions
            ],
            "action_blocks": [item.to_canonical() for item in self.action_blocks],
            "condition": self.condition.to_canonical(),
            "failed_conditions": [
                item.to_canonical() for item in self.failed_conditions
            ],
        }


@dataclass(frozen=True)
class PartitionCheckResult:
    """Summary of a source-local boolean partition self-check.

    :param variables: Free boolean atom names of the partition.
    :type variables: Tuple[str, ...]
    :param assignment_count: Number of truth-table assignments enumerated, or
        ``0`` when the partition was proved without enumeration.
    :type assignment_count: int
    :param bucket_count: Number of partition buckets.
    :type bucket_count: int

    Example::

        >>> PartitionCheckResult(('event:Root.Go',), 2, 2).to_canonical()['assignment_count']
        2
    """

    variables: Tuple[str, ...]
    assignment_count: int
    bucket_count: int

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable partition-check summary.

        :return: Canonical self-check summary.
        :rtype: Dict[str, object]

        Example::

            >>> PartitionCheckResult((), 1, 1).to_canonical()['node']
            'partition_check_result'
        """
        return {
            "node": "partition_check_result",
            "variables": list(self.variables),
            "assignment_count": self.assignment_count,
            "bucket_count": self.bucket_count,
            "scope": "build-time-self-check",
        }


def _is_model_or_terminate_target(case: CycleCase) -> bool:
    if case.target_state_id == STATE_TERMINATE_ID:
        return case.target_state_path == TERMINATE_CASE_PATH
    return (
        case.target_state_id >= 0 and case.target_state_path not in _RESERVED_CASE_PATHS
    )


@dataclass(frozen=True)
class MacroStepFormal:
    """Source-local macro-step case buckets.

    :param source: Source profile that produced these buckets.
    :type source: MacroStepSource
    :param success_cases: Ordinary relation cases such as transitions,
        fallbacks, and absorbs.
    :type success_cases: Tuple[CycleCase, ...]
    :param delta_cases: Semantic delta relation cases, defaults to ``()``.
    :type delta_cases: Tuple[CycleCase, ...], optional
    :param build_diagnostic_conditions: Build/encoder diagnostic conditions,
        defaults to ``()``.
    :type build_diagnostic_conditions: Tuple[BoolTemplate, ...], optional
    :param evaluation_points: Guard checks and action blocks in runtime
        evaluation order, used to locate runtime errors; not compared,
        defaults to ``()``.
    :type evaluation_points: Tuple[EvaluationPoint, ...], optional

    Example::

        >>> from pyfcstm.bmc.domain import build_bmc_domain
        >>> from pyfcstm.bmc.macro import MacroStepFormal, terminated_absorb_case
        >>> from pyfcstm.bmc.source import terminated_source
        >>> from pyfcstm.model import load_state_machine_from_text
        >>> domain = build_bmc_domain(load_state_machine_from_text('state Root;'), 1)
        >>> formal = MacroStepFormal(terminated_source(domain), (terminated_absorb_case(domain),))
        >>> formal.cases[0].kind
        'absorb'
    """

    source: MacroStepSource
    success_cases: Tuple[CycleCase, ...]
    delta_cases: Tuple[CycleCase, ...] = ()
    build_diagnostic_conditions: Tuple[BoolTemplate, ...] = ()
    evaluation_points: Tuple[EvaluationPoint, ...] = field(
        default=(), compare=False, repr=False
    )

    def __post_init__(self) -> None:
        if not isinstance(self.source, MacroStepSource):
            raise InvalidBmcEncoding("source must be MacroStepSource.")
        points = tuple(self.evaluation_points)
        seen: Set[int] = set()
        for item in points:
            if not isinstance(item, EvaluationPoint):
                raise InvalidBmcEncoding("evaluation_points must contain EvaluationPoint objects.")
            if item.parent is not None and id(item.parent) not in seen:
                raise InvalidBmcEncoding("an evaluation point must follow its parent.")
            seen.add(id(item))
        object.__setattr__(self, "evaluation_points", points)
        if not isinstance(self.success_cases, (list, tuple)):
            raise InvalidBmcEncoding("success_cases must be a sequence.")
        if not isinstance(self.delta_cases, (list, tuple)):
            raise InvalidBmcEncoding("delta_cases must be a sequence.")
        if not isinstance(self.build_diagnostic_conditions, (list, tuple)):
            raise InvalidBmcEncoding("build_diagnostic_conditions must be a sequence.")
        success_cases = tuple(self.success_cases)
        delta_cases = tuple(self.delta_cases)
        diagnostics = tuple(self.build_diagnostic_conditions)
        if not all(isinstance(item, CycleCase) for item in success_cases):
            raise InvalidBmcEncoding("success_cases must contain CycleCase objects.")
        if not all(isinstance(item, CycleCase) for item in delta_cases):
            raise InvalidBmcEncoding("delta_cases must contain CycleCase objects.")
        if not all(isinstance(item, BoolTemplate) for item in diagnostics):
            raise InvalidBmcEncoding(
                "build_diagnostic_conditions must contain BoolTemplate objects."
            )
        success_cases = tuple(sorted(success_cases, key=lambda item: item.label))
        delta_cases = tuple(sorted(delta_cases, key=lambda item: item.label))
        diagnostics = tuple(sorted(diagnostics, key=_canonical_key))
        object.__setattr__(self, "success_cases", success_cases)
        object.__setattr__(self, "delta_cases", delta_cases)
        object.__setattr__(self, "build_diagnostic_conditions", diagnostics)
        self._validate_buckets()

    @property
    def cases(self) -> Tuple[CycleCase, ...]:
        """Return ordinary and delta relation cases in stable order.

        :return: ``success_cases + delta_cases``.
        :rtype: Tuple[CycleCase, ...]

        Example::

            >>> source = MacroStepSource('entry', 'initial', 0, 'Root')
            >>> case = CycleCase('delta', 0, 'Root', 0, 'Root', 'Root::delta::Root::0', BoolTemplate.true(), ())
            >>> MacroStepFormal(source, (), (case,)).cases[0].kind
            'delta'
        """
        return self.success_cases + self.delta_cases

    def _validate_buckets(self) -> None:
        if not self.success_cases and not self.delta_cases:
            raise InvalidBmcEncoding(
                "MacroStepFormal must contain at least one relation case."
            )
        labels = set()
        for case in self.cases:
            if case.label in labels:
                raise InvalidBmcEncoding("Duplicate cycle case label: %r." % case.label)
            labels.add(case.label)
            if case.source_state_id != self.source.source_state_id:
                raise InvalidBmcEncoding("case source id must match formal source.")
            if case.source_state_path != self.source.source_state_path:
                raise InvalidBmcEncoding("case source path must match formal source.")
            self._validate_case_domain_contract(case)
        self._validate_accepted_atom_registry(labels)
        for case in self.success_cases:
            if case.kind == "delta":
                raise InvalidBmcEncoding("success_cases must not contain delta cases.")
            self._validate_success_case_shape(case)
        if self.delta_cases and not self.source.allows_semantic_delta:
            raise InvalidBmcEncoding("delta_cases require a delta-capable source.")
        if not self.source.allows_semantic_delta and self.build_diagnostic_conditions:
            raise InvalidBmcEncoding(
                "build diagnostics are only recorded on delta-capable source formals."
            )
        if self.source.kind == "stable_leaf":
            if not any(case.kind == "fallback" for case in self.success_cases):
                raise InvalidBmcEncoding("stable leaf formal requires a fallback case.")
        if self.source.kind == "terminated":
            self._validate_sentinel_absorb(STATE_TERMINATE_ID)
        for case in self.delta_cases:
            if case.kind != "delta":
                raise InvalidBmcEncoding("delta_cases may only contain delta cases.")

    def _validate_case_domain_contract(self, case: CycleCase) -> None:
        if self.source.domain is not None:
            case._validate_against_domain(self.source.domain)

    def _validate_accepted_atom_registry(self, labels: Set[str]) -> None:
        if _shared_references_known(self.cases, labels):
            return
        # Something is unknown; the case-ordered walk below names the same
        # label as it always has.
        for case in self.cases:
            for condition in (case.condition,) + case.failed_conditions:
                for label in _accepted_atom_labels(condition):
                    if label not in labels:
                        raise InvalidBmcEncoding(
                            "accepted atom references unknown case label: %r." % label
                        )
            for priority in case.priority_exclusions:
                for label in priority.excluded_case_labels:
                    if label not in labels:
                        raise InvalidBmcEncoding(
                            "priority exclusion references unknown case label: %r."
                            % label
                        )

    def _validate_success_case_shape(self, case: CycleCase) -> None:
        if self.source.kind == "stable_leaf":
            if case.kind not in {"transition", "fallback"}:
                raise InvalidBmcEncoding(
                    "stable leaf success cases may only be transition or fallback."
                )
            if case.kind == "fallback" and (
                case.target_state_id != self.source.source_state_id
                or case.target_state_path != self.source.source_state_path
            ):
                raise InvalidBmcEncoding("fallback cases must self-loop source.")
            if case.kind == "transition" and not _is_model_or_terminate_target(case):
                raise InvalidBmcEncoding(
                    "stable leaf transitions must target model states or terminate."
                )
        elif self.source.kind in {"init", "entry"}:
            if case.kind not in {"transition", "initial"}:
                raise InvalidBmcEncoding(
                    "entry success cases may only be transition or initial."
                )
            if not _is_model_or_terminate_target(case):
                raise InvalidBmcEncoding(
                    "entry transition and initial cases must target model states or terminate."
                )

    def _validate_sentinel_absorb(self, sentinel_id: int) -> None:
        if sentinel_id != STATE_TERMINATE_ID:  # pragma: no cover - private guard.
            raise InvalidBmcEncoding("only terminate sentinel absorb is supported.")
        _validate_sentinel_absorb_partition(
            self.success_cases,
            sentinel_id,
            TERMINATE_CASE_PATH,
        )

    def verify_partition(self, max_assignments: int = 4096) -> PartitionCheckResult:
        """Verify that the local case buckets are complete and pairwise disjoint.

        This delegates to :func:`verify_source_partition`: small partitions are
        enumerated, and larger ones are proved from their priority shape or
        decided symbolically.

        :param max_assignments: Largest truth table to enumerate; larger
            partitions are decided without enumeration, defaults to ``4096``.
        :type max_assignments: int, optional
        :return: Partition self-check summary.
        :rtype: PartitionCheckResult
        :raises BmcBuildError: If the buckets overlap or leave a gap, an accepted
            atom names an unknown case or forms a cycle, or ``max_assignments``
            is not a positive integer.

        Example::

            >>> source = MacroStepSource('entry', 'initial', 0, 'Root')
            >>> case = CycleCase('delta', 0, 'Root', 0, 'Root', 'Root::delta::Root::0', BoolTemplate.true(), ())
            >>> MacroStepFormal(source, (), (case,)).verify_partition().bucket_count
            1
        """
        return verify_source_partition(
            self.source,
            self.success_cases,
            self.delta_cases,
            self.build_diagnostic_conditions,
            max_assignments=max_assignments,
        )

    def to_canonical(self) -> _CanonicalDict:
        """Return a JSON-stable formal dictionary.

        :return: Canonical macro-step formal.
        :rtype: Dict[str, object]

        Example::

            >>> source = MacroStepSource('entry', 'initial', 0, 'Root')
            >>> case = CycleCase('delta', 0, 'Root', 0, 'Root', 'Root::delta::Root::0', BoolTemplate.true(), ())
            >>> MacroStepFormal(source, (), (case,)).to_canonical()['source']['kind']
            'entry'
        """
        return {
            "node": "macro_step_formal",
            "source": self.source.to_canonical(),
            "success_cases": [case.to_canonical() for case in self.success_cases],
            "delta_cases": [case.to_canonical() for case in self.delta_cases],
            "build_diagnostic_conditions": [
                item.to_canonical() for item in self.build_diagnostic_conditions
            ],
        }


def case_path_condition(case: CycleCase) -> BoolTemplate:
    """Return the solver-independent control-path condition for ``case``.

    The helper intentionally returns :attr:`CycleCase.condition` without adding
    a source-state guard.  Later relation builders are responsible for building
    the final antecedent and emitting ``Implies(A, R)``.

    :param case: Case whose control-path condition should be returned.
    :type case: CycleCase
    :return: Bare case condition.
    :rtype: BoolTemplate
    :raises InvalidBmcEncoding: If ``case`` is not a cycle case.

    Example::

        >>> case = CycleCase('transition', 0, 'Root', 0, 'Root', 'Root::transition::Root::0', BoolTemplate.true(), ())
        >>> case_path_condition(case).evaluate({})
        True
    """
    if not isinstance(case, CycleCase):
        raise InvalidBmcEncoding("case must be CycleCase.")
    return case.condition


def terminated_absorb_case(domain: BmcDomain) -> CycleCase:
    """Build the terminate sentinel absorb case.

    :param domain: Domain snapshot whose sentinel entries are used.
    :type domain: BmcDomain
    :return: Terminated self-loop absorb case.
    :rtype: CycleCase

    Example::

        >>> from pyfcstm.bmc.domain import build_bmc_domain
        >>> from pyfcstm.model import load_state_machine_from_text
        >>> domain = build_bmc_domain(load_state_machine_from_text('state Root;'), 1)
        >>> terminated_absorb_case(domain).kind
        'absorb'
    """
    return CycleCase(
        "absorb",
        STATE_TERMINATE_ID,
        TERMINATE_CASE_PATH,
        STATE_TERMINATE_ID,
        TERMINATE_CASE_PATH,
        "%s::absorb::%s::0" % (TERMINATE_CASE_PATH, TERMINATE_CASE_PATH),
        BoolTemplate.true(),
        (),
        domain=domain,
    )


def _case_label(source_path: str, kind: str, target_path: str, ordinal: int) -> str:
    return "%s::%s::%s::%d" % (source_path, kind, target_path, ordinal)


def _accepted_condition(accepted: Sequence[CycleCase]) -> BoolTemplate:
    if not accepted:
        return BoolTemplate.false()
    return BoolTemplate.or_(
        *[
            BoolTemplate.atom("%s%s" % (_ACCEPTED_ATOM_PREFIX, case.label))
            for case in accepted
        ]
    )


def _priority_exclusion_for_accepted(
    decision_id: str,
    reason: str,
    accepted: Sequence[CycleCase],
) -> Optional[PriorityExclusion]:
    if not accepted:
        return None
    event_paths = sorted(
        {event.path for case in accepted for event in case.used_events}
    )
    guard_ids = sorted(
        {guard.requirement_id for case in accepted for guard in case.guard_requirements}
    )
    return PriorityExclusion(
        decision_id,
        reason,
        tuple(case.label for case in accepted),
        _accepted_condition(accepted),
        tuple(event_paths),
        tuple(guard_ids),
    )


def build_fallback_case(
    domain: BmcDomain,
    source: MacroStepSource,
    accepted_cases: Sequence[CycleCase],
    failed_conditions: Sequence[BoolTemplate] = (),
    ordinal: int = 0,
    guard_requirements: Sequence[GuardRequirement] = (),
) -> CycleCase:
    """Build a stable leaf fallback self-cycle.

    The fallback condition negates accepted case labels rather than reusing raw
    trigger/guard predicates.  Failed candidate conditions remain diagnostic
    metadata and do not shrink the fallback region.

    :param domain: Domain snapshot whose event ids are used.
    :type domain: BmcDomain
    :param source: Stable leaf source.
    :type source: MacroStepSource
    :param accepted_cases: Accepted transition cases for the same stable leaf
        source.
    :type accepted_cases: Sequence[CycleCase]
    :param failed_conditions: Diagnostic-only failed conditions, defaults to
        ``()``.
    :type failed_conditions: Sequence[BoolTemplate], optional
    :param ordinal: Label ordinal, defaults to ``0``.
    :type ordinal: int, optional
    :param guard_requirements: Guard metadata for atoms referenced by failed
        diagnostic conditions, defaults to ``()``.
    :type guard_requirements: Sequence[GuardRequirement], optional
    :return: Fallback case.
    :rtype: CycleCase
    :raises InvalidBmcEncoding: If ``source`` is not a stable leaf source.

    Example::

        >>> from pyfcstm.bmc.domain import build_bmc_domain
        >>> from pyfcstm.bmc.source import stable_leaf_source
        >>> from pyfcstm.model import load_state_machine_from_text
        >>> domain = build_bmc_domain(load_state_machine_from_text('state Root;'), 1)
        >>> source = stable_leaf_source(domain, 'Root')
        >>> build_fallback_case(domain, source, ()).condition.evaluate({})
        True
    """
    if not isinstance(source, MacroStepSource) or source.kind != "stable_leaf":
        raise InvalidBmcEncoding("fallback case requires a stable_leaf source.")
    ordinal = _validate_index(ordinal, "ordinal")
    if ordinal < 0:
        raise InvalidBmcEncoding("ordinal must be non-negative.")
    accepted = _normalize_accepted_cases(
        accepted_cases, source, "fallback", ("transition",)
    )
    if not isinstance(failed_conditions, (list, tuple)):
        raise InvalidBmcEncoding("failed_conditions must be a sequence.")
    failed = tuple(failed_conditions)
    if not all(isinstance(item, BoolTemplate) for item in failed):
        raise InvalidBmcEncoding("failed_conditions must contain BoolTemplate objects.")
    guards = tuple(guard_requirements)
    if not all(isinstance(item, GuardRequirement) for item in guards):
        raise InvalidBmcEncoding(
            "guard_requirements must contain GuardRequirement objects."
        )
    excluded = _accepted_condition(accepted)
    condition = BoolTemplate.not_(excluded) if accepted else BoolTemplate.true()
    used_events = _event_uses_from_paths(
        domain,
        [event.path for case in accepted for event in case.used_events],
        "negative",
        "fallback",
    )
    used_events += _event_uses_from_condition(condition, domain, "negative", "fallback")
    used_events += _event_uses_from_condition(
        BoolTemplate.or_(*failed), domain, "negative", "fallback"
    )
    priority = _priority_exclusion_for_accepted(
        "fallback:%s:%d" % (source.source_state_path, ordinal), "fallback", accepted
    )
    return CycleCase(
        "fallback",
        source.source_state_id,
        source.source_state_path,
        source.source_state_id,
        source.source_state_path,
        _case_label(
            source.source_state_path, "fallback", source.source_state_path, ordinal
        ),
        condition,
        (),
        used_events=used_events,
        guard_requirements=guards,
        priority_exclusions=(priority,) if priority is not None else (),
        failed_conditions=failed,
        domain=domain,
    )


def build_semantic_delta_case(
    domain: BmcDomain,
    source: MacroStepSource,
    accepted_cases: Sequence[CycleCase],
    build_diagnostic_conditions: Sequence[BoolTemplate] = (),
    failed_conditions: Sequence[BoolTemplate] = (),
    ordinal: int = 0,
    guard_requirements: Sequence[GuardRequirement] = (),
) -> CycleCase:
    """Build a non-stoppable entry uncovered-region delta case.

    The delta condition negates accepted case labels and build-diagnostic
    conditions.  Failed candidate conditions remain diagnostic metadata only.

    :param domain: Domain snapshot whose event ids are used.
    :type domain: BmcDomain
    :param source: Initial entry source.
    :type source: MacroStepSource
    :param accepted_cases: Accepted transition or initial success cases.
    :type accepted_cases: Sequence[CycleCase]
    :param build_diagnostic_conditions: Build diagnostic conditions excluded
        from semantic delta, defaults to ``()``.
    :type build_diagnostic_conditions: Sequence[BoolTemplate], optional
    :param failed_conditions: Diagnostic-only failed candidate conditions,
        defaults to ``()``.
    :type failed_conditions: Sequence[BoolTemplate], optional
    :param ordinal: Label ordinal, defaults to ``0``.
    :type ordinal: int, optional
    :param guard_requirements: Guard metadata for atoms referenced by failed
        diagnostic conditions, defaults to ``()``.
    :type guard_requirements: Sequence[GuardRequirement], optional
    :return: Semantic delta case that self-loops the source.
    :rtype: CycleCase
    :raises InvalidBmcEncoding: If ``source`` does not allow semantic delta.

    Example::

        >>> from pyfcstm.bmc.domain import build_bmc_domain
        >>> from pyfcstm.bmc.source import entry_source
        >>> from pyfcstm.model import load_state_machine_from_text
        >>> domain = build_bmc_domain(load_state_machine_from_text('state Root;'), 1)
        >>> case = build_semantic_delta_case(domain, entry_source(domain), ())
        >>> case.target_state_id == case.source_state_id
        True
    """
    if not isinstance(source, MacroStepSource) or not source.allows_semantic_delta:
        raise InvalidBmcEncoding("semantic delta case requires a delta-capable source.")
    ordinal = _validate_index(ordinal, "ordinal")
    if ordinal < 0:
        raise InvalidBmcEncoding("ordinal must be non-negative.")
    accepted = _normalize_accepted_cases(
        accepted_cases, source, "delta", ("transition", "initial")
    )
    if not isinstance(build_diagnostic_conditions, (list, tuple)):
        raise InvalidBmcEncoding("build_diagnostic_conditions must be a sequence.")
    diagnostics = tuple(build_diagnostic_conditions)
    if not all(isinstance(item, BoolTemplate) for item in diagnostics):
        raise InvalidBmcEncoding(
            "build_diagnostic_conditions must contain BoolTemplate objects."
        )
    if not isinstance(failed_conditions, (list, tuple)):
        raise InvalidBmcEncoding("failed_conditions must be a sequence.")
    failed = tuple(failed_conditions)
    if not all(isinstance(item, BoolTemplate) for item in failed):
        raise InvalidBmcEncoding("failed_conditions must contain BoolTemplate objects.")
    guards = tuple(guard_requirements)
    if not all(isinstance(item, GuardRequirement) for item in guards):
        raise InvalidBmcEncoding(
            "guard_requirements must contain GuardRequirement objects."
        )
    excluded = []
    if accepted:
        excluded.append(_accepted_condition(accepted))
    excluded.extend(diagnostics)
    condition = (
        BoolTemplate.not_(BoolTemplate.or_(*excluded))
        if excluded
        else BoolTemplate.true()
    )
    used_events = _event_uses_from_paths(
        domain,
        [event.path for case in accepted for event in case.used_events],
        "negative",
        "fallback",
    )
    used_events += _event_uses_from_condition(condition, domain, "negative", "fallback")
    used_events += _event_uses_from_condition(
        BoolTemplate.or_(*failed), domain, "negative", "fallback"
    )
    priority = _priority_exclusion_for_accepted(
        "delta:%s:%d" % (source.source_state_path, ordinal), "delta", accepted
    )
    return CycleCase(
        "delta",
        source.source_state_id,
        source.source_state_path,
        source.source_state_id,
        source.source_state_path,
        _case_label(
            source.source_state_path, "delta", source.source_state_path, ordinal
        ),
        condition,
        (),
        used_events=used_events,
        guard_requirements=guards,
        priority_exclusions=(priority,) if priority is not None else (),
        failed_conditions=failed,
        domain=domain,
    )


def _validate_accepted_references(
    registry: Mapping[str, BoolTemplate],
) -> Tuple[str, ...]:
    """Reject unknown and cyclic accepted references and order the cases.

    An accepted atom ``accepted:Y`` stands for the condition of case ``Y``.
    The references must therefore name known cases and be acyclic; the
    returned order lists every case after all the cases its condition names.

    :param registry: Case condition by case label.
    :type registry: Mapping[str, BoolTemplate]
    :return: Case labels, each after the labels it references.
    :rtype: Tuple[str, ...]
    :raises BmcBuildError: If a condition names an unknown case label or the
        accepted references form a cycle.
    """
    order = _accepted_reference_order(registry)
    if order is not None:
        return order
    # Only an invalid registry gets here.  The case-by-case walk below names
    # the label that this check has always named.
    return _accepted_references_by_case(registry)


def _accepted_reference_order(
    registry: Mapping[str, BoolTemplate],
) -> Optional[Tuple[str, ...]]:
    """Order the cases after the cases they reference, visiting each node once.

    The cases of one choice share its priority masks, so listing the labels of
    every case on its own would read each mask once per case.  This search
    runs over the condition nodes instead, entering a shared node once: a case
    leads to its condition, a node to its operands, and ``accepted:Y`` to case
    ``Y``.  Template nodes form no cycle by themselves, so a cycle in this
    graph is a cycle of accepted references.

    :param registry: Case condition by case label.
    :type registry: Mapping[str, BoolTemplate]
    :return: Case labels, each after the labels it references, or ``None`` when
        a reference is unknown or cyclic.
    :rtype: Optional[Tuple[str, ...]]
    """
    # Labels and node ids share one table; a str never equals an int.
    state: Dict[object, bool] = {}  # False while on the stack, True when done
    order: List[str] = []
    for root in registry:
        if root in state:
            continue
        state[root] = False
        stack = [(root, iter((registry[root],)))]
        while stack:
            vertex, pending = stack[-1]
            node = next(pending, None)
            if node is None:
                stack.pop()
                state[vertex] = True
                if isinstance(vertex, str):
                    order.append(vertex)
                continue
            if node.kind == "atom":
                name = node._atom_name()
                if not name.startswith(_ACCEPTED_ATOM_PREFIX):
                    continue
                child: object = name[len(_ACCEPTED_ATOM_PREFIX) :]
                if child not in registry:
                    return None
                operands = iter((registry[child],))
            else:
                child = id(node)
                operands = iter(node.operands)
            done = state.get(child)
            if done is False:
                return None
            if done is None:
                state[child] = False
                stack.append((child, operands))
    return tuple(order)


def _accepted_references_by_case(
    registry: Mapping[str, BoolTemplate],
) -> Tuple[str, ...]:
    references = {
        label: _accepted_atom_labels(condition) for label, condition in registry.items()
    }
    for targets in references.values():
        for target in targets:
            if target not in references:
                raise BmcBuildError(
                    "accepted atom references unknown case label: %r." % target
                )
    finished: Set[str] = set()
    order: List[str] = []
    for root in references:
        if root in finished:
            continue
        # Iterative depth-first search: long priority chains must not hit the
        # interpreter recursion limit.
        visiting = {root}
        stack = [(root, iter(references[root]))]
        while stack:
            label, pending = stack[-1]
            target = next(pending, None)
            if target is None:
                visiting.discard(label)
                finished.add(label)
                order.append(label)
                stack.pop()
            elif target in visiting:
                raise BmcBuildError(
                    "accepted atom cycle detected for case label: %r." % target
                )
            elif target not in finished:
                visiting.add(target)
                stack.append((target, iter(references[target])))
    return tuple(order)


def _partition_variables(
    cases: Sequence[CycleCase], diagnostics: Sequence[BoolTemplate]
) -> Tuple[str, ...]:
    """Return the free atoms of a source partition without resolving it.

    Case conditions contribute their event and guard atoms; accepted atoms are
    definitions of other buckets, not inputs.  Build diagnostics are taken
    verbatim, exactly as the truth-table path uses them.

    :param cases: Success and delta cases.
    :type cases: Sequence[CycleCase]
    :param diagnostics: Build diagnostic conditions.
    :type diagnostics: Sequence[BoolTemplate]
    :return: Sorted free atom names.
    :rtype: Tuple[str, ...]
    """
    names: Set[str] = set()
    for case in cases:
        # Kept per node: the shared priority masks hold only accepted atoms,
        # so each contributes an empty tuple instead of its whole atom list.
        names.update(
            _kept_atoms(
                case.condition,
                "_atoms:free",
                lambda atom: not atom.startswith(_ACCEPTED_ATOM_PREFIX),
            )
        )
    for item in diagnostics:
        names.update(item.variables)
    return tuple(sorted(names))


def _truth_table_partition_result(
    cases: Sequence[CycleCase],
    diagnostics: Sequence[BoolTemplate],
    variables: Sequence[str],
    order: Sequence[str],
) -> PartitionCheckResult:
    """Enumerate every assignment of the free atoms and check each bucket.

    Accepted atoms are evaluated by definition: under each assignment the cases
    are evaluated in ``order`` and ``accepted:Y`` reads the value already
    computed for case ``Y``.  That equals evaluating the conditions with every
    accepted atom inlined, at a cost linear in the case conditions instead of
    in their inlined size.  Build diagnostics form one extra bucket, taken
    verbatim.

    :param cases: Success and delta cases whose accepted references are valid.
    :type cases: Sequence[CycleCase]
    :param diagnostics: Build diagnostic conditions.
    :type diagnostics: Sequence[BoolTemplate]
    :param variables: Free atom names to enumerate.
    :type variables: Sequence[str]
    :param order: Case labels, each after the labels it references.
    :type order: Sequence[str]
    :return: Partition self-check summary.
    :rtype: PartitionCheckResult
    :raises BmcBuildError: If the buckets overlap or leave a gap.
    """
    registry = {case.label: case.condition for case in cases}
    diagnostic = BoolTemplate.or_(*diagnostics) if diagnostics else None
    names = tuple(variables)
    gaps = []
    overlaps = []
    for values in itertools.product((False, True), repeat=len(names)):
        assignment = dict(zip(names, values))
        environment = dict(assignment)
        for label in order:
            environment[_ACCEPTED_ATOM_PREFIX + label] = registry[label].evaluate(
                environment
            )
        truths = [environment[_ACCEPTED_ATOM_PREFIX + case.label] for case in cases]
        if diagnostic is not None:
            truths.append(diagnostic.evaluate(assignment))
        true_indexes = [index for index, value in enumerate(truths) if value]
        if len(true_indexes) > 1:
            overlaps.append((assignment, true_indexes))
        elif not true_indexes:
            gaps.append(assignment)
    if overlaps or gaps:
        parts = []
        if overlaps:
            assignment, true_indexes = overlaps[0]
            parts.append("overlap at assignment %r: %r" % (assignment, true_indexes))
        if gaps:
            parts.append("gap at assignment %r" % gaps[0])
        raise BmcBuildError("partition violation: %s." % "; ".join(parts))
    return PartitionCheckResult(
        names, 2 ** len(names), len(cases) + (1 if diagnostics else 0)
    )


def _symbolic_partition_result(
    cases: Sequence[CycleCase],
    diagnostics: Sequence[BoolTemplate],
    variables: Sequence[str],
) -> PartitionCheckResult:
    """Decide a source partition exactly with z3 instead of a truth table.

    Each case becomes one boolean defined by its condition, and accepted atoms
    refer to those definitions rather than being inlined, so the formula stays
    linear in the size of the cases.  Two queries settle the partition: no
    assignment may make two buckets true, and none may make every bucket false.
    Build diagnostics form one extra bucket, taken verbatim as in the
    truth-table path.

    :param cases: Success and delta cases whose accepted references are valid.
    :type cases: Sequence[CycleCase]
    :param diagnostics: Build diagnostic conditions.
    :type diagnostics: Sequence[BoolTemplate]
    :param variables: Free atom names reported in the result.
    :type variables: Sequence[str]
    :return: Partition self-check summary with ``assignment_count == 0``.
    :rtype: PartitionCheckResult
    :raises BmcBuildError: If the buckets overlap, leave a gap, or the solver
        cannot decide the check.
    """
    # Imported here so that importing macro contracts stays solver-free.
    import z3

    free: Dict[str, Any] = {}
    defined = {case.label: z3.Bool("case:" + case.label) for case in cases}
    encoded: Dict[Tuple[int, bool], Any] = {}

    def encode(template: BoolTemplate, resolve: bool) -> Any:
        key = (id(template), resolve)
        if key in encoded:
            return encoded[key]
        if template.kind in ("true", "false"):
            value = z3.BoolVal(template.kind == "true")
        elif template.kind == "atom":
            name = template._atom_name()
            if resolve and name.startswith(_ACCEPTED_ATOM_PREFIX):
                value = defined[name[len(_ACCEPTED_ATOM_PREFIX) :]]
            else:
                if name not in free:
                    free[name] = z3.Bool(name)
                value = free[name]
        else:
            operands = [encode(item, resolve) for item in template.operands]
            if template.kind == "not":
                value = z3.Not(operands[0])
            elif template.kind == "and":
                value = z3.And(*operands)
            else:
                value = z3.Or(*operands)
        encoded[key] = value
        return value

    solver = z3.Solver()
    for case in cases:
        solver.add(defined[case.label] == encode(case.condition, True))
    buckets = [defined[case.label] for case in cases]
    if diagnostics:
        buckets.append(encode(BoolTemplate.or_(*diagnostics), False))

    def counterexample(violation: Any) -> Optional[Any]:
        solver.push()
        solver.add(violation)
        status = solver.check()
        model = solver.model() if status == z3.sat else None
        solver.pop()
        if (
            status == z3.unknown
        ):  # pragma: no cover - propositional checks always decide.
            raise BmcBuildError(
                "partition check could not be decided: %s." % solver.reason_unknown()
            )
        return model

    def assignment(model: Any) -> Dict[str, bool]:
        return {
            name: z3.is_true(model.eval(free[name], model_completion=True))
            for name in variables
            if name in free
        }

    parts = []
    overlap = counterexample(z3.Sum([z3.If(item, 1, 0) for item in buckets]) >= 2)
    if overlap is not None:
        true_indexes = [
            index
            for index, item in enumerate(buckets)
            if z3.is_true(overlap.eval(item, model_completion=True))
        ]
        parts.append(
            "overlap at assignment %r: %r" % (assignment(overlap), true_indexes)
        )
    gap = counterexample(z3.Not(z3.Or(*buckets)))
    if gap is not None:
        parts.append("gap at assignment %r" % assignment(gap))
    if parts:
        raise BmcBuildError("partition violation: %s." % "; ".join(parts))
    return PartitionCheckResult(tuple(variables), 0, len(buckets))


def _validate_sentinel_absorb_partition(
    success: Sequence[CycleCase],
    sentinel_id: int,
    sentinel_path: str,
) -> None:
    """Validate the exact shape of a sentinel self-absorb partition.

    The validator is intentionally fail-fast: if one malformed bucket violates
    several constraints, the first constraint in this function's structural
    order determines the reported message. Tests should construct one target
    violation per case when asserting specific diagnostics.

    :param success: Success bucket under validation.
    :type success: Sequence[CycleCase]
    :param sentinel_id: Fixed sentinel state id expected for the source.
    :type sentinel_id: int
    :param sentinel_path: Fixed sentinel state path expected for the source.
    :type sentinel_path: str
    :return: ``None``.
    :rtype: None
    :raises InvalidBmcEncoding: If the buckets are not a single pure sentinel
        absorb self-loop.
    """
    if len(success) != 1:
        raise InvalidBmcEncoding("sentinel absorb formal must contain one case.")
    case = success[0]
    if case.kind != "absorb":
        raise InvalidBmcEncoding("sentinel formal case must be absorb.")
    if (
        case.source_state_id != sentinel_id
        or case.target_state_id != sentinel_id
        or case.source_state_path != sentinel_path
        or case.target_state_path != sentinel_path
    ):
        raise InvalidBmcEncoding(
            "sentinel absorb case must self-loop the source sentinel."
        )
    expected_label = "%s::absorb::%s::0" % (sentinel_path, sentinel_path)
    if case.label != expected_label:
        raise InvalidBmcEncoding("sentinel absorb label must be canonical.")
    if case.condition.kind != "true":
        raise InvalidBmcEncoding("sentinel absorb condition must be true.")
    if case.action_blocks:
        raise InvalidBmcEncoding("sentinel absorb case cannot have action blocks.")
    if case.used_events:
        raise InvalidBmcEncoding("sentinel absorb case cannot use events.")
    if case.guard_requirements:
        raise InvalidBmcEncoding("sentinel absorb case cannot have guard requirements.")
    if case.priority_exclusions:
        raise InvalidBmcEncoding(
            "sentinel absorb case cannot have priority exclusions."
        )
    if case.failed_conditions:
        raise InvalidBmcEncoding("sentinel absorb case cannot have failed conditions.")


def _structural_partition_result(
    source: MacroStepSource,
    success: Sequence[CycleCase],
    delta: Sequence[CycleCase],
    diagnostics: Sequence[BoolTemplate],
    variables: Sequence[str],
) -> Optional[PartitionCheckResult]:
    if source.kind == "terminated":
        sentinel_id = STATE_TERMINATE_ID
        sentinel_path = TERMINATE_CASE_PATH
        if delta or diagnostics:
            raise _internal_bmc_error(  # pragma: no cover
                "sentinel structural partition received delta or diagnostic buckets "
                "after public preflight."
            )
        _validate_sentinel_absorb_partition(success, sentinel_id, sentinel_path)
        return PartitionCheckResult(tuple(variables), 0, 1)

    if diagnostics:
        # The shape says nothing about whether a build diagnostic overlaps an
        # accepted case, so such partitions are left to the exact check.
        return None
    cases = tuple(success) + tuple(delta)
    accepted_cases = [case for case in cases if case.kind in _ACCEPTED_CASE_KINDS]
    terminal_cases = [case for case in cases if case.kind not in _ACCEPTED_CASE_KINDS]
    # Nested declaration-priority choosers yield a tree, not one flat chain:
    # each accepted case masks only the cases of its earlier siblings, level by
    # level.  Any two accepted cases are still disjoint when one of them masks
    # the other, which is checked pairwise without enumerating atoms.
    exclusions: Dict[str, Tuple[FrozenSet[str], ...]] = {}
    for case in accepted_cases:
        excluded = _excluded_accepted_labels(case.condition)
        if excluded is None:
            return None
        exclusions[case.label] = excluded
    if not _priority_ranking_separates_cases(accepted_cases, exclusions):
        for first, second in itertools.combinations(accepted_cases, 2):
            if not _excludes(exclusions[first.label], second.label) and not _excludes(
                exclusions[second.label], first.label
            ):
                return None
    accepted_labels = [case.label for case in accepted_cases]

    if len(terminal_cases) != 1:
        return None
    terminal = terminal_cases[0]
    if terminal.kind == "fallback":
        if source.kind != "stable_leaf" or delta or diagnostics:
            return None
        if not _condition_uses_exact_accepted_complement(
            terminal.condition, accepted_labels
        ):
            return None
    elif terminal.kind == "delta":
        if not source.allows_semantic_delta:
            # Public verify_source_partition() rejects non-delta-capable delta buckets
            # before structural recognition; reaching this branch means an
            # internal caller bypassed that preflight.
            raise _internal_bmc_error(  # pragma: no cover
                "delta structural partition reached a non-entry source after "
                "public preflight."
            )
        if not _condition_uses_exact_accepted_complement(
            terminal.condition, accepted_labels
        ):
            return None
    else:  # pragma: no cover - public preflight admits only fallback/delta here.
        return None

    return PartitionCheckResult(tuple(variables), 0, len(cases))


def _validate_max_assignments(max_assignments: object) -> None:
    if (
        isinstance(max_assignments, bool)
        or not isinstance(max_assignments, int)
        or max_assignments <= 0
    ):
        raise BmcBuildError("max_assignments must be a positive integer.")


def verify_boolean_partition(
    buckets: Sequence[BoolTemplate],
    variables: Optional[Sequence[str]] = None,
    max_assignments: int = 4096,
) -> PartitionCheckResult:
    """Verify that boolean buckets are complete and pairwise disjoint.

    :param buckets: Boolean bucket conditions.
    :type buckets: Sequence[BoolTemplate]
    :param variables: Optional explicit universe variables, defaults to the
        union of bucket atoms.
    :type variables: Sequence[str], optional
    :param max_assignments: Maximum truth-table assignments, defaults to
        ``4096``.
    :type max_assignments: int, optional
    :return: Partition self-check summary.
    :rtype: PartitionCheckResult
    :raises BmcBuildError: If the partition is not exactly one or cannot be
        checked.

    Example::

        >>> a = BoolTemplate.atom('event:Root.Go')
        >>> verify_boolean_partition((a, BoolTemplate.not_(a))).assignment_count
        2
    """
    if not isinstance(buckets, (list, tuple)):
        raise BmcBuildError("partition buckets must be a sequence.")
    items = tuple(buckets)
    if not items:
        raise BmcBuildError("partition must contain at least one bucket.")
    if not all(isinstance(item, BoolTemplate) for item in items):
        raise BmcBuildError("partition buckets must be BoolTemplate objects.")
    _validate_max_assignments(max_assignments)
    if variables is None:
        names = sorted(
            set(itertools.chain.from_iterable(item.variables for item in items))
        )
    else:
        if not isinstance(variables, (list, tuple)):
            raise BmcBuildError("partition variables must be a sequence.")
        raw_names = tuple(variables)
        if not all(isinstance(name, str) and name for name in raw_names):
            raise BmcBuildError("partition variables must be non-empty strings.")
        names = sorted(set(raw_names))
    _validate_partition_atom_prefixes(items, names)
    assignment_count = 2 ** len(names)
    if assignment_count > max_assignments:
        raise BmcBuildError("partition check exceeded assignment budget.")

    gaps = []
    overlaps = []
    for values in itertools.product((False, True), repeat=len(names)):
        assignment = dict(zip(names, values))
        true_indexes = [
            index for index, item in enumerate(items) if item.evaluate(assignment)
        ]
        if len(true_indexes) != 1:
            if true_indexes:
                overlaps.append((assignment, true_indexes))
            else:
                gaps.append(assignment)
    if overlaps or gaps:
        parts = []
        if overlaps:
            assignment, true_indexes = overlaps[0]
            parts.append("overlap at assignment %r: %r" % (assignment, true_indexes))
        if gaps:
            parts.append("gap at assignment %r" % gaps[0])
        raise BmcBuildError("partition violation: %s." % "; ".join(parts))
    return PartitionCheckResult(tuple(names), assignment_count, len(items))


def verify_source_partition(
    source: MacroStepSource,
    success_cases: Sequence[CycleCase],
    delta_cases: Sequence[CycleCase] = (),
    build_diagnostic_conditions: Sequence[BoolTemplate] = (),
    max_assignments: int = 4096,
) -> PartitionCheckResult:
    """Verify one source's local case partition.

    Accepted atoms read the condition of the case they name, by definition and
    never by inlining.  A partition whose truth table fits ``max_assignments``
    is enumerated over its event and guard atoms.  A larger one is never
    rejected for its size: when every pair of accepted cases is separated by a
    negated accepted conjunct -- the declaration-priority tree that macro
    expansion builds, however deeply choosers nest -- and the terminal bucket is
    the exact complement, the shape itself proves the partition.  Any other
    shape, and any partition with build diagnostics, is decided exactly with a
    z3 encoding that keeps accepted atoms as definitions instead of inlining
    them.

    :param source: Macro-step source profile.
    :type source: MacroStepSource
    :param success_cases: Ordinary success cases.
    :type success_cases: Sequence[CycleCase]
    :param delta_cases: Semantic delta cases, defaults to ``()``.
    :type delta_cases: Sequence[CycleCase], optional
    :param build_diagnostic_conditions: Build diagnostic conditions, defaults
        to ``()``.
    :type build_diagnostic_conditions: Sequence[BoolTemplate], optional
    :param max_assignments: Largest truth table to enumerate; larger
        partitions are decided without enumeration, defaults to ``4096``.
    :type max_assignments: int, optional
    :return: Partition self-check summary; ``assignment_count`` is ``0`` when
        no truth table was enumerated.
    :rtype: PartitionCheckResult
    :raises BmcBuildError: If the buckets are not complete and disjoint, an
        accepted atom names an unknown case or forms a cycle, or
        ``max_assignments`` is not a positive integer.
    :raises InvalidBmcEncoding: If the source/case buckets have an invalid
        shape, including duplicate case labels, unsupported delta buckets or
        malformed sentinel absorb partitions.

    Example::

        >>> source = MacroStepSource('entry', 'initial', 0, 'Root')
        >>> case = CycleCase('delta', 0, 'Root', 0, 'Root', 'Root::delta::Root::0', BoolTemplate.true(), ())
        >>> verify_source_partition(source, (), (case,)).bucket_count
        1
    """
    if not isinstance(source, MacroStepSource):
        raise InvalidBmcEncoding("source must be MacroStepSource.")
    if not isinstance(success_cases, (list, tuple)):
        raise InvalidBmcEncoding("success_cases must be a sequence.")
    if not isinstance(delta_cases, (list, tuple)):
        raise InvalidBmcEncoding("delta_cases must be a sequence.")
    if not isinstance(build_diagnostic_conditions, (list, tuple)):
        raise InvalidBmcEncoding("build_diagnostic_conditions must be a sequence.")
    success = tuple(success_cases)
    delta = tuple(delta_cases)
    diagnostics = tuple(build_diagnostic_conditions)
    if source.kind == "terminated":
        if delta:
            raise InvalidBmcEncoding("sentinel absorb formal cannot have delta cases.")
        if diagnostics:
            raise InvalidBmcEncoding(
                "sentinel absorb formal cannot have build diagnostics."
            )
    if delta and not source.allows_semantic_delta:
        raise InvalidBmcEncoding("delta cases require an entry source.")
    labels: Set[str] = set()
    for case in success + delta:
        if not isinstance(case, CycleCase):
            raise InvalidBmcEncoding("partition cases must be CycleCase objects.")
        if case.label in labels:
            raise InvalidBmcEncoding("Duplicate cycle case label: %r." % case.label)
        labels.add(case.label)
        if case.source_state_id != source.source_state_id:
            raise InvalidBmcEncoding("partition case source id mismatch.")
        if case.source_state_path != source.source_state_path:
            raise InvalidBmcEncoding("partition case source path mismatch.")
    for case in success:
        if case.kind == "delta":
            raise InvalidBmcEncoding("success_cases must not contain delta cases.")
    for case in delta:
        if case.kind != "delta":
            raise InvalidBmcEncoding("delta_cases may only contain delta cases.")
    if not all(isinstance(item, BoolTemplate) for item in diagnostics):
        raise InvalidBmcEncoding(
            "build_diagnostic_conditions must contain BoolTemplate objects."
        )

    _validate_max_assignments(max_assignments)

    if source.kind == "terminated":
        structural = _structural_partition_result(
            source, success, delta, diagnostics, ()
        )
        if structural is not None:
            return structural

    if not success and not delta and not diagnostics:
        raise BmcBuildError("partition must contain at least one bucket.")
    _validate_partition_atom_prefixes(
        [case.condition for case in success + delta] + list(diagnostics)
    )
    # Accepted atoms are never inlined: an inlined condition grows exponentially
    # with chooser nesting.  Every path below reads them as definitions.
    order = _validate_accepted_references(
        {case.label: case.condition for case in success + delta}
    )
    variables = _partition_variables(success + delta, diagnostics)
    if 2 ** len(variables) <= max_assignments:
        return _truth_table_partition_result(
            success + delta, diagnostics, variables, order
        )
    structural = _structural_partition_result(
        source, success, delta, diagnostics, variables
    )
    if structural is not None:
        return structural
    return _symbolic_partition_result(success + delta, diagnostics, variables)


__all__ = [
    "BoolTemplate",
    "EventUse",
    "GuardRequirement",
    "PriorityExclusion",
    "ActionBlock",
    "EvaluationPoint",
    "CycleCase",
    "PartitionCheckResult",
    "MacroStepFormal",
    "case_path_condition",
    "terminated_absorb_case",
    "build_fallback_case",
    "build_semantic_delta_case",
    "verify_boolean_partition",
    "verify_source_partition",
]

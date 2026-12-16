"""Shared event ownership, relative lookup and ordered consumption accounting."""

from collections import Counter
from typing import Any, Dict, List, Tuple

from ..model import Configuration, Event
from ..utils.validate import ModelLookupError, ModelValueError


class _EventInputs:
    """Resolve events using the current public state and the owning model."""

    def _event_input_error(self, message: str) -> ValueError:
        """
        Create a public event-input diagnostic for ``cycle(events=...)``.

        The runtime uses this helper so unsupported event values, malformed
        containers, and unresolved event paths all cross the public API
        boundary as :class:`SimulationRuntimeEventError` rather than leaking
        Python-native container or attribute errors.

        :param message: Human-readable diagnostic message.
        :type message: str
        :return: A runtime event-input exception.
        :rtype: SimulationRuntimeEventError

        Example::

            >>> from pyfcstm.simulate import SimulationRuntimeEventError
            >>> isinstance(SimulationRuntimeEventError("bad event"), ValueError)
            True
        """
        from .runtime import SimulationRuntimeEventError

        return SimulationRuntimeEventError(message)

    def _parse_event(self, event: Any) -> Event:
        """
        Resolve a public cycle event input into a model-owned event object.

        Supported inputs are string event paths and :class:`Event` instances
        that resolve back to the current runtime's state machine. Arbitrary
        event-like objects exposing ``path_name`` are intentionally rejected so
        bare values and container elements use the same public input boundary.

        :param event: Event path string or model event object.
        :type event: Any
        :return: The resolved event instance owned by this runtime's model.
        :rtype: Event
        :raises SimulationRuntimeEventError: If the input shape is unsupported,
            the path cannot be resolved, or the object does not belong to this
            runtime's model.

        Example::

            >>> from pyfcstm.dsl import parse_with_grammar_entry
            >>> from pyfcstm.model import parse_dsl_node_to_state_machine
            >>> from pyfcstm.simulate import SimulationRuntime
            >>> dsl_code = 'state System { state Idle { event Start; } state Active; [*] -> Idle; Idle -> Active :: Start; }'
            >>> ast = parse_with_grammar_entry(dsl_code, 'state_machine_dsl')
            >>> sm = parse_dsl_node_to_state_machine(ast)
            >>> runtime = SimulationRuntime(sm)
            >>> runtime.cycle()
            CycleResult(value=None, input_events=(), consumed_events=(), unconsumed_events=(), delta=False)
            >>> runtime._parse_event('System.Idle.Start').path_name
            'System.Idle.Start'
        """
        if isinstance(event, Event):
            return self._resolve_model_event(event)
        if isinstance(event, str):
            return self._resolve_event_path(event)
        raise self._event_input_error(
            f"Unsupported event input {event!r} of type {type(event)!r}; "
            "expected an event path string or a model Event object."
        )

    def _resolve_model_event(self, event: Event) -> Event:
        """
        Resolve and validate a model event object supplied to ``cycle``.

        Event objects are accepted only when their canonical path resolves to
        the same object in the current runtime's state machine. This keeps the
        public boundary deterministic without attempting cross-model remapping.

        :param event: Event object supplied by the caller.
        :type event: Event
        :return: The matching event object from this runtime's state machine.
        :rtype: Event
        :raises SimulationRuntimeEventError: If the event path is unknown or
            resolves to a different event object.

        Example::

            >>> from pyfcstm.model import Event
            >>> event = Event(name="Go", state_path=("Root", "A"))
            >>> event.path_name
            'Root.A.Go'
        """
        try:
            resolved = self.state_machine.resolve_event(event.path_name)
        except (ModelValueError, ModelLookupError) as err:
            # ModelValueError/ModelLookupError: the caller supplied an Event
            # object whose canonical path is malformed or absent from this
            # runtime's state machine.
            raise self._event_input_error(
                f"Event object {event!r} does not resolve in this runtime: {err}"
            ) from err
        if resolved is not event:
            raise self._event_input_error(
                f"Event object {event!r} is not owned by this runtime's state machine."
            )
        return resolved

    def _resolve_event_path(self, event: str) -> Event:
        """
        Resolve a string event path using runtime-relative lookup rules.

        The resolver first honors definitely state-relative path syntax
        (leading ``/`` or ``.``). Ambiguous paths try full state-machine lookup
        before falling back to the current state, matching the historical
        ``cycle`` event-path behavior.

        :param event: Event path string supplied by the caller.
        :type event: str
        :return: The resolved event object.
        :rtype: Event
        :raises SimulationRuntimeEventError: If no supported lookup can resolve
            the path.

        Example::

            >>> isinstance('Root.A.Go', str)
            True
        """
        from .utils import is_state_resolve_event_path

        # ``cycle`` returns before it resolves any name once the runtime has
        # ended, so the stack is never empty here.
        if is_state_resolve_event_path(event):
            try:
                return self.current_state.resolve_event(event)
            except (ModelValueError, ModelLookupError) as err:
                # ModelValueError/ModelLookupError: the user-supplied
                # state-relative path is malformed or absent from the current
                # state scope.
                raise self._event_input_error(str(err)) from err

        try:
            return self.state_machine.resolve_event(event)
        except (ModelValueError, ModelLookupError):
            # ModelValueError/ModelLookupError: the path was not a valid full
            # state-machine event path, so try current-state lookup before
            # surfacing a single public diagnostic.
            try:
                return self.current_state.resolve_event(event)
            except (ModelValueError, ModelLookupError) as err:
                # ModelValueError/ModelLookupError: the same user-supplied
                # path also failed state-relative lookup.
                if isinstance(self.current_state, Configuration) and len(
                    self.current_state.leaves
                ) > 1:
                    # With several active leaves the name was resolved from
                    # each of them, and the error says why it led nowhere or
                    # to several events; the fallback wording would bury it.
                    raise self._event_input_error(str(err)) from err
                raise self._event_input_error(
                    f"Cannot resolve event path {event!r}: "
                    f"failed with both StateMachine.resolve_event and State.resolve_event. "
                    f"Last error: {err}"
                ) from err

    @staticmethod
    def _is_single_event_input(events: Any) -> bool:
        """
        Return whether ``events`` is one event value rather than a collection.

        Bare strings and model :class:`Event` objects are accepted public event
        inputs, but they should not be iterated as containers during
        normalization.

        :param events: Candidate public event input.
        :type events: Any
        :return: ``True`` if ``events`` should be parsed as one event.
        :rtype: bool

        Example::

            >>> _EventInputs._is_single_event_input("Root.A.Go")
            True
        """
        return isinstance(events, (str, Event))

    @staticmethod
    def _has_event_path_member(value: Any) -> bool:
        """
        Return whether ``value`` advertises an unsupported event path member.

        Synthetic event-like objects that expose ``path_name`` are not part of
        the public ``cycle(events=...)`` input contract. This helper first
        inspects instance dictionaries and class descriptors without reading the
        member value, so normal descriptors and properties are rejected without
        executing user code. It then falls back to normal attribute lookup only
        for dynamic ``__getattr__`` / ``__getattribute__`` implementations that
        would otherwise masquerade as plain iterable containers.

        :param value: Candidate public event input.
        :type value: Any
        :return: ``True`` if ``value`` declares a ``path_name`` member.
        :rtype: bool

        Example::

            >>> class EventLike:
            ...     path_name = "Root.A.Go"
            >>> _EventInputs._has_event_path_member(EventLike())
            True
        """
        for cls in type(value).__mro__:
            if "path_name" in cls.__dict__:
                return True

        try:
            attrs = vars(value)
        except TypeError:
            # TypeError: vars(value) raises for instances without __dict__;
            # class-level descriptors and slots were already checked above.
            attrs = {}
        if "path_name" in attrs:
            return True

        try:
            getattr(value, "path_name")
        except AttributeError:
            # AttributeError: normal Python signal that this unsupported input
            # shape does not dynamically expose a path_name member.
            return False
        return True

    def _iter_event_inputs(self, events: Any) -> List[Any]:
        """
        Normalize the public ``cycle(events=...)`` shape into event items.

        ``None`` maps to an empty list; bare string and model-event inputs map
        to a single-item list; synthetic event-like objects are rejected even if
        they are iterable; other iterables are materialized without parsing
        their elements. Unsupported non-iterable values are converted to
        :class:`SimulationRuntimeEventError` so callers see one public event
        diagnostic boundary.

        :param events: Raw ``cycle`` event argument.
        :type events: Any
        :return: Event input items to resolve.
        :rtype: List[Any]
        :raises SimulationRuntimeEventError: If ``events`` is neither
            ``None``, a single event input, nor an iterable of event inputs.

        Example::

            >>> from pyfcstm.simulate.runtime import SimulationRuntime
            >>> runtime = object.__new__(SimulationRuntime)
            >>> runtime._iter_event_inputs(None)
            []
        """
        if events is None:
            return []
        if self._is_single_event_input(events):
            return [events]
        if self._has_event_path_member(events):
            raise self._event_input_error(
                f"Unsupported event input {events!r} of type {type(events)!r}; "
                "expected an event path string, a model Event object, or an iterable "
                "of those values."
            )
        try:
            return list(events)
        except TypeError as e:
            # TypeError: list(events) raises when the caller supplied a
            # non-iterable object that is not one of the supported single-event
            # shapes. Surface the public simulate event-input diagnostic rather
            # than leaking the Python container protocol error.
            raise self._event_input_error(
                f"Unsupported event input {events!r} of type {type(events)!r}; "
                "expected an event path string, a model Event object, or an iterable "
                "of those values."
            ) from e

    def _normalize_events(self, events: Any) -> Tuple[List[Event], Dict[str, Event]]:
        """
        Normalize user-provided events into object and lookup forms.

        The runtime accepts event objects, string paths, and iterables
        containing event objects or string paths. Bare strings and model event
        objects are treated as single events, not as generic iterables. This
        helper resolves inputs into concrete :class:`Event` instances and also
        builds a dictionary keyed by :attr:`Event.path_name` so transition
        matching can perform constant-time membership checks.

        :param events: Raw event inputs for the current execution attempt.
        :type events: Any
        :return: A pair containing the resolved event list and a name-indexed mapping.
        :rtype: Tuple[List[Event], Dict[str, Event]]
        :raises SimulationRuntimeEventError: If any input item cannot be
            resolved as a supported event.

        Example::

            >>> from pyfcstm.dsl import parse_with_grammar_entry
            >>> from pyfcstm.model import parse_dsl_node_to_state_machine
            >>> ast = parse_with_grammar_entry(
            ...     'state Root { state A { event Go; } [*] -> A; }',
            ...     'state_machine_dsl',
            ... )
            >>> from pyfcstm.simulate import SimulationRuntime
            >>> runtime = SimulationRuntime(parse_dsl_node_to_state_machine(ast))
            >>> events, by_name = runtime._normalize_events("Root.A.Go")
            >>> events[0].path_name == "Root.A.Go" and "Root.A.Go" in by_name
            True
        """
        event_objects = [
            self._parse_event(event) for event in self._iter_event_inputs(events)
        ]
        d_events = {event.path_name: event for event in event_objects}
        return event_objects, d_events

    @staticmethod
    def _unconsumed_event_names(
        input_event_names: List[str], consumed_event_names: List[str]
    ) -> Tuple[str, ...]:
        """
        Compute unconsumed input events with multiset semantics.

        The returned tuple preserves input order. Each consumed event removes at
        most one matching input event; extra consumed occurrences cannot create
        negative unconsumed counts, which keeps chained transitions using the
        same event deterministic.

        :param input_event_names: Canonical input event names in normalized
            input order.
        :type input_event_names: List[str]
        :param consumed_event_names: Canonical consumed event names in
            transition execution order.
        :type consumed_event_names: List[str]
        :return: Canonical unconsumed event names in input order.
        :rtype: Tuple[str, ...]

        Example::

            >>> _EventInputs._unconsumed_event_names(
            ...     ["Root.A.Go", "Root.A.Noise", "Root.A.Go"],
            ...     ["Root.A.Go"],
            ... )
            ('Root.A.Noise', 'Root.A.Go')
        """
        remaining_consumed = Counter(consumed_event_names)
        unconsumed = []
        for event_name in input_event_names:
            if remaining_consumed[event_name] > 0:
                remaining_consumed[event_name] -= 1
            else:
                unconsumed.append(event_name)
        return tuple(unconsumed)

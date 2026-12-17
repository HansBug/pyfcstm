"""Drive a compiled session with the shared simulator semantic fixture runner."""

from tempfile import TemporaryDirectory

from pyfcstm.simulate import (
    CompiledSimulationFactory, SimulationRuntimeDfsError, UnsupportedSimulationFeature,
)
from . import simulate_semantics as fixtures


def _cycle(runtime, events):
    try:
        return runtime.cycle(events), None
    except (SimulationRuntimeDfsError, ValueError, ArithmeticError, TypeError) as error:
        # DFS errors describe non-settling cycles. Input, event and expression
        # validation report ValueError, ArithmeticError or TypeError.
        return None, error


class _Pair:
    """Use the fixture's ordinary assertions and add a differential check every step."""

    def __init__(self, reference, actual, case):
        self.reference = reference
        self.actual = actual
        self.case = case
        self.frames = []
        self.expected_history = []

    def __getattr__(self, name):
        return getattr(self.reference, name)

    def _variables(self):
        # The Python simulator supports arbitrary precision. Verify each value
        # outside int64 against a separately generated C runtime, including the
        # preceding inputs. Keep all representable columns compared to Python.
        expected = dict(self.reference.vars)
        wide = [key for key, value in expected.items()
                if isinstance(value, int) and not -(1 << 63) <= value < (1 << 63)]
        if wide:
            from .native_semantic_alignment import GENERATED_C_ALIGNMENT, _build_native_runtime

            native = _build_native_runtime(GENERATED_C_ALIGNMENT, self.case)
            try:
                for frame in self.frames:
                    native.cycle(frame.input_events, inputs=frame.inputs)
                for name in wide:
                    expected[name] = native.vars[name]
            finally:
                native.close()
        return expected

    def compare(self):
        expected, actual = self.reference, self.actual
        assert actual.is_ended == expected.is_ended
        assert actual.cycle_count == expected.cycle_count
        assert actual.last_inputs == expected.last_inputs
        assert actual.parameters == expected.parameters
        variables = self._variables()
        assert actual.vars == variables
        assert actual.outputs == {name: variables[name] for name in expected.outputs}
        if not expected.is_ended:
            assert actual.configuration == expected.configuration
        if len(expected.history) > len(self.expected_history):
            self.expected_history.append(dict(expected.history[-1], vars=variables))
        assert actual.history == self.expected_history

    def cycle(self, events):
        expected, error = _cycle(self.reference, events)
        actual, failure = _cycle(self.actual, events)
        if expected is not None:
            self.frames.append(expected)
        self.compare()
        assert fixtures._public_exception_name(error) == fixtures._public_exception_name(failure), (
            error, failure
        )
        assert actual == expected
        if isinstance(error, SimulationRuntimeDfsError):
            from .native_semantic_alignment import _dfs_error_category

            # Like the direct C runner, compare the failure category. The
            # detailed signature chain in fixture diagnostics is Python-only.
            assert _dfs_error_category(error) == _dfs_error_category(failure)
            raise error
        if error is not None:
            assert getattr(error, "kind", None) == getattr(failure, "kind", None)
            raise failure
        return expected


def check_compiled_case(case):
    """Validate construction, inputs, commit and failure against each fixture."""
    model = fixtures.build_state_machine_from_case(case)
    reference, expected_error = fixtures._capture_construction(
        lambda: fixtures._build_simulation_runtime(case)
    )
    args = fixtures._simulation_kwargs(case)
    if "parameters" in case.data:
        args["parameters"] = case.data["parameters"]
    if model.inputs:
        args["input_source"] = (
            reference._fixture_input_source if reference else fixtures._FixtureInputSource(model.inputs)
        )
    with TemporaryDirectory() as cache, CompiledSimulationFactory(model, cache_dir=cache) as factory:
        actual, error = fixtures._capture_construction(lambda: factory.create(**args))
        initial = fixtures._initial_constructor_expect(case)
        fixtures._assert_aligned_constructor_outcome(
            case, initial, reference, expected_error, actual, error
        )
        if initial is not None:
            return
        with actual:
            pair = _Pair(reference, actual, case)
            pair.compare()
            calls = fixtures._register_fixture_handlers(reference, case)
            for handler in case.data.get("handlers", ()):
                # Fixture handlers only record observations on the reference.
                # The compiled session must explicitly reject a Python callback.
                assert handler["behavior"] == "record_call"
                try:
                    actual.register_abstract_handler(handler["action"], calls.append)
                except UnsupportedSimulationFeature:
                    # The public compiled API rejects Python abstract handlers.
                    continue
                raise AssertionError("Expected Python handler registration to be rejected")
            for index, step in enumerate(case.data.get("steps", ())):
                fixtures._run_step(pair, step, case, index, handler_calls=calls)

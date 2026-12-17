"""Compiler, loading and constructor contracts at the public boundary."""

import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from pyfcstm.simulate import (
    CompiledSimulationBuildError, CompiledSimulationFactory, CompilerSpec,
    SimulationRuntime, SimulationRuntimeExpressionError, SimulationRuntimeInputSourceError,
)

pytestmark = [pytest.mark.native_toolchain, pytest.mark.unittest]


def test_preparation_is_shared_and_retriable(controller, tmp_path, monkeypatch):
    factory = CompiledSimulationFactory(controller, cache_dir=tmp_path)
    assert factory.build_info is None
    with monkeypatch.context() as context:
        context.setitem(sys.modules, "pyfcstm_native", None)
        with pytest.raises(CompiledSimulationBuildError, match="matching pyfcstm"):
            factory.prepare()
    assert factory.build_info is None
    with ThreadPoolExecutor(max_workers=4) as workers:
        assert all(item is factory for item in workers.map(lambda _: factory.prepare(), range(8)))
    built = factory.build_info
    assert factory.prepare().build_info is built
    assert built.library.path.is_absolute() and built.library.path.is_file()
    assert built.render_seconds >= 0 and built.load_seconds >= 0
    factory.close()


def test_incompatible_driver_is_rejected(controller, tmp_path, monkeypatch):
    from pyfcstm_native import _driver

    open_model = _driver.open_model

    def bad_key(path, key, layout):
        return open_model(path, key + "different", layout)

    monkeypatch.setattr(_driver, "open_model", bad_key)
    factory = CompiledSimulationFactory(controller, compiler=CompilerSpec(), cache_dir=tmp_path)
    with pytest.raises(CompiledSimulationBuildError) as failure:
        factory.prepare()
    assert failure.value.stage == "load"
    assert isinstance(failure.value.__cause__, ImportError)


def test_independent_parameters_and_initial_state(tmp_path, load_case):
    model = load_case("input_calculation")
    other = load_case("input_calculation")
    source = {"pressure": 10}
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        with pytest.raises(SimulationRuntimeInputSourceError):
            factory.create()
        with pytest.raises(ValueError, match="parameters"):
            factory.create(initial_state="Root", initial_vars={}, input_source=source)
        with pytest.raises(ValueError, match="Unknown"):
            factory.create(parameters={"missing": 0}, input_source=source)
        with pytest.raises(ValueError, match="history_size"):
            factory.create(history_size=True, input_source=source)
        with pytest.raises(ValueError, match="abstract_error_mode"):
            factory.create(abstract_error_mode="invalid", input_source=source)
        with factory.create(parameters={"gain": 0}, initial_vars={"reading": 5},
                            input_source=source) as a, factory.create(input_source=source) as b:
            a.cycle()
            b.cycle()
            assert a.outputs["reading"] == 0.0 and b.outputs["reading"] == 20.0
            assert a.parameters == {"gain": 0.0} and b.parameters == {"gain": 2.0}
            assert not a.last_cycle_was_delta
            kwargs = dict(initial_vars=b.vars, parameters=b.parameters, input_source=source)
            for start in ("Root.Running", ("Root", "Running"), b.current_state, b.configuration):
                with factory.create(initial_state=start, **kwargs) as c:
                    assert c.current_state is b.current_state and c.cycle_count == 0
            alien = SimulationRuntime(other, input_source=source)
            for start in (other.root_state, alien.configuration):
                with pytest.raises(ValueError, match="does not belong"):
                    factory.create(initial_state=start, **kwargs)
            with pytest.raises(TypeError, match="initial_state"):
                factory.create(initial_state=42, **kwargs)


def test_failed_initialization_and_read_do_not_create_a_commit(tmp_path, load_case):
    model = load_case("expression_failure_raises_expression_error")
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        for value in (True, 1.5, float("nan")):
            with pytest.raises(SimulationRuntimeExpressionError):
                factory.create(initial_vars={"counter": value})
        with pytest.raises(OverflowError):
            factory.create(initial_vars={"counter": 2 ** 63})
        with factory.create() as rt:
            for _ in range(2):
                with pytest.raises(SimulationRuntimeExpressionError) as failure:
                    rt.cycle()
                assert isinstance(failure.value.__cause__, ZeroDivisionError)
                assert failure.value.kind == "division_by_zero"
                assert rt.cycle_count == 0 and rt.vars == {"counter": 1}
                assert not rt.history and not rt.is_error_state


def test_region_names_are_not_state_paths(controller, tmp_path, off):
    with CompiledSimulationFactory(controller, cache_dir=tmp_path) as factory:
        with factory.create(input_source=off) as cold:
            initial = cold.vars
        with pytest.raises(ValueError, match="region"):
            factory.create(initial_vars=initial, initial_state="Controller.Running.Motion",
                           input_source=off)
        with pytest.raises(ValueError, match="Done"):
            factory.create(initial_vars=initial,
                           initial_state="Controller.Running{Motion: [done], Safety: [done]}",
                           input_source=off)


@pytest.mark.parametrize("version", ["0.0.0", None])
def test_driver_release_checked_before_rendering(controller, tmp_path, monkeypatch, version):
    from pyfcstm.config.meta import __VERSION__
    from pyfcstm_native import _driver

    if version is None:
        monkeypatch.delattr(_driver, "release_version", raising=False)
    else:
        monkeypatch.setattr(_driver, "release_version", lambda: version, raising=False)
    with pytest.raises(CompiledSimulationBuildError) as exc:
        CompiledSimulationFactory(controller, cache_dir=tmp_path).prepare()
    assert exc.value.stage == "load"
    assert "pyfcstm-native==" + (version or "unknown") in exc.value.log
    assert "pyfcstm[native]==" + __VERSION__ in exc.value.log
    assert not list(tmp_path.iterdir())

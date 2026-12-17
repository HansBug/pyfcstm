"""Active users retain their model and release it on close."""

import gc
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from pyfcstm.simulate import CompiledSimulationFactory
from test.testings.interrupt_injection import inject_per_line, open_descriptors

pytestmark = [pytest.mark.unittest, pytest.mark.native_toolchain]


def test_factory_close_does_not_revoke_a_live_session(controller, tmp_path, off):
    with CompiledSimulationFactory(controller, cache_dir=tmp_path) as factory:
        runtime = factory.create(history_size=0, input_source=off)
        packed = factory.pack_steps([off])
        bound = runtime.bind_step("motor")
    factory.close()
    assert runtime.run_many(packed).committed == 1
    assert bound((0, 0)) == 0
    with pytest.raises(RuntimeError):
        factory.run_cases([])
    with CompiledSimulationFactory(controller, cache_dir=tmp_path) as replacement:
        assert replacement.build_info.cache == "memory"
    runtime.close()
    runtime.close()
    with pytest.raises(RuntimeError):
        bound((0, 0))


def test_close_during_batch_keeps_native_data_alive(controller, tmp_path, off):
    factory = CompiledSimulationFactory(controller, cache_dir=tmp_path)

    def cases():
        factory.close()
        yield [off, off]

    batch = factory.run_cases(cases(), observe=["motor"], record="steps")
    assert list(batch[0].columns["motor"]) == [0, 0]
    assert batch[0].committed == 2


def test_factories_can_share_a_prepared_library(controller, tmp_path, off):
    def work(i):
        with CompiledSimulationFactory(controller, cache_dir=tmp_path) as factory:
            with factory.create(history_size=0, input_source=off) as runtime:
                runtime.run_many([off] * i)
                return factory.build_info.library.path, runtime.cycle_count

    with ThreadPoolExecutor(max_workers=4) as pool:
        values = list(pool.map(work, range(8)))
    assert len({path for path, _ in values}) == 1
    assert [count for _, count in values] == list(range(8))


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="tracks all descriptors via procfs")
def test_interrupted_load_and_execution_leave_no_handles(controller, tmp_path, off):
    from pyfcstm.simulate.compiled import factory as module

    with CompiledSimulationFactory(controller, cache_dir=tmp_path) as factory:
        library = factory.build_info.library
        with factory.create(history_size=0, input_source=off) as runtime:
            packet = factory.pack_steps([off])
            before = open_descriptors()

            def run():
                with factory.create(history_size=0, input_source=off) as fresh:
                    fresh.run_many(packet)

            report = inject_per_line(runtime.run_many, run)
            assert not report.body_windows, report.describe()
            runtime.cycle()
            assert set(open_descriptors()) == set(before)
        layout = factory._get().layout
    gc.collect()
    driver = module._require_driver()
    report = inject_per_line(module._load, lambda: module._load(driver, library, layout))
    assert not report.body_windows, report.describe()

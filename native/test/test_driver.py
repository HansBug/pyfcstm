"""Validate the private driver boundary used by every public execution path."""

import os

import pytest

_START = (None, (None, None), (None,))
_ROW = ((2, 3.0), ())
_CONTINUOUS = ((None, 0, (_ROW,)),)


def test_loader_rejects_missing_symbols_and_wrong_identity(driver_image, tmp_path):
    import pyfcstm_native._driver as driver
    path, key, digest = driver_image
    with pytest.raises(TypeError):
        driver.open_model(path)
    with pytest.raises(OSError):
        driver.open_model(str(tmp_path / "missing"), key, digest)
    with pytest.raises(ImportError, match="Missing"):
        driver.open_model(driver.__file__, key, digest)
    with pytest.raises(ImportError, match="Incompatible"):
        driver.open_model(path, key, "incorrect")
    if os.name != "nt":
        with pytest.raises(UnicodeEncodeError):
            driver.open_model("\ud800", key, digest)


def test_driver_rejects_invalid_column_shapes(library):
    for row in (None, (1,), (1.5, 2.0), (1, True), (1, float("nan")), (2 ** 80, 1.0), (1, 10 ** 500)):
        with pytest.raises((TypeError, ValueError, OverflowError)):
            library.create(_START).begin(row, ())
    session = library.create(_START)
    session.enable_fast(True)
    step = session.bind(0, (0, 1), ())
    step((-1, -1.0))
    session.begin((-1, -1), ())
    session.finish(True)
    assert session.count == 2
    with pytest.raises(TypeError):
        session.begin(None)
    for event_id in (-1, 1, "Pulse"):
        with pytest.raises(ValueError):
            session.begin(_ROW[0], (event_id,))
    assert session.count == 2
    for bad in ((None,), (None, (), (None,)), (None, (None, None), ("bad",))):
        with pytest.raises((TypeError, ValueError)):
            library.create(bad)


def test_driver_rejects_invalid_bindings_and_nonidle_calls(library):
    session = library.create(_START)
    with pytest.raises(TypeError):
        session.bind(1)
    for selection in ((-1, (0, 1), ()), (2, (0, 1), ()), (0, (0,), ()),
                      (0, (2, 0), ()), (0, (0, 1), (1,))):
        with pytest.raises(ValueError):
            session.bind(*selection)
    session.enable_fast(True)
    step = session.bind(0, (0, 1), ())
    session.begin(*_ROW)
    with pytest.raises(RuntimeError):
        step(_ROW[0])
    with pytest.raises(RuntimeError):
        session.close()
    session.finish(False)
    assert session.count == 0
    session.close()
    session.close()
    for operation in (
            lambda: session.bind(0, (0, 1), ()), lambda: session.enable_fast(True),
            lambda: session.begin(*_ROW), session.snapshot, lambda: session.count,
            lambda: session.run_many(library.pack(_CONTINUOUS, False), (), False, False, False),
    ):
        with pytest.raises(RuntimeError, match="closed"):
            operation()


def test_driver_checks_packet_dimensions_and_ownership(library):
    with pytest.raises(TypeError):
        library.pack(())
    for records, independent in (
            ((), False), (((),), True), (((None, -1, ()),), False),
            (((None, 1, ()),), False), (((None, 1, (_ROW,)),), False),
            (((_START, 0, ()),), False), (((None, 0, ()),), True),
            ((((), 0, ()),), True), (((None, 0, (None,)),), False),
            (((None, 0, ((),)),), False), (((None, 0, (((), None),)),), False),
            (((None, 0, (((), ()),)),), False),
            (((None, 0, ((_ROW[0], (1,)),)),), False),
    ):
        with pytest.raises((TypeError, ValueError)):
            library.pack(records, independent)
    packed = library.pack(((_START, 0, (_ROW,)),), True)
    session = library.create(_START)
    with pytest.raises(TypeError):
        session.run_many(packed)
    with pytest.raises(ValueError, match="operation"):
        session.run_many(packed, (), False, False, False)
    with pytest.raises(ValueError, match="observation"):
        library.run_cases(packed, (999,), True, True, True)
    result = library.run_cases(packed, (), False, False, True)
    for index in (-1, 1, 10 ** 100):
        with pytest.raises(IndexError):
            result.item(index)
    with pytest.raises(TypeError):
        result.item("invalid")


def test_signal_handoff_and_observation_growth(library):
    empty = library.pack(((_START, 0, ()),) * 8193, True)
    assert library.run_cases(empty, (), False, False, True).item(8192)[2] == 0
    pulse = (_ROW[0], (0,))
    cases = library.pack(((_START, 1, (_ROW,) + (pulse,) * 96),) * 100, True)
    trace = library.run_cases(cases, (0,), False, True, True)
    assert len(trace.item(99)[6]) == 97
    assert all(len(entries) == 1 for entries in trace.item(99)[6])
    observed = library.run_cases(cases, (0,), True, False, False)
    assert observed.item(99)[1:3] == (1, 96)
    assert len(observed.item(99)[5]) == 96


def test_commit_rollback_and_session_isolation(library):
    left, right = (library.create(_START) for _ in range(2))
    before = left.snapshot()
    assert before[0] == 0 and before[4:7] == ((0.0, 0), (2,), None)
    left.begin(*_ROW)
    assert left.snapshot()[4] == (3.0, 1)
    left.finish(False)
    assert left.snapshot() == before
    left.begin(*_ROW)
    left.finish(True)
    assert left.snapshot()[4:7] == ((3.0, 1), (2,), _ROW[0])
    assert right.snapshot() == before
    left.close()
    right.close()


def test_feedback_order_and_lifetime(library):
    session = library.create(_START)
    session.enable_fast(True)
    # Read columns in the opposite order from their FCSTM declarations.
    step = session.bind(0, (1, 0), (0,))
    value = 3.0
    for _ in range(4096):
        value = step((value, 2, -1))
    assert value == 3.0
    assert session.snapshot()[4] == (3.0, 4096)
    assert session.count == 4096
    assert step((7.5, 2, 0)) == 7.5
    assert session.count == 4097
    session.close()
    with pytest.raises(RuntimeError, match="closed"):
        step((1.0, 2, -1))


@pytest.mark.parametrize("row, error", [
    ((1,), ValueError),
    ([2, 3.0, 0], ValueError),
    ((2, 3.0, True), TypeError),
    ((2, 3.0, 1), ValueError),
    ((2, 3.0, -2), ValueError),
    ((2, float("inf"), -1), ValueError),
    ((False, 1.0, 0), TypeError),
    ((2 ** 80, 1.0, 0), OverflowError),
    ((2, 1.0, 2 ** 80), OverflowError),
])
def test_binding_recovers_after_bad_input(library, row, error):
    session = library.create(_START)
    session.enable_fast(True)
    step = session.bind(0, (0, 1), (0,))
    assert step((2, 3.0, -1)) == 3.0
    saved = session.snapshot()
    with pytest.raises(error):
        step(row)
    assert session.snapshot() == saved
    assert step((2, 4, -1)) == 4.0
    session.close()


def test_continuous_replay_values_survive_close(library):
    session = library.create(_START)
    rows = (_ROW, ((4, 5.0), ()), ((2, 7.0), ()))
    packet = library.pack(((None, 0, rows),), False)
    result = session.run_many(packet, (1, 0), True, True, False)
    assert session.snapshot()[4] == (7.0, 3)
    assert session.count == 3
    session.close()
    status, prefix, committed, last, columns, delta, transitions, _, _, error = result.item(0)
    assert (status, prefix, committed, last, error) == (1, 0, 3, (3, 7.0), None)
    assert list(memoryview(columns[0]).cast("q")) == [1, 2, 3]
    assert list(memoryview(columns[1]).cast("d")) == [3.0, 2.5, 7.0]
    assert delta == bytes(3)
    assert len(transitions[0]) == 1 and transitions[1:] == ((), ())


def test_batch_resets_parameters_and_state(library):
    cases = tuple(((None, (None, None), (gain,)), 0, (_ROW,)) for gain in range(1, 257))
    packet = library.pack(cases, True)
    for _ in range(2):
        batch = library.run_cases(packet, (0, 1), False, False, False)
        assert batch.first_error == -1
        for i in range(256):
            assert batch.item(i)[:4] == (1, 0, 1, (1.5 * (i + 1), 1))


@pytest.mark.parametrize("stop", [False, True])
@pytest.mark.parametrize("prefix, phase", [(1, 2), (2, 1)])
def test_native_error_positions_and_batch_recovery(library, stop, prefix, phase):
    bad = ((0, 7.0), ())
    packet = library.pack(((_START, prefix, (_ROW, bad)), (_START, 0, (_ROW,))), True)
    result = library.run_cases(packet, (0,), True, True, stop)
    assert result.first_error == 0
    failed = result.item(0)
    assert failed[:4] == (3, 1, 0, (3.0,))
    assert failed[7:9] == (phase, 16) and failed[9]
    assert result.item(1)[:4] == ((0, 0, 0, None) if stop else (1, 0, 1, (3.0,)))


def test_chunk_boundary_and_terminal_state(library):
    stop = ((-2, 1.0), ())
    session = library.create(_START)
    session.enable_fast(True)
    step = session.bind(1, (0, 1), ())
    packet = library.pack(((None, 0, (_ROW,) * 8193 + (stop, _ROW)),), False)
    result = session.run_many(packet, (1,), False, False, False)
    assert result.item(0)[:3] == (2, 0, 8194)
    before = session.snapshot()
    assert before[3] is None
    assert step(_ROW[0]) == before[4][1]
    assert session.snapshot() == before
    assert session.run_many(packet, (), True, True, False).item(0)[:3] == (2, 0, 0)
    session.close()


def test_delta_and_observed_termination(library):
    wait = ((-3, 1.0), ())
    stop = ((-2, 1.0), ())
    packet = library.pack(((_START, 0, (wait, _ROW, stop, _ROW)),), True)
    outcome = library.run_cases(packet, (0,), True, True, False).item(0)
    assert outcome[:3] == (2, 0, 3)
    assert outcome[5] == bytes([1, 0, 0])
    assert tuple(map(len, outcome[6])) == (0, 1, 1)


def test_hot_start_and_failed_initialization(library):
    valid = ("Meter.A", (3.0, 99), (4,))
    unknown = ("Meter.Missing", (3.0, 0), (4,))
    packet = library.pack(((unknown, 0, ()), (valid, 0, (_ROW,))), True)
    batch = library.run_cases(packet, (0, 1), True, True, False)
    assert batch.first_error == 0
    assert batch.item(0)[:4] == (3, 0, 0, None)
    assert batch.item(0)[7] == 0
    assert batch.item(1)[:4] == (1, 0, 1, (6.0, 100))


def test_sparse_transition_rows_after_termination_and_failure(library):
    stop = ((-2, 1.0), ())
    wait = ((-3, 1.0), ())
    bad = ((0, 1.0), ())
    pulse = (_ROW[0], (0,))
    hot = ("Meter.A", (3.0, 99), (4,))
    # The input suffixes after stop and bad never commit. A case beginning
    # with an empty journal must start after the previous case's last entry.
    packet = library.pack((
        (_START, 0, (_ROW, stop, pulse, pulse)),
        (_START, 2, (wait, _ROW, _ROW, pulse, bad, pulse)),
        (hot, 0, (_ROW, _ROW, pulse)),
    ), True)
    batch = library.run_cases(packet, (), False, True, False)
    assert batch.first_error == 1
    ended, failed, resumed = (batch.item(i) for i in range(3))
    assert ended[:3] == (2, 0, 2)
    assert failed[:3] == (3, 2, 2)
    assert resumed[:3] == (1, 0, 3)
    assert tuple(map(len, ended[6])) == (1, 1)
    assert tuple(map(len, failed[6])) == (0, 1, 0, 1)
    assert tuple(map(len, resumed[6])) == (0, 0, 1)
    assert failed[6][1] == ended[6][0]
    assert failed[6][-1] == resumed[6][-1] and resumed[6][-1][0][1] == 0

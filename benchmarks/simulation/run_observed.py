"""Pair column and committed transition capture against an instrumented direct loop."""

import ctypes as c
import hashlib
import math
from time import perf_counter_ns

from pyfcstm.model import load_state_machine_from_file
from pyfcstm.render.c_kernel import event_paths
from pyfcstm.simulate import CompiledSimulationFactory

from .run import inputs
from .run_batch import Number, Table, controls
from .workloads import FIXTURES, PROFILES


class Trace(c.Structure):
    _fields_ = [("value", Number), ("delta", c.c_int32), ("count", c.c_int32),
                ("taken", (c.c_int32 * 2) * 16)]


def _read(table, batch, watch):
    """Rebuild all C observations, including event IDs and prefix transitions."""
    observed = (Trace * table.nrows)()
    for i, result in enumerate(batch):
        frames = result.prefix_transitions + result.transitions
        if len(frames) != result.prefix_committed + result.committed:
            raise ValueError("Missing transition rows")
        for j, transitions in enumerate(frames):
            row = observed[table.bounds[2 * i] + j]
            row.count = len(transitions)
            for k, taken in enumerate(transitions):
                row.taken[k][0] = taken.transition_id
                row.taken[k][1] = -1 if taken.event_id is None else taken.event_id
            if j >= result.prefix_committed:
                index = j - result.prefix_committed
                row.delta = result.delta_flags[index]
                setattr(row.value, table.member, result.columns[watch][index])
    return bytes(observed)


def measure(model, rows, events, watch, factory, root, name, rounds, core, repeat=1):
    """Compare 256 cases with two prefix ticks and 16 observed ticks each."""
    table = Table(model, rows, events, watch, [16] * 256, False)
    exe, control = controls(root / "control", "_trace")
    control.argtypes = [*control.argtypes, c.POINTER(Trace)]
    trace = (Trace * table.nrows)()
    packed = factory.pack_cases(table.cases)
    if control(*table.args, trace):
        raise ValueError("Direct observation failed")
    expected = bytes(trace)
    for pair in range(rounds):
        times = {"A": [], "B": []}
        standalone_a = table.standalone(exe, repeat, trace)
        for side in ("ABBA" if pair % 2 == 0 else "BAAB"):
            start = perf_counter_ns()
            if side == "A":
                for _ in range(repeat):
                    if control(*table.args, trace):
                        raise ValueError("Direct observation failed")
                elapsed = perf_counter_ns() - start
                if bytes(trace) != expected:
                    raise ValueError("Non-deterministic transition control")
            else:
                for _ in range(repeat):
                    batch = factory.run_cases(packed, observe=(watch,), record="steps", transitions=True)
                elapsed = perf_counter_ns() - start
                read = perf_counter_ns()
                materialized = tuple(batch)
                read_ns = perf_counter_ns() - read
                _, committed = table.verify(materialized, watch)
                seen = _read(table, materialized, watch)
                if seen != expected:
                    raise ValueError(f"Transition or value mismatch for {name}")
            times[side].append(elapsed)
        standalone_b = table.standalone(exe, repeat, trace)
        workload = "256x16-step-trace" if repeat == 1 else "256x16-step-trace-repeated"
        yield dict(model=name, kind="observed", workload=workload, core=core, pair=pair,
                   repeat=repeat, ticks=table.nrows, committed=committed, prefix_ticks=512,
                   candidate_a=times["B"][0], candidate_b=times["B"][1], reference_a=times["A"][0],
                   reference_b=times["A"][1], standalone_a=standalone_a, standalone_b=standalone_b,
                   materialize_ns=read_ns, digest=hashlib.sha256(seen).hexdigest(),
                   reference_digest=hashlib.sha256(expected).hexdigest())


def measure_model(root, name, rounds, core):
    model = load_state_machine_from_file(str(FIXTURES / (name + ".fcstm")))
    watch = next(iter(model.output_variables or model.persistent_variables))
    events = tuple(event_paths(model))
    with CompiledSimulationFactory(model, cache_dir=root / "cache") as factory:
        rows = inputs(model, events)
        # Retain the one-batch cost and measure sustained recording with
        # the same test-step budget as independent replay without tracing.
        for repeat in (1, math.ceil(PROFILES["release"][2] / (256 * 16))):
            yield from measure(model, rows, events, watch, factory, root, name, rounds, core, repeat)

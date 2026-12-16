"""Monitor one continuous feedback session and bounded-memory case batches."""

import argparse
import hashlib
import os
from pathlib import Path
from time import perf_counter_ns

import psutil

from pyfcstm.model import load_state_machine_from_file
from pyfcstm.render.c_kernel import event_paths
from pyfcstm.simulate import CompiledSimulationFactory

from .report import write_csv
from .run import build_control, fingerprint, inputs, snapshot
from .run_batch import Table, controls
from .workloads import FIXTURES, MODELS


def resources(process):
    handles = process.num_handles() if os.name == "nt" else process.num_fds()
    return dict(rss=process.memory_info().rss, handles=handles)


def _window(step, rows, last, count):
    before = perf_counter_ns()
    for i in range(count):
        last = step(tuple(rows[(i + (int(last) & 1)) & 4095]))
    return perf_counter_ns() - before, last


def feedback(process, model, factory, direct, watch, events, windows, steps):
    """Never reset either participant between windows."""
    source = dict.fromkeys(model.inputs, 0)
    rows = inputs(model, events)
    direct.reset()
    with factory.create(history_size=0, input_source=source) as rt:
        bound = rt.bind_step(watch, event_choices=events)
        methods = {"candidate": bound, "control": direct.step}
        last = dict.fromkeys(methods, 0)
        for window in range(windows):
            times = {}
            order = list(methods)
            for name in (order if window % 2 else order[::-1]):
                times[name], last[name] = _window(methods[name], rows, last[name], steps)
            expected = fingerprint(direct.snapshot(), last["control"])
            seen = fingerprint(snapshot(rt), last["candidate"])
            if seen != expected or rt.cycle_count != (window + 1) * steps or rt.is_ended:
                raise ValueError(f"Feedback diverged at window {window}")
            yield dict(window=window, committed=rt.cycle_count, candidate_ns=times["candidate"],
                       reference_ns=times["control"], digest=seen, reference_digest=expected,
                       **resources(process))


def cases(process, model, factory, directory, watch, events, target):
    """Regenerate concrete rows per chunk and compare all case summaries."""
    exe, native = controls(directory / "control")
    block = 4096
    for start in range(0, target, block):
        count = min(target - start, block)
        rows = inputs(model, events, seed=18733 + start, size=130 * count)
        table = Table(model, rows, events, watch, [128] * count, False)
        before = perf_counter_ns()
        packed = factory.pack_cases(table.cases)
        pack_ns = perf_counter_ns() - before
        before = perf_counter_ns()
        if native(*table.args):
            raise ValueError(f"C control failed at case {start}")
        reference = perf_counter_ns() - before
        before = perf_counter_ns()
        result = factory.run_cases(packed, observe=(watch,))
        elapsed = perf_counter_ns() - before
        before = perf_counter_ns()
        digest, committed = table.verify(result, watch)
        read_ns = perf_counter_ns() - before
        expected = hashlib.sha256(bytes(table.output)).hexdigest()
        yield dict(first=start, cases=count, committed=committed, prefix_ticks=count * 2, pack_ns=pack_ns,
                   candidate_ns=elapsed, reference_ns=reference, standalone_ns=table.standalone(exe, 1),
                   verify_ns=read_ns, digest=digest, reference_digest=expected, **resources(process))
        del rows, table, packed, result


def run(folder, mode, full):
    process = psutil.Process()
    root = folder / ("work-" + mode)
    root.mkdir(exist_ok=True, parents=True)
    model = load_state_machine_from_file(str(FIXTURES / (MODELS[0] + ".fcstm")))
    watch = next(iter(model.output_variables))
    events = tuple(event_paths(model))
    with CompiledSimulationFactory(model, cache_dir=root / "cache") as factory:
        direct = build_control(model, root, factory.build_info.library.compiler)
        if mode == "windows":
            records = feedback(process, model, factory, direct, watch, events,
                               1024 if full else 4, (1 << 20) if full else (1 << 16))
        else:
            records = cases(process, model, factory, root, watch, events, 1000000 if full else 4177)
        write_csv(folder / (mode + ".csv"), records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("windows", "million"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    run(args.output.resolve(), args.mode, args.full)


if __name__ == "__main__":
    main()

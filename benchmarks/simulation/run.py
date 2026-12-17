"""Measure a Python feedback loop against a model-specific CPython control."""

import argparse
import csv
import hashlib
import importlib.util
import os
import random
import shutil
import statistics
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import cmake
import ninja

from pyfcstm.model import load_state_machine_from_file
from pyfcstm.render import StateMachineCodeRenderer
from pyfcstm.render.c_kernel import event_paths
from pyfcstm.simulate import CompiledSimulationFactory, SimulationRuntime
from pyfcstm.template import extract_template

from .workloads import FIXTURES, HERE, MODELS, PROFILES


def build_control(model, root, compiler, trace=False):
    """Render the direct control separately using the same packaged template."""
    src, build = root / "reference", root / "control"
    with TemporaryDirectory(dir=str(root)) as parent:
        template = Path(extract_template("c", parent))
        shutil.copyfile(HERE / "direct.c.j2", template / "direct.c.j2")
        shutil.copyfile(HERE / "replay.c.j2", template / "replay.c.j2")
        StateMachineCodeRenderer(str(template)).render(model=model, output_dir=str(src))
    suffix = ".exe" if os.name == "nt" else ""
    cmake_bin = str(Path(cmake.CMAKE_BIN_DIR) / ("cmake" + suffix))
    ninja_bin = Path(ninja.BIN_DIR) / ("ninja" + suffix)
    # FindPython3 forwards paths through a CMake macro. Backslashes in a
    # Windows build path would become escape sequences on the second parse.
    # MSVC's resource compiler also needs a short CMake scratch path.
    # Keep the final controls in the output directory so that loading a
    # DLL never holds a file in the temporary tree open during cleanup.
    with TemporaryDirectory() as scratch:
        subprocess.run([cmake_bin, "-S", str(HERE), "-B", scratch, "-G", "Ninja",
                        "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_MAKE_PROGRAM:FILEPATH=" + ninja_bin.as_posix(),
                        "-DCMAKE_C_COMPILER:FILEPATH=" + Path(compiler).as_posix(),
                        "-DCONTROL_DIR:PATH=" + build.absolute().as_posix(),
                        "-DSOURCE:PATH=" + src.absolute().as_posix(),
                        "-DPython3_EXECUTABLE:FILEPATH=" + Path(sys.executable).as_posix(),
                        "-DINCLUDE_TRACE=" + ("ON" if trace else "OFF")], check=True)
        subprocess.run([cmake_bin, "--build", scratch], check=True)
    location = (build / "_control.txt").read_text("utf-8")
    spec = importlib.util.spec_from_file_location("_control", location)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def inputs(model, events, seed=18733, size=4096):
    """Precompute the same choices for all participants, outside timed regions."""
    randomizer = random.Random(seed)
    rows = []
    for _ in range(size):
        row = [randomizer.randrange(2) if item.type == "int" else randomizer.randrange(4097) / 1024
               for item in model.inputs.values()]
        if events:
            row.append(randomizer.randrange(len(events)) if randomizer.randrange(16) == 0 else -1)
        rows.append(row)
    return rows


def snapshot(runtime, delta=None):
    return (runtime.cycle_count, "" if runtime.is_ended else str(runtime.configuration),
            runtime.last_cycle_was_delta if delta is None else delta, tuple(runtime.vars.values()))


def validate(model, factory, direct, rows, watch, events, source):
    """Check every scalar and the final position before measuring throughput."""
    python = SimulationRuntime(model, history_size=0, input_source=source)
    with factory.create(history_size=0, input_source=source) as rt, \
            factory.create(history_size=0, input_source=source) as ordinary_rt:
        direct.reset()
        bound = rt.bind_step(watch, event_choices=events)
        for row in rows[:2048]:
            supplied = events[row[-1]] if events and row[-1] >= 0 else ()
            frame = dict(zip(model.inputs, row))
            result = python.cycle(supplied, inputs=frame)
            ordinary_result = ordinary_rt.cycle(supplied, inputs=frame)
            expected = python.vars[watch]
            if ordinary_result != result or snapshot(ordinary_rt) != snapshot(python, result.delta):
                raise ValueError("Ordinary cycle records differ")
            if direct.step(tuple(row)) != expected or bound(tuple(row)) != expected:
                raise ValueError("Scalar disagreement")
            if (snapshot(rt) != direct.snapshot() or rt.vars != python.vars or
                    rt.configuration != python.configuration or rt.last_cycle_was_delta != result.delta):
                raise ValueError("Configuration or value disagreement")


def drive(step, rows, count):
    # Build a fresh Python input tuple, including for zero-input event rows.
    last = 0
    start = perf_counter_ns()
    for index in range(count):
        last = step(tuple(rows[(index + (int(last) & 1)) & 4095]))
    return perf_counter_ns() - start, last


def ordinary(runtime, rows, names, events, watch):
    """Return the scalar via the ordinary dictionary-based Python API."""
    last = 0
    start = perf_counter_ns()
    for index in range(2048):
        row = rows[(index + (int(last) & 1)) & 4095]
        supplied = events[row[-1]] if events and row[-1] >= 0 else ()
        runtime.cycle(supplied, inputs=dict(zip(names, row)))
        last = runtime.vars[watch]
    return perf_counter_ns() - start, last


def measure_prefix(model, factory, rows, watch, events, source):
    reference = SimulationRuntime(model, input_source=source, history_size=0)
    with factory.create(input_source=source, history_size=0) as compiled:
        names = tuple(model.inputs)
        python_ns, result = ordinary(reference, rows, names, events, watch)
        compiled_ns, scalar = ordinary(compiled, rows, names, events, watch)
        if result != scalar or reference.vars != compiled.vars or reference.configuration != compiled.configuration:
            raise ValueError("Ordinary simulation prefix disagrees")
        with factory.create(input_source=source, history_size=0) as fast:
            bound_ns, scalar = drive(fast.bind_step(watch, event_choices=events), rows, 2048)
            if result != scalar or snapshot(fast) != snapshot(compiled):
                raise ValueError("Bound simulation prefix disagrees")
    return dict(python_ns=python_ns, cycle_ns=compiled_ns, bound_ns=bound_ns)


def memory_prefix(model, factory, rows, watch, events, source):
    """Measure Python allocations separately so tracing cannot bias timings."""
    import tracemalloc
    peaks = {}
    reference = SimulationRuntime(model, input_source=source, history_size=0)
    with factory.create(input_source=source, history_size=0) as compiled, \
            factory.create(input_source=source, history_size=0) as feedback:
        bound = feedback.bind_step(watch, event_choices=events)
        for label, runtime in (("python", reference), ("cycle", compiled), ("bound", None)):
            tracemalloc.start()
            try:
                if runtime is None:
                    drive(bound, rows, 2048)
                else:
                    ordinary(runtime, rows, tuple(model.inputs), events, watch)
                peaks[label + "_peak_traced_bytes"] = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
        if reference.vars != compiled.vars or snapshot(feedback) != snapshot(compiled):
            raise ValueError("Memory measurement diverged")
    return peaks


def fingerprint(state, scalar):
    count, position, delta, values = state
    return hashlib.sha256(repr((count, position, bool(delta), values, scalar)).encode()).hexdigest()


def measure(name, root, count, rounds, core=0, memory=False):
    root = root.absolute()
    root.mkdir(parents=True, exist_ok=True)
    model = load_state_machine_from_file(str(FIXTURES / (name + ".fcstm")))
    watch = next(iter(model.output_variables or model.persistent_variables))
    events = tuple(event_paths(model))
    source = dict.fromkeys(model.inputs, 0)
    rows = inputs(model, events)
    with CompiledSimulationFactory(model, cache_dir=root / "cache") as factory:
        direct = build_control(model, root, factory.build_info.library.compiler)
        validate(model, factory, direct, rows, watch, events, source)
        prefix = measure_prefix(model, factory, rows, watch, events, source)
        if memory:
            prefix.update(memory_prefix(model, factory, rows, watch, events, source))
        library = factory.build_info.library
        for pair in range(rounds):
            values = {}
            last = []
            digests = {}
            for mark in ("ABBA" if pair % 2 == 0 else "BAAB"):
                if mark == "A":
                    direct.reset()
                    elapsed, out = drive(direct.step, rows, count)
                    state = direct.snapshot()
                else:
                    with factory.create(history_size=0, input_source=source) as rt:
                        elapsed, out = drive(rt.bind_step(watch, event_choices=events), rows, count)
                        state = snapshot(rt)
                values.setdefault(mark, []).append(elapsed)
                last.append((state, out))
                digests[mark] = fingerprint(state, out)
            if len(set(last)) != 1 or last[0][0][0] != count:
                raise ValueError("One of the timed loops executed different work")
            yield dict(model=name, kind="binding", workload="feedback", core=core, pair=pair, ticks=count,
                       repeat=1, committed=last[0][0][0], prefix_ticks=0,
                       reference_a=values["A"][0], reference_b=values["A"][1],
                       candidate_a=values["B"][0], candidate_b=values["B"][1],
                       ratio=sum(values["A"]) / sum(values["B"]), reference_digest=digests["A"],
                       digest=digests["B"], prefix_count=2048, compiler_id=library.compiler_id,
                       compiler_version=library.version, origin=library.origin, **prefix)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=PROFILES)
    parser.add_argument("--cores", nargs="+", type=int)
    parser.add_argument("--model", choices=MODELS, action="append")
    parser.add_argument("--steps", type=int, default=1 << 20)
    parser.add_argument("--rounds", type=int, default=9)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.profile:
        from .suite import run
        run(args.profile, args.output.resolve(), args.cores)
        return
    writer = None
    with args.output.open("w", encoding="utf-8", newline="") as stream:
        for name in args.model or MODELS:
            data = list(measure(name, args.output.with_suffix("") / name, args.steps, args.rounds))
            if writer is None:
                writer = csv.DictWriter(stream, fieldnames=list(data[0]))
                writer.writeheader()
            writer.writerows(data)
            stream.flush()
            print(name, statistics.median(row["ratio"] for row in data), flush=True)


if __name__ == "__main__":
    main()

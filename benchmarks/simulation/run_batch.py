"""Pair prepacked continuous and independent replay with direct C loops."""

import argparse
import csv
import ctypes as c
import hashlib
import math
import statistics
import struct
import subprocess
from pathlib import Path
from time import perf_counter_ns

from pyfcstm.model import load_state_machine_from_file
from pyfcstm.render.c_kernel import event_paths
from pyfcstm.simulate import CompiledSimulationFactory, SimulationCase, SimulationStep

from .run import build_control, inputs
from .workloads import EXTRA, FIXTURES, MODELS, case_lengths


class Number(c.Union):
    _fields_ = [("i", c.c_int64), ("d", c.c_double)]


class Result(c.Structure):
    _fields_ = [("prefix", c.c_uint64), ("steps", c.c_uint64), ("last", Number), ("ended", c.c_uint64)]


class Table:
    """Build the arrays for the C control and the same concrete rows for Python."""

    def __init__(self, model, rows, events, watch, lengths, continuous):
        self.case_count = len(lengths)
        self.width = len(model.inputs)
        self.member = "i" if model.persistent_variables[watch].type == "int" else "d"
        self.nrows = sum(lengths) + (0 if continuous else len(lengths) * 2)
        self.output = (Result * self.case_count)()
        self.values = (Number * (self.nrows * self.width))()
        self.bounds = (c.c_size_t * (2 * self.case_count + 1))()
        offsets = (c.c_size_t * (self.nrows + 1))()
        kinds = ["i" if item.type == "int" else "d" for item in model.inputs.values()]
        empty = [0] * self.width
        prefix = [] if continuous else [empty + ([-1] if events else []),
                                         empty + ([0] if events else [])]
        cache = {}
        ids = []
        cursor = 0
        self.cases = []
        for index, length in enumerate(lengths):
            frames = []
            self.bounds[2 * index + 1] = cursor + len(prefix)
            for pos in range(length + len(prefix)):
                row = prefix[pos] if pos < len(prefix) else rows[cursor % len(rows)]
                if events and row[-1] >= 0:
                    ids.append(row[-1])
                offsets[cursor + 1] = len(ids)
                for k, kind in enumerate(kinds):
                    setattr(self.values[cursor * self.width + k], kind, row[k])
                key = tuple(row)
                if key not in cache:
                    selected = (events[row[-1]],) if events and row[-1] >= 0 else ()
                    cache[key] = SimulationStep(dict(zip(model.inputs, row)), selected)
                frames.append(cache[key])
                cursor += 1
            self.bounds[2 * index + 2] = cursor
            self.cases.append(SimulationCase(frames[len(prefix):], prefix=frames[:len(prefix)]))
        self.events = (c.c_int32 * len(ids))(*ids)
        self.offsets = offsets if ids else None
        self.args = (self.case_count, self.bounds, self.values, self.offsets, self.events, self.output)

    def standalone(self, path, repetitions, trace=None):
        header = struct.pack("@4N", self.case_count, self.nrows, len(self.events), repetitions)
        payload = header + b"".join(bytes(x) for x in self.args[1:-1] if x is not None)
        result = subprocess.run([str(path)], input=payload, stdout=subprocess.PIPE, check=True)
        if result.stdout[8:] != bytes(self.output) + (bytes(trace) if trace is not None else b""):
            raise ValueError("Standalone and in-process C results differ")
        return struct.unpack("@Q", result.stdout[:8])[0]

    def verify(self, results, watch):
        """Reconstruct the C result table from the Python view for an independent digest."""
        if len(results) != self.case_count:
            raise ValueError("Case count mismatch")
        actual = (Result * self.case_count)()
        committed = 0
        for i, record in enumerate(results):
            if record.error or record.status not in ("ended", "completed"):
                raise ValueError(f"Failed case {i}: {record.error!r}")
            item = actual[i]
            item.prefix = record.prefix_committed
            item.steps = record.committed
            item.ended = record.status == "ended"
            setattr(item.last, self.member, record.last[watch])
            committed += item.prefix + item.steps
        if bytes(self.output) != bytes(actual) or committed != self.nrows:
            raise ValueError("Incomplete or inconsistent result table")
        return hashlib.sha256(bytes(actual)).hexdigest(), committed

    def convenience(self, factory, source, watch, continuous):
        """Build fresh Python records and consume all results once, including packing."""
        def copy(steps):
            return [SimulationStep(item.inputs, item.events) for item in steps]

        start = perf_counter_ns()
        cases = [SimulationCase(copy(case.steps), prefix=copy(case.prefix)) for case in self.cases]
        middle = perf_counter_ns()
        if continuous:
            with factory.create(history_size=0, input_source=source) as runtime:
                batch = (runtime.run_many(cases[0].steps, observe=(watch,)),)
        else:
            batch = factory.run_cases(cases, observe=(watch,))
        end = perf_counter_ns()
        materialized = tuple(batch)
        read = perf_counter_ns()
        self.verify(materialized, watch)
        # The full profile runs on Linux. This is the cumulative high water
        # mark of this worker (including control arrays), sampled after read.
        import resource
        return dict(objects_ns=middle - start, raw_ns=end - middle, materialize_ns=read - end,
                    user_ns=read - start, worker_peak_rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024)


def run_pair(table, factory, control, exe, source, watch, continuous, rounds, target, full=False, first_pair=0):
    """Use one input table. Include initialization, prefix and terminal bookkeeping."""
    prefix_ticks = 0 if continuous else 2 * table.case_count
    repeat = max(1, math.ceil(target / max(1, table.nrows - prefix_ticks)))
    start = perf_counter_ns()
    packed = (factory.pack_steps(table.cases[0].steps) if continuous
              else factory.pack_cases(table.cases))
    pack_ns = perf_counter_ns() - start
    if control(*table.args):
        raise ValueError("Initial direct C run failed")
    reference_digest = hashlib.sha256(bytes(table.output)).hexdigest()
    costs = table.convenience(factory, source, watch, continuous) if full else {}
    for pair in range(first_pair, first_pair + rounds):
        measurements = {"A": [], "B": []}
        executable_a = table.standalone(exe, repeat)
        for mark in ("ABBA" if pair % 2 == 0 else "BAAB"):
            if mark == "A":
                start = perf_counter_ns()
                for _ in range(repeat):
                    if control(*table.args):
                        raise ValueError("C reference failed")
                elapsed = perf_counter_ns() - start
                if hashlib.sha256(bytes(table.output)).hexdigest() != reference_digest:
                    raise ValueError("Output table changed across repetitions")
            else:
                if continuous:
                    if repeat != 1:
                        raise ValueError("Continuous traces must execute in one call")
                    with factory.create(input_source=source, history_size=0) as runtime:
                        start = perf_counter_ns()
                        result = runtime.run_many(packed, observe=(watch,))
                        elapsed = perf_counter_ns() - start
                        results = (result,)
                else:
                    start = perf_counter_ns()
                    for _ in range(repeat):
                        results = factory.run_cases(packed, observe=(watch,))
                    elapsed = perf_counter_ns() - start
                read_start = perf_counter_ns()
                digest, committed = table.verify(results, watch)
                read_ns = perf_counter_ns() - read_start
            measurements[mark].append(elapsed)
        executable_b = table.standalone(exe, repeat)
        direct_ns, candidate_ns = map(sum, measurements.values())
        yield dict(pair=pair, repeat=repeat, ticks=table.nrows, committed=committed, prefix_ticks=prefix_ticks,
                   pack_ns=pack_ns, verify_ns=read_ns, reference_a=measurements["A"][0],
                   reference_b=measurements["A"][1], candidate_a=measurements["B"][0],
                   candidate_b=measurements["B"][1], standalone_a=executable_a,
                   standalone_b=executable_b, ratio=direct_ns / candidate_ns,
                   standalone_ratio=(executable_a + executable_b) / candidate_ns,
                   digest=digest, reference_digest=reference_digest, **costs)


def controls(folder, suffix=""):
    """Locate the executable and same-process control from one CMake build."""
    exe = Path((folder / ("standalone" + suffix + ".txt")).read_text("utf-8"))
    fn = c.CDLL((folder / ("reference" + suffix + ".txt")).read_text("utf-8")).replay
    fn.argtypes = [c.c_size_t, c.POINTER(c.c_size_t), c.POINTER(Number),
                   c.POINTER(c.c_size_t), c.POINTER(c.c_int32), c.POINTER(Result)]
    return exe, fn


def measure(root, name, args, core=0, full=False):
    root.mkdir(parents=True, exist_ok=True)
    model = load_state_machine_from_file(str(FIXTURES / (name + ".fcstm")))
    watch = next(iter(model.output_variables or model.persistent_variables))
    events = tuple(event_paths(model))
    source = dict.fromkeys(model.inputs, 0)
    rows = inputs(model, events)
    with CompiledSimulationFactory(model, cache_dir=root / "cache") as factory:
        build_control(model, root, factory.build_info.library.compiler, trace=full)
        exe, reference = controls(root / "control")
        configs = [(0, args.steps)] + [(n, length) for n in args.cases for length in args.lengths]
        if full:
            configs += sorted(EXTRA)
        for cases, length in configs:
            short = (cases, length) in EXTRA
            target = min(args.steps, 8192) if short else args.steps
            # One case cannot represent an entire length distribution in a
            # single batch. Give both controls the same rotation across pairs.
            change_table = (cases, length) == (1, 0)
            data = []
            for pair in range(args.rounds if change_table else 1):
                lengths = case_lengths(cases or 1, length, pair)
                table = Table(model, rows, events, watch, lengths, not cases)
                data.extend(run_pair(table, factory, reference, exe, source, watch, not cases,
                                     1 if change_table else args.rounds, target, full, pair))
            print("RESULT", name, cases, length, round(statistics.median(item["ratio"] for item in data), 4),
                  round(statistics.median(item["standalone_ratio"] for item in data), 4), flush=True)
            for item in data:
                yield dict(model=name, cases=cases, length=length, core=core,
                           kind="small" if short else ("cases" if cases else "many"),
                           workload=f"{cases}x{length or 'mix'}" if cases else "continuous", **item)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=MODELS, action="append")
    parser.add_argument("--steps", type=int, default=1 << 20)
    parser.add_argument("--rounds", type=int, default=9)
    parser.add_argument("--cases", type=int, nargs="+", default=[256, 4096])
    parser.add_argument("--lengths", type=int, nargs="+", default=[16, 128])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    writer = None
    with args.output.open("w", encoding="utf-8", newline="") as stream:
        for name in args.model or MODELS:
            for row in measure(args.output.absolute().with_suffix("") / name, name, args):
                if writer is None:
                    writer = csv.DictWriter(stream, fieldnames=list(row))
                    writer.writeheader()
                writer.writerow(row)
                stream.flush()


if __name__ == "__main__":
    main()

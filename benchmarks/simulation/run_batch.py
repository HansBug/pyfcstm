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

from .run import FIXTURES, MODELS, build_control, inputs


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

    def standalone(self, path, repetitions):
        header = struct.pack("@4N", self.case_count, self.nrows, len(self.events), repetitions)
        payload = header + b"".join(bytes(x) for x in self.args[1:-1] if x is not None)
        result = subprocess.run([str(path)], input=payload, stdout=subprocess.PIPE, check=True)
        if result.stdout[8:] != bytes(self.output):
            raise ValueError("Standalone and in-process C results differ")
        return struct.unpack("@Q", result.stdout[:8])[0]

    def verify(self, results, watch):
        if len(results) != self.case_count:
            raise ValueError("Case count mismatch")
        for i, actual in enumerate(results):
            control = self.output[i]
            wanted = (control.prefix, control.steps, getattr(control.last, self.member), bool(control.ended))
            seen = (actual.prefix_committed, actual.committed, actual.last[watch], actual.status == "ended")
            if actual.error or wanted != seen:
                raise ValueError(f"Case {i}: {wanted!r} != {seen!r}")
        return hashlib.sha256(bytes(self.output)).hexdigest()


def run_pair(table, factory, control, exe, source, watch, continuous, rounds, target):
    """Use one input table. Include initialization, prefix and terminal bookkeeping."""
    repeat = max(1, math.ceil(target / table.nrows))
    start = perf_counter_ns()
    packed = (factory.pack_steps(table.cases[0].steps) if continuous
              else factory.pack_cases(table.cases))
    pack_ns = perf_counter_ns() - start
    if control(*table.args):
        raise ValueError("Initial direct C run failed")
    digest = None
    for pair in range(rounds):
        measurements = {"A": [], "B": []}
        executable_ns = table.standalone(exe, repeat)
        for mark in ("ABBA" if pair % 2 == 0 else "BAAB"):
            if mark == "A":
                start = perf_counter_ns()
                for _ in range(repeat):
                    if control(*table.args):
                        raise ValueError("C reference failed")
                elapsed = perf_counter_ns() - start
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
                current = table.verify(results, watch)
                read_ns = perf_counter_ns() - read_start
                if digest is not None and current != digest:
                    raise ValueError("Output table changed across repetitions")
                digest = current
            measurements[mark].append(elapsed)
        direct_ns, candidate_ns = map(sum, measurements.values())
        yield dict(pair=pair, repeat=repeat, ticks=table.nrows, pack_ns=pack_ns, read_ns=read_ns,
                   reference_a=measurements["A"][0], reference_b=measurements["A"][1],
                   replay_a=measurements["B"][0], replay_b=measurements["B"][1],
                   standalone_ns=executable_ns, ratio=direct_ns / candidate_ns,
                   standalone_ratio=2 * executable_ns / candidate_ns, digest=digest)


def measure(root, name, args):
    root.mkdir(parents=True, exist_ok=True)
    model = load_state_machine_from_file(str(FIXTURES / (name + ".fcstm")))
    watch = next(iter(model.output_variables or model.persistent_variables))
    events = tuple(event_paths(model))
    source = dict.fromkeys(model.inputs, 0)
    rows = inputs(model, events)
    with CompiledSimulationFactory(model, cache_dir=root / "cache") as factory:
        build_control(model, root, factory.build_info.library.compiler)
        work = root / "control"
        exe = Path((work / "standalone.txt").read_text("utf-8"))
        reference = c.CDLL((work / "reference.txt").read_text("utf-8")).replay
        reference.argtypes = [c.c_size_t, c.POINTER(c.c_size_t), c.POINTER(Number),
                              c.POINTER(c.c_size_t), c.POINTER(c.c_int32), c.POINTER(Result)]
        configs = [(0, args.steps)] + [(n, length) for n in args.cases for length in args.lengths]
        for cases, length in configs:
            lengths = ([length] * (cases or 1) if length else
                       [(1, 16, 128, 0)[i % 4] for i in range(cases)])
            table = Table(model, rows, events, watch, lengths, not cases)
            data = list(run_pair(table, factory, reference, exe, source, watch, not cases,
                                 args.rounds, args.steps))
            ratios = [item["ratio"] for item in data]
            print("RESULT", name, cases, length, round(statistics.median(ratios), 4),
                  round(statistics.median(item["standalone_ratio"] for item in data), 4), flush=True)
            for item in data:
                yield dict(model=name, cases=cases, length=length, **item)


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

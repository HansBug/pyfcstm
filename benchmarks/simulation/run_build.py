"""Time real model swaps and replay the emitted Linux compile command directly."""

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from time import perf_counter_ns

from pyfcstm.model import load_state_machine_from_text
from pyfcstm.simulate import CompiledSimulationFactory, CompilerSpec, SimulationRuntime
from pyfcstm.simulate.compiled._render import render_model
from pyfcstm.simulate.compiled._toolchain import resolve
from pyfcstm.utils import to_c_public_identifier

from .workloads import COMPILERS, FIXTURES, MODELS


def variant(name, suffix=""):
    """Each timed pair gets a distinct, valid root name, including in the model key."""
    original = (FIXTURES / (name + ".fcstm")).read_text(encoding="utf-8")
    return re.sub(r"\bstate\s+(\w+)(\s*\{)", r"state \1" + suffix + r"\2", original, count=1)


def spec(name, root, side):
    variables = {}
    if name == "zig":
        variables = {"ZIG_GLOBAL_CACHE_DIR": str(root / (side + "-global")),
                     "ZIG_LOCAL_CACHE_DIR": str(root / (side + "-local"))}
    return CompilerSpec(name, env=variables)


def prepare(name, text, root):
    """Time the public path, including both an actual first tick and instance reuse."""
    before = perf_counter_ns()
    model = load_state_machine_from_text(text)
    parsed = perf_counter_ns()
    inputs = dict.fromkeys(model.inputs, 0)
    with CompiledSimulationFactory(model, compiler=spec(name, root, "ninja"), cache_dir=root / "cache") as factory:
        ready = perf_counter_ns()
        with factory.create(history_size=0, input_source=inputs) as runtime:
            created = perf_counter_ns()
            actual = runtime.cycle()
            tick = perf_counter_ns()
            python = SimulationRuntime(model, history_size=0, input_source=inputs)
            if actual != python.cycle() or runtime.vars != python.vars or runtime.configuration != python.configuration:
                raise ValueError("Compiled model did not execute the expected first tick")
        reuse = perf_counter_ns()
        with factory.create(history_size=0, input_source=inputs) as second:
            second.cycle()
            reused = perf_counter_ns()
        info = factory.build_info
        library = info.library
        return dict(cache=info.cache, compiler_id=library.compiler_id, version=library.version,
                    parse_ns=parsed - before, prepare_ns=ready - parsed,
                    render_ns=round(info.render_seconds * 1e9),
                    configure_ns=round(library.configure_seconds * 1e9),
                    build_ns=round(library.build_seconds * 1e9), load_ns=round(info.load_seconds * 1e9),
                    create_ns=created - ready, first_tick_ns=tick - created,
                    total_ns=tick - before, reuse_ns=reused - reuse,
                    sha256=hashlib.sha256(library.path.read_bytes()).hexdigest())


def cold_start(name, folder):
    """Collect cold and disk-hit runs in separate fresh Python processes."""
    values = {}
    for state in ("miss", "disk"):
        start = perf_counter_ns()
        response = subprocess.check_output(
            [sys.executable, "-m", "benchmarks.simulation.run_build", name, str(folder)], text=True)
        elapsed = perf_counter_ns() - start
        row = json.loads(response)
        if row["cache"] != state:
            raise ValueError(f"Expected {state}, saw {row}")
        if state == "disk" and (row["spawned"] or row["build_ns"] or row["configure_ns"]):
            raise ValueError("A validated cache hit launched a subprocess")
        row["process_ns"] = elapsed
        values[state] = row
    if values["disk"]["sha256"] != values["miss"]["sha256"]:
        raise ValueError("Cache returned a different image")
    return values


class Direct:
    """Run the configured rule without Ninja, on identical bytes and the same CPU."""

    def __init__(self, name, root):
        self.name = name
        self.root = root
        self.source = next((root / "cache").glob("*/src"))
        self.build = self.source.parent / "build"
        request = resolve(spec(name, root, "direct"))
        self.env = request.env
        command = subprocess.check_output(
            [str(request.ninja), "-C", str(self.build), "-t", "commands", "model"], text=True)
        args = shlex.split(command)
        if (args[:3] != ["cd", str(self.build), "&&"] or args.count("&&") != 1
                or "-shared" not in args or "-o" not in args):
            raise ValueError(f"Expected a single compile and link invocation, got {command!r}")
        self.args = args[3:]
        self.output = self.build / self.args[self.args.index("-o") + 1]

    def build_one(self, text):
        """Direct measurements exclude rendering, just as the public build timer does."""
        model = load_state_machine_from_text(text)
        render_model(model, self.source)
        before = perf_counter_ns()
        subprocess.run(self.args, env=self.env, cwd=self.build, check=True)
        elapsed = perf_counter_ns() - before
        digest = hashlib.sha256(self.output.read_bytes()).hexdigest()
        self.output.unlink()
        return elapsed, digest

    def executable(self, text):
        """An additional native executable links the bare machine with a first-tick main."""
        model = load_state_machine_from_text(text)
        render_model(model, self.source)
        machine = to_c_public_identifier(model.root_state.name, "Machine")
        source = self.source / "executable.c"
        source.write_text(f"""#include "machine.c"
int main(void) {{
    static {machine} state;
    {machine}Inputs input = {{0}};
    return !{machine}_init(&state) || !{machine}_cycle_with_inputs(&state, NULL, 0, &input);
}}
""", encoding="utf-8")
        exe = self.build / "first"
        args = [arg for arg in self.args if arg not in ("-shared", "-fPIC")]
        args[args.index(str(self.source / "model.c"))] = str(source)
        args[args.index("-o") + 1] = str(exe)
        env = resolve(spec(self.name, self.root, "standalone")).env
        start = perf_counter_ns()
        subprocess.run(args, env=env, cwd=self.build, check=True)
        duration = perf_counter_ns() - start
        subprocess.run([str(exe)], check=True)
        exe.unlink()
        return duration


def measure(root, compiler, rounds, core, models=MODELS):
    """The two equal invocations share no Zig object cache, even on cold start."""
    root.mkdir(parents=True, exist_ok=False)
    startup = cold_start(compiler, root)
    control = Direct(compiler, root)
    text = variant(MODELS[0])
    elapsed, digest = control.build_one(text)
    if digest != startup["miss"]["sha256"]:
        raise ValueError("Cold direct and configured images differ")
    startup["direct_ns"] = elapsed
    startup["executable_ns"] = control.executable(text)
    startup["rule"] = [Path(s).name if os.path.isabs(s) else s for s in control.args]
    (root / "startup.json").write_text(json.dumps(startup, indent=2) + "\n", encoding="utf-8")
    for pair in range(rounds):
        for model in models:
            elapsed = {"A": [], "B": []}
            digests = {"A": [], "B": []}
            phases = []
            for mark in ("ABBA" if pair % 2 == 0 else "BAAB"):
                suffix = f"Iteration{pair}Part{len(elapsed[mark])}"
                text = variant(model, suffix)
                if mark == "A":
                    duration, digest = control.build_one(text)
                else:
                    result = prepare(compiler, text, root)
                    if result["cache"] != "miss" or result["configure_ns"] != 0:
                        raise ValueError(f"Model swap did not reuse the Ninja tree: {result}")
                    phases.append(result)
                    duration, digest = result["build_ns"], result["sha256"]
                elapsed[mark].append(duration)
                digests[mark].append(digest)
            if digests["A"] != digests["B"] or len(set(digests["A"])) != 2:
                raise ValueError(f"Unexpected compiled images for {model}: {digests}")
            executable_ns = control.executable(text)
            fields = ("parse_ns", "render_ns", "prepare_ns", "load_ns", "create_ns",
                      "first_tick_ns", "reuse_ns", "total_ns")
            yield dict(model=model, core=core, kind="build", pair=pair, workload=compiler, ticks=1,
                       committed=1, repeat=1, configured=0, reference_a=elapsed["A"][0],
                       reference_b=elapsed["A"][1], candidate_a=elapsed["B"][0], candidate_b=elapsed["B"][1],
                       reference_digest=".".join(digests["A"]), digest=".".join(digests["B"]),
                       executable_ns=executable_ns, **{k: sum(r[k] for r in phases) // 2 for k in fields})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", choices=COMPILERS)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    children = []

    def audit(event, values):
        if event == "subprocess.Popen":
            children.append(Path(values[0]).name)

    sys.addaudithook(audit)
    row = prepare(args.compiler, variant(MODELS[0]), args.directory)
    print(json.dumps(dict(row, spawned=children)))


if __name__ == "__main__":
    main()

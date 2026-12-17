"""Check a tank's final level and save the first counterexample for replay."""

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from random import Random

from pyfcstm import __version__
from pyfcstm.model import load_state_machine_from_text
from pyfcstm.simulate import CompiledSimulationFactory, SimulationCase, SimulationStep

SOURCE = """
input int fill;
param int capacity = 10;
output int level = 0;
state Tank {
    [*] -> Open;
    state Open {
        during {
            level = level + fill;
            level = (level > capacity) ? capacity : level;
        }
    }
}
"""
ROWS = tuple(SimulationStep({"fill": n}) for n in range(4))


def generate(seed, index):
    """Choose a valid hot start and four nonnegative deliveries."""
    rng = Random(seed + index)
    limit = rng.choice((8, 12, 16))
    start = rng.randrange(limit + 1)
    return SimulationCase(
        [rng.choice(ROWS) for _ in range(4)], initial_state="Tank.Open",
        initial_vars={"level": start}, parameters={"capacity": limit},
    )


def check(case, result, reserve):
    """Return the reason to save this case, or None on success."""
    if result.status != "completed":
        return result.error.kind if result.error else result.status
    if result.committed != len(case.steps):
        return "short_run"
    limit = case.parameters["capacity"]
    total = case.initial_vars["level"] + sum(s.inputs["fill"] for s in case.steps)
    actual = result.last["level"]
    if actual != min(limit, total):
        return "wrong_level"
    if reserve and actual == limit:
        return "no_reserve"
    return None


def scan(task):
    """Keep the factory and each finite packet inside the worker process."""
    start, stop, size, seed, reserve = task
    with CompiledSimulationFactory(load_state_machine_from_text(SOURCE)) as factory:
        for base in range(start, stop, size):
            indices = range(base, min(base + size, stop))
            packet = factory.pack_cases(generate(seed, i) for i in indices)
            batch = factory.run_cases(packet, observe=("level",))
            for offset, result in enumerate(batch):
                case = packet.case(offset)
                reason = check(case, result, reserve)
                if reason:
                    return dict(source=SOURCE, version=__version__, seed=seed,
                                index=base + offset, case=case.to_dict(),
                                reserve=reserve, reason=reason,
                                status=result.status, committed=result.committed)
    return None


def search(args):
    """Use one contiguous range per task and inspect results in input order."""
    n = min(args.workers, args.cases)
    bounds = [args.cases * i // n for i in range(n + 1)]
    tasks = [(a, b, args.batch, args.seed, args.reserve)
             for a, b in zip(bounds, bounds[1:])]
    if n == 1:
        return scan(tasks[0])
    with ProcessPoolExecutor(n, mp_context=get_context("spawn")) as pool:
        return next((item for item in pool.map(scan, tasks) if item), None)


def replay(path):
    """Recompile trusted saved source and check the exact rows without an RNG."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["version"] != __version__:
        raise SystemExit("Install the recorded pyfcstm release first")
    case = SimulationCase.from_dict(data["case"])
    model = load_state_machine_from_text(data["source"])
    with CompiledSimulationFactory(model) as factory:
        result = factory.run_cases(
            [case], observe=("level",), record="steps", transitions=True,
        )[0]
    if (result.status != data["status"] or result.committed != data["committed"]
            or check(case, result, data["reserve"]) != data["reason"]):
        raise SystemExit("The failure changed")
    print("case", data["index"], data["reason"], result.status, result.committed)
    if result.error:
        print(result.error.phase, result.error.step_index, result.error.kind)
    if result.committed:
        print("levels", list(result.columns["level"]))


def main():
    """Report a failed property with exit status 1 and preserve existing files."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=int, default=1000)
    parser.add_argument("--batch", type=int, default=256)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--reserve", action="store_true")
    parser.add_argument("--save", type=Path, default=Path("failure.json"))
    parser.add_argument("--replay", type=Path)
    args = parser.parse_args()
    if args.replay:
        return replay(args.replay)
    if args.seed < 0 or min(args.cases, args.batch, args.workers) < 1:
        parser.error("use a nonnegative seed and positive counts")
    failure = search(args)
    if failure:
        with args.save.open("x", encoding="utf-8") as stream:
            json.dump(failure, stream, indent=2)
        print("saved", args.save, failure["index"], failure["reason"])
        return 1
    print("checked", args.cases, "cases", 4 * args.cases, "ticks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

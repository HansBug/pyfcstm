#!/usr/bin/env python3
"""Check that compiling a BMC query grows linearly with the paths of a wide choice.

A macro step that passes several prioritized choices in a row has one path per
combination of their candidates.  Every candidate after the first carries a
priority mask naming the paths of the candidates ranked above it, and all the
paths that branch off below one candidate share that mask.  Work done on a mask
once per *path* instead of once per *mask* is quadratic in the number of paths,
and it went unnoticed because the result is correct, only slow: a translated
Stateflow model with a few thousand such paths spent minutes building one step
while the solver needed a millisecond.

This tool compiles two model families at two sizes each and compares
deterministic counts, not wall-clock time:

* ``ladder``: a model with regions in which a leaf leaves its composite through
  one of ``n`` exits that each write a code, the composite is left through one of
  ``m`` routes that read the code and write two selectors, and the target goes
  through two nested ladders of ``k`` and ``k2`` guarded initial transitions
  reading the selectors.  Its macro step has ``n * m * k * k2`` paths.
* ``selector``: a model without regions in which an entry event writes a
  selector and ``depth`` nested composites each choose a child with guarded
  initial transitions reading it.

For each family the counts of all Python calls and of z3 C-interface calls made
while compiling are measured under :mod:`cProfile` in a fresh process, and the
growth exponent ``log(calls_large / calls_small) / log(paths_large /
paths_small)`` must stay below a limit that a linear build meets and a quadratic
one does not.  The counts depend on the code and the input only, so the check
gives the same answer on a loaded machine.

It is a maintenance check, not a unit test: it runs no assertion on the result
of a query, and pytest does not collect it.

Usage::

    python tools/check_bmc_choice_scaling.py --check
    python tools/check_bmc_choice_scaling.py --measure ladder 4,4,4,2
"""

import argparse
import cProfile
import json
import math
import os
import pstats
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]

#: Largest growth exponent the check accepts.  A build that does a bounded
#: amount of work per path and per mask measures 0.94 to 1.05 here.  Undoing any
#: one of the places that works per mask instead of per path measures 1.28 to
#: 1.84: walking a mask once per path is quadratic, but part of that work runs
#: inside set and sort built-ins that count as one call each, which keeps the
#: measured exponent well below 2.
EXPONENT_LIMIT = 1.2

#: The two sizes of each family, small first.  Each pair multiplies the number
#: of paths by four or more while keeping the outer choices as they are, so the
#: priority masks of the outer choices grow with the paths below them.  The
#: wider the gap, the larger the share a quadratic term takes at the large size.
PLAN: Dict[str, Tuple[Tuple[int, ...], Tuple[int, ...]]] = {
    "ladder": ((4, 4, 4, 2), (4, 4, 4, 8)),
    "selector": ((4, 2, 3), (4, 2, 5)),
}


def ladder_model(n: int, m: int, k: int, k2: int) -> Tuple[str, str, int]:
    """Return the ``ladder`` model, its query and its number of paths."""
    lines = [
        "input int u;",
        "def int code = 0;",
        "def int sel = 0;",
        "def int sel2 = 0;",
        "output int y = 0;",
        "state Root {",
        "    region R {",
        "        [*] -> P;",
        "        state P {",
        "            state A;",
        "            [*] -> A;",
    ]
    for i in range(1, n + 1):
        lines.append(
            "            A -> [*] : if [u == %d] effect { code = %d; }" % (i, i)
        )
    lines += ["        }", "        state Q {"]
    for j in range(1, k + 1):
        lines.append("            state B%d {" % j)
        for t in range(1, k2 + 1):
            lines.append(
                "                state C%d { enter { y = %d; } }" % (t, j * 10 + t)
            )
        for t in range(1, k2 + 1):
            lines.append(
                "                [*] -> C%d : if [sel2 == %d] effect { sel2 = 0; }"
                % (t, t)
            )
        lines.append("            }")
    for j in range(1, k + 1):
        lines.append(
            "            [*] -> B%d : if [sel == %d] effect { sel = 0; }" % (j, j)
        )
    lines.append("        }")
    for j in range(1, m + 1):
        lines.append(
            "        P -> Q : if [code == %d] effect { sel = %d; sel2 = %d; }"
            % ((j - 1) % n + 1, (j - 1) % k + 1, (j - 1) % k2 + 1)
        )
    lines += ["        Q -> P : if [u == 0];", "    }", "}"]
    query = "assume always: u >= 0 && u <= 20;\ncheck forbid <= 2: y == 999;\n"
    return "\n".join(lines) + "\n", query, n * m * k * k2


def selector_model(entries: int, fanout: int, depth: int) -> Tuple[str, str, int]:
    """Return the ``selector`` model, its query and its number of entry paths."""
    lines = ["def int m = 0;", "state R {", "    state Off;"]

    def composite(name: str, level: int, indent: int) -> None:
        pad = "    " * indent
        if level == depth:
            lines.append("%sstate %s;" % (pad, name))
            return
        lines.append("%sstate %s {" % (pad, name))
        children = ["%s_%d" % (name, i) for i in range(fanout)]
        for child in children:
            composite(child, level + 1, indent + 1)
        for value in range(entries):
            lines.append(
                "%s    [*] -> %s : if [m == %d];"
                % (pad, children[value % fanout], value)
            )
        lines.append("%s}" % pad)

    composite("S", 0, 1)
    lines.append("    [*] -> Off;")
    for value in range(entries):
        lines.append("    Off -> S :: go%d effect { m = %d; }" % (value, value))
    lines += ["    !S -> Off :: stop;", "}"]
    query = 'check reach <= 2: active("R.S");\n'
    return "\n".join(lines) + "\n", query, entries ** (depth + 1)


FAMILIES = {"ladder": ladder_model, "selector": selector_model}


def measure(family: str, params: Sequence[int]) -> Dict[str, int]:
    """Compile one model in this process and return its deterministic call counts.

    A tiny model is compiled first, so one-time imports and caches are not
    counted against the measured one.
    """
    warnings.filterwarnings("ignore")
    from pyfcstm.bmc import compile_bmc_query
    from pyfcstm.model import load_state_machine_from_text

    compile_bmc_query(
        load_state_machine_from_text("state R { region A { [*] -> X; state X; } }"),
        "check reach <= 2: terminated();",
    )
    compile_bmc_query(
        load_state_machine_from_text("state R { [*] -> X; state X; }"),
        "check reach <= 2: terminated();",
    )
    text, query, paths = FAMILIES[family](*params)
    model = load_state_machine_from_text(text)
    profile = cProfile.Profile()
    profile.enable()
    compile_bmc_query(model, query)
    profile.disable()
    py_calls = 0
    z3_calls = 0
    for (filename, _line, _name), row in pstats.Stats(profile).stats.items():
        py_calls += row[1]
        if filename.endswith("z3core.py"):
            z3_calls += row[1]
    return {"paths": paths, "py_calls": py_calls, "z3_calls": z3_calls}


def _measure_in_fresh_process(family: str, params: Sequence[int]) -> Dict[str, int]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        item for item in (str(ROOT), env.get("PYTHONPATH")) if item
    )
    completed = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--measure",
            family,
            ",".join(str(item) for item in params),
        ],
        check=True,
        stdout=subprocess.PIPE,
        env=env,
        universal_newlines=True,
    )
    return json.loads(completed.stdout.strip().splitlines()[-1])


def check() -> int:
    """Measure every family and report its growth exponents; return the exit status."""
    failures: List[str] = []
    for family, (small, large) in PLAN.items():
        low = _measure_in_fresh_process(family, small)
        high = _measure_in_fresh_process(family, large)
        scale = math.log(high["paths"] / low["paths"])
        for metric in ("py_calls", "z3_calls"):
            exponent = math.log(high[metric] / low[metric]) / scale
            verdict = "ok" if exponent <= EXPONENT_LIMIT else "TOO STEEP"
            print(
                "%-8s %-8s paths %5d -> %5d  calls %9d -> %9d  exponent %.2f  %s"
                % (
                    family,
                    metric,
                    low["paths"],
                    high["paths"],
                    low[metric],
                    high[metric],
                    exponent,
                    verdict,
                )
            )
            if exponent > EXPONENT_LIMIT:
                failures.append("%s %s" % (family, metric))
    if failures:
        print(
            "BMC construction grows faster than linearly with the paths of a choice "
            "(limit %.2f): %s" % (EXPONENT_LIMIT, ", ".join(failures))
        )
        return 1
    print("BMC construction grows linearly with the paths of a choice.")
    return 0


def main(argv: Sequence[str] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="measure and compare")
    group.add_argument(
        "--measure",
        nargs=2,
        metavar=("FAMILY", "PARAMS"),
        help="measure one family at comma-separated parameters and print JSON",
    )
    args = parser.parse_args(argv)
    if args.measure:
        family, params = args.measure
        if family not in FAMILIES:
            parser.error(
                "unknown family %r; choose from %s" % (family, sorted(FAMILIES))
            )
        print(json.dumps(measure(family, [int(item) for item in params.split(",")])))
        return 0
    return check()


if __name__ == "__main__":
    sys.exit(main())

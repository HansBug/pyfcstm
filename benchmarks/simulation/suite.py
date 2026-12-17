"""Run the declared workload matrix, keeping measurements outside the source tree."""

import hashlib
import json
import os
import platform
import shutil
import sys
from argparse import Namespace
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path

import pyfcstm
import pyfcstm_native._driver

from . import report, run_batch
from .run import measure
from .workloads import COMPILERS, MODELS, PROFILES


def _pin(core):
    if hasattr(os, "sched_setaffinity"):
        os.sched_setaffinity(0, {core})
        if os.sched_getaffinity(0) != {core}:
            raise ValueError("Failed to pin benchmark worker")


def _worker(profile, output, core):
    _pin(core)
    _, rounds, steps = PROFILES[profile]
    full = profile == "release"
    root = output / f"work-{core}"
    options = Namespace(cases=(256, 4096), lengths=(16, 128), rounds=rounds, steps=steps)
    report.write_csv(output / f"feedback-{core}.csv", (
        record for name in MODELS
        for record in measure(name, root / "feedback" / name, steps, rounds, core, memory=full)
    ))
    report.write_csv(output / f"replay-{core}.csv", (
        record for name in MODELS
        for record in run_batch.measure(root / "replay" / name, name, options, core, full)
    ))
    if full:
        from . import run_build, run_observed
        report.write_csv(output / f"observed-{core}.csv", (
            record for name in MODELS
            for record in run_observed.measure_model(root / "replay" / name, name, rounds, core)
        ))
        report.write_csv(output / f"build-{core}.csv", (
            record for compiler in COMPILERS
            for record in run_build.measure(root / compiler, compiler, rounds, core)
        ))
        for compiler in COMPILERS:
            shutil.copyfile(root / compiler / "startup.json", output / f"startup-{compiler}-{core}.json")


def _stress(output, mode, core):
    from . import run_long

    _pin(core)
    run_long.run(output, mode, full=True)


def run(profile, output, cores):
    count, rounds, steps = PROFILES[profile]
    if profile == "release" and not sys.platform.startswith("linux"):
        raise ValueError("The configured compile-command replay requires the Linux profile")
    if cores is None:
        available = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else [0]
        cores = available[:count]
    if len(cores) != count or len(set(cores)) != count:
        raise ValueError(f"Specify exactly {count} distinct CPUs")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Use a new directory to preserve prior samples")
    output.mkdir(exist_ok=True, parents=True)
    installed = all(Path(sys.prefix).resolve() in Path(module.__file__).resolve().parents
                    for module in (pyfcstm, pyfcstm_native._driver))
    if profile != "smoke" and not installed:
        raise ValueError("Run this profile using the installed wheel, outside the source tree")
    expected = os.environ.get("PYFCSTM_BENCH_COMMIT")
    if profile != "smoke" and expected and expected != pyfcstm.__commit__:
        raise ValueError("Installed pyfcstm commit differs from the benchmark target")
    driver = Path(pyfcstm_native._driver.__file__)
    metadata = dict(profile=profile, cores=cores, rounds=rounds, steps=steps,
                    python=sys.version, system=platform.system(), architecture=platform.machine(),
                    installed=installed, commit=pyfcstm.__commit__, version=pyfcstm.__version__,
                    driver=driver.name, driver_sha256=hashlib.sha256(driver.read_bytes()).hexdigest(),
                    models=MODELS)
    (output / "environment.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    if count == 1:
        _worker(profile, output, cores[0])
    else:
        with ProcessPoolExecutor(max_workers=count, mp_context=get_context("spawn")) as pool:
            jobs = [pool.submit(_worker, profile, output, core) for core in cores]
            for job in jobs:
                job.result()
            windows = pool.submit(_stress, output, "windows", cores[0])
            million = pool.submit(_stress, output, "million", cores[1])
            windows.result()
            million.result()
    report.inspect(output)

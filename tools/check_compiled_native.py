"""Measure branch outcomes of the CPython extension and rendered model adapter."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_SOURCE = _ROOT / "native" / "src" / "pyfcstm_native"
_ASSETS = _ROOT / "pyfcstm" / "simulate" / "compiled" / "assets"
_SUPPORT = _ROOT / "test" / "testings" / "compiled_native"
_REQUIRED = {source.name for source in _SOURCE.glob("*.c")} | {"driver.h", "model.c", "machine.c"}
_WINDOWS = os.name == "nt"


def _tool(name):
    directory = os.environ.get("LLVM_DIR")
    if directory:
        return str(Path(directory) / (name + (".exe" if _WINDOWS else "")))
    binary = shutil.which(name)
    if not binary:
        raise RuntimeError(f"Missing LLVM tool {name}")
    return binary


def _run(command, env):
    subprocess.run(list(map(str, command)), cwd=str(_ROOT), env=env, check=True)


def _compile(work, env):
    output = work / "pyfcstm_native"
    output.mkdir()
    shutil.copyfile(_SOURCE / "__init__.py", output / "__init__.py")
    extension = output / ("_driver" + sysconfig.get_config_var("EXT_SUFFIX"))
    stub = work / ("stub.dll" if _WINDOWS else "stub.so")
    adapter = work / ("adapter.exe" if _WINDOWS else "adapter")
    base = [_tool("clang"), "-std=c11", "-O2", "-DNDEBUG", "-I", _ASSETS]
    # clang.exe adds -defaultlib:libcmt at link time even when its C
    # frontend emits /DEFAULTLIB:msvcrt for -fms-runtime-lib=dll. Mixing
    # both runtimes leaves imports such as __imp_realloc unresolved.
    base += (["-fms-runtime-lib=dll", "-Wl,/nodefaultlib:libcmt", "-Wl,/defaultlib:msvcrt"]
             if _WINDOWS else ["-fPIC"])
    common = base + ["-fprofile-instr-generate", "-fcoverage-mapping", "-fprofile-update=atomic"]
    link = ["-L", str(Path(sys.base_prefix) / "libs"), f"-lpython{sys.version_info[0]}{sys.version_info[1]}"] \
        if _WINDOWS else ["-ldl"]
    _run([*base, "-shared", _SUPPORT / "stub.c", "-o", stub], env)
    _run([*common, "-shared", "-I", sysconfig.get_path("include"), "-include", _SUPPORT / "inject.h",
          *sorted(_SOURCE.glob("*.c")), _SUPPORT / "inject.c", *link, "-o", extension], env)
    _run([*common, "-I", work, _SUPPORT / "adapter.c", "-o", adapter] + ([] if _WINDOWS else ["-lm"]), env)
    return extension, stub, adapter


def _observer_branches(path, branches):
    """Focus on the new observer inside the otherwise unchanged generated engine."""
    lines = path.read_text("utf-8").splitlines()
    start = next(i for i, text in enumerate(lines, 1) if text.startswith("static void ") and
                 "_observe_transition(" in text)
    end = lines.index("}", start) + 1
    return [branch for branch in branches if start <= branch[0] <= end]


def _report(work, binary, profiles):
    """Record source locations so a platform-exclusive branch cannot disappear in a mean."""
    combined = work / (binary.stem + ".profdata")
    _run([_tool("llvm-profdata"), "merge", "-sparse", *profiles, "-o", combined], os.environ)
    command = [_tool("llvm-cov"), "export", str(binary), "-instr-profile=" + str(combined)]
    data = json.loads(subprocess.check_output(command))["data"][0]
    sources = {path.resolve(): path.name for path in [*_SOURCE.glob("*.c"), _SOURCE / "driver.h",
                                                          work / "model.c", work / "machine.c"]}
    outcomes = {}
    summaries = {}
    for unit in data["files"]:
        name = sources.get(Path(unit["filename"]).resolve())
        if name is None:
            continue
        branches = unit["branches"]
        if name == "machine.c":
            branches = _observer_branches(work / name, branches)
            counts = [hits for branch in branches for hits in branch[4:6]]
            summaries[name] = {"branches": dict(count=len(counts), covered=sum(n > 0 for n in counts)),
                               "function": "observe_transition"}
        else:
            summaries[name] = unit["summary"]
        print(name, summaries[name]["branches"])
        # Clang lists an inline header once per translation unit. Use the
        # source coordinate as the identity of each true and false outcome.
        for branch in branches:
            span = ",".join(map(str, branch[:4]))
            for side, hits in zip(("true", "false"), branch[4:6]):
                key = f"{name}:{span}:{side}"
                outcomes[key] = outcomes.get(key, 0) + hits
    return summaries, outcomes


def measure(output):
    """Build the isolated extension and execute the release sources against real models."""
    sys.path.insert(0, str(_ROOT))
    from pyfcstm.model import load_state_machine_from_file
    from pyfcstm.simulate.compiled._render import render_model

    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder).resolve()
        env = dict(os.environ, PYTHONPATH=str(work), PYTHONMALLOC="debug")
        render_model(load_state_machine_from_file(str(_SUPPORT / "adapter.fcstm")), work)
        driver, stub, adapter = _compile(work, env)
        env["LLVM_PROFILE_FILE"] = (work / "adapter.profraw").as_posix()
        _run([adapter], env)
        env["LLVM_PROFILE_FILE"] = (work / "driver-%p-%m.profraw").as_posix()
        _run([sys.executable, "-X", "faulthandler", "-m", "test.testings.compiled_native.exercise", stub], env)
        _run([sys.executable, "-X", "faulthandler", "-m", "pytest", "-q", "--disable-warnings",
              "--run-native-toolchain", "test/simulate/compiled", "--ignore=test/simulate/compiled/test_alignment.py",
              "-n", "3", "--tb=short"], env)
        summaries, outcomes = _report(work, driver, list(work.glob("driver-*.profraw")))
        adapter_summary, adapter_outcomes = _report(work, adapter, [work / "adapter.profraw"])
        summaries.update(adapter_summary)
        outcomes.update(adapter_outcomes)
    data = dict(platform=sys.platform, files=summaries, outcomes=outcomes)
    output.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if _REQUIRED - summaries.keys():
        raise SystemExit(f"Missing native coverage: {sorted(_REQUIRED - summaries.keys())}")


def check(reports, required_platforms=()):
    platforms = {report["platform"] for report in reports}
    if set(required_platforms) - platforms:
        raise ValueError(f"Missing LLVM platform reports: {sorted(set(required_platforms) - platforms)}")
    seen = set()
    hits = set()
    for report in reports:
        files = {key.split(":", 1)[0] for key in report["outcomes"]}
        if _REQUIRED - report["files"].keys() or files != _REQUIRED:
            raise ValueError("Missing driver or adapter coverage")
        for key, count in report["outcomes"].items():
            seen.add(key)
            if count > 0:
                hits.add(key)
    if not seen:
        raise ValueError("Empty coverage")
    missing = seen - hits
    if missing:
        raise ValueError(f"Missing native branch outcomes: {sorted(missing)}")
    print(f"Native source branch outcomes: {len(hits)}/{len(seen)}")


def self_check():
    outcomes = {name + ":1,2,3,4:true": 1 for name in _REQUIRED}
    point = "driver.c:1,2,3,4:false"
    left = dict(platform="linux", files=dict.fromkeys(_REQUIRED), outcomes={**outcomes, point: 0})
    right = dict(left, platform="win32", outcomes={**outcomes, point: 3})
    check([left, right], ["linux", "win32"])
    for reports, needed in (([], []), ([left], []), ([right], ["linux"]),
                            ([dict(right, files={})], []), ([right, dict(left, outcomes={})], [])):
        try:
            check(reports, needed)
        except ValueError:
            # ValueError: an absent platform, file or outcome must fail the gate.
            continue
        raise AssertionError("Accepted an incomplete native report")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--output", type=Path)
    actions.add_argument("--combine", type=Path, nargs="+")
    parser.add_argument("--require", nargs="+")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        self_check()
    if args.output:
        measure(args.output)
    elif args.combine:
        check([json.loads(path.read_text(encoding="utf-8")) for path in args.combine], args.require or ())
    elif not args.check:
        parser.error("Supply --check, --output or --combine")


if __name__ == "__main__":
    main()

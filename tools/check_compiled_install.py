"""Check wheel payloads, offline installation and execution outside a checkout."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import venv
import zipfile
from email.parser import BytesParser
from pathlib import Path
from time import perf_counter
from xml.etree import ElementTree

_SCRIPT = Path(__file__).resolve()
_ROOT = _SCRIPT.parent.parent
_REQUIRED = {
    "pyfcstm/template/c.zip",
    "pyfcstm/template/index.json",
    "pyfcstm/simulate/compiled/assets/model_api.h",
    "pyfcstm/simulate/compiled/assets/model.c.j2",
    "pyfcstm/simulate/compiled/assets/CMakeLists.txt",
    "pyfcstm/simulate/compiled/assets/select.cmake",
    "pyfcstm/simulate/compiled/assets/probe/CMakeLists.txt",
    "pyfcstm/simulate/compiled/assets/probe/probe.c",
}


def _one(paths):
    candidates = list(paths)
    if len(candidates) != 1:
        raise ValueError(f"Expected a single matching distribution, got {candidates}")
    return candidates[0]


def _contents(wheel):
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        metadata = _one(name for name in names if name.endswith(".dist-info/METADATA"))
        return names, BytesParser().parsebytes(archive.read(metadata))


def _pure(wheelhouse):
    main = _one(wheelhouse.glob("pyfcstm-[0-9]*-py3-none-any.whl"))
    names, metadata = _contents(main)
    if _REQUIRED - names:
        raise ValueError(f"Missing runtime assets: {sorted(_REQUIRED - names)}")
    if any(name.endswith((".so", ".pyd", ".dll", ".dylib")) for name in names):
        raise ValueError("A platform-specific library leaked into the base package")
    if not {"native", "compiled"}.issubset(metadata.get_all("Provides-Extra", [])):
        raise ValueError("Missing compiled simulation extras")
    return main, metadata


def _check_wheels(wheelhouse):
    """Check exact version, tags, dependency isolation and import entry points."""
    from packaging.requirements import Requirement
    from packaging.tags import sys_tags
    from packaging.utils import canonicalize_name, parse_wheel_filename

    main, metadata = _pure(wheelhouse)
    version = metadata["Version"]
    dependencies = [Requirement(item) for item in metadata.get_all("Requires-Dist", ())]
    optional = {"pyfcstm-native", "cmake", "ninja", "ziglang"}
    for extra, expected in (("", set()), ("native", optional - {"ziglang"}), ("compiled", optional)):
        effective = {canonicalize_name(item.name): item for item in dependencies if
                     not item.marker or item.marker.evaluate({"extra": extra})}
        if optional.intersection(effective) != expected:
            raise ValueError(f"Unexpected dependencies for {extra or 'base'}: {effective}")
        if extra and str(effective["pyfcstm-native"].specifier) != "==" + version:
            raise ValueError("The native driver must use the exact package version")
    driver = _one(wheelhouse.glob("pyfcstm_native-*.whl"))
    names, driver_meta = _contents(driver)
    name, ver, _, tags = parse_wheel_filename(driver.name)
    if (name != "pyfcstm-native" or canonicalize_name(driver_meta["Name"]) != name
            or str(ver) != version or driver_meta["Version"] != version or not tags.intersection(sys_tags())
            or any(t.abi in ("none", "abi3") for t in tags)):
        raise ValueError(f"Driver ABI or metadata mismatch: {driver.name}, {version}")
    _one(name for name in names if name.startswith("pyfcstm_native/_driver") and name.endswith((".so", ".pyd")))
    print(f"Checked {main.name} and {driver.name}")
    return main, driver


def populate(wheelhouse):
    """Resolve dependencies only when creating the offline wheelhouse."""
    main, driver = _check_wheels(wheelhouse)
    subprocess.run(
        # Some CPython 3.8 ARM hosts have wheels for an earlier compatible
        # lxml release. Do not select a newer sdist requiring XML headers.
        [sys.executable, "-m", "pip", "wheel", "--only-binary=lxml", "--wheel-dir", str(wheelhouse),
         "pip", "pyfcstm[compiled] @ " + main.as_uri(), str(driver)], check=True,
    )
    for path in sorted(wheelhouse.glob("*.whl")):
        with zipfile.ZipFile(path) as archive:
            unpacked = sum(item.file_size for item in archive.infolist())
        print(f"{path.name} compressed={path.stat().st_size} unpacked={unpacked}")


def restore(wheelhouse):
    """Rehydrate only generated template and viewer assets for source-tree tests."""
    main, _ = _pure(wheelhouse)
    with zipfile.ZipFile(main) as archive:
        for name in archive.namelist():
            if name.startswith(("pyfcstm/template/", "pyfcstm/diagram/assets/")) and name.endswith(
                (".zip", ".js", ".css", ".wasm", ".ttf", ".otf", ".json", ".txt")
            ):
                archive.extract(name, str(_ROOT))


def _benchmark(python, root, output):
    """Give the target interpreter only its installed packages and benchmark inputs."""
    import shutil

    for folder in ("benchmarks/simulation", "test/fixtures/simulate_semantics/cases"):
        shutil.copytree(_ROOT / folder, root / folder, ignore=shutil.ignore_patterns("__pycache__"))
    env = dict(os.environ, PYTHONPATH="", PYTHONNOUSERSITE="1")
    subprocess.run([str(python), "-m", "benchmarks.simulation.run", "--profile", "host",
                    "--output", str(output.resolve())], env=env, cwd=str(root), check=True)


def offline(wheelhouse, extra, no_system, benchmark=None):
    """Create a fresh environment and install only this wheelhouse's packages."""
    main, metadata = _pure(wheelhouse)
    version = metadata["Version"]
    if extra != "base":
        _one(wheelhouse.glob(f"pyfcstm_native-{version}-*.whl"))
    label = "pyfcstm" if extra == "base" else f"pyfcstm[{extra}]"
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        env = root / "venv"
        # A copied relocatable interpreter may lose its relative libpython path.
        venv.EnvBuilder(with_pip=True, symlinks=os.name != "nt").create(str(env))
        python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        pip = [str(python), "-I", "-m", "pip", "--isolated", "--disable-pip-version-check"]
        install = pip + ["install", "--no-index", "--no-cache-dir", "--only-binary=:all:",
                         "--find-links", str(wheelhouse)]
        subprocess.run(install + ["--upgrade", "pip"], cwd=str(root), check=True)
        before = perf_counter()
        subprocess.run(install + [label + "==" + version], cwd=str(root), check=True)
        elapsed = perf_counter() - before
        subprocess.run(pip + ["check"], cwd=str(root), check=True)
        cmd = [str(python), "-I", str(_SCRIPT), "--smoke", "--extra", extra]
        if no_system:
            cmd.append("--no-system")
        subprocess.run(cmd, cwd=str(root), check=True)
        if benchmark is not None:
            _benchmark(python, root, benchmark)
        print(f"Verified offline installation of {label} from {main.name} in {elapsed:.3f} s")


def _outside(module):
    path = Path(module.__file__).resolve()
    if (_ROOT / 'pyfcstm') in path.parents or Path(sys.prefix).resolve() not in path.parents:
        raise RuntimeError(f"Expected a wheel installation, imported {path}")
    print(path)


def _exercise(factory):
    with factory.create(input_source={"speed": 7}, history_size=0) as runtime:
        runtime.cycle()
        if runtime.outputs["total"] != 7 or runtime.cycle_count != 1:
            raise RuntimeError("Installed simulation returned incorrect values")
        if runtime.bind_step("total")((2,)) != 9:
            raise RuntimeError("Incorrect feedback value")
        if runtime.run_many([{"speed": -1}], observe=["total"]).last["total"] != 8:
            raise RuntimeError("Replay failed to continue the session")
    batch = factory.run_cases([[{"speed": 2}], [{"speed": 4}]], observe=["total"], record="steps")
    if batch.first_error or [step.last["total"] for step in batch] != [2, 4]:
        raise RuntimeError("Case state leaked or a case did not complete")
    print(factory.build_info)


def smoke(extra="compiled", no_system=False):
    """Run with python -I outside the checkout to avoid source-tree imports."""
    import importlib.util
    import pyfcstm.simulate as sim
    from pyfcstm.model import load_state_machine_from_text

    _outside(sim)
    model = load_state_machine_from_text("""
        input int speed;
        output int total = 0;
        state Meter {
            state Running { during { total = total + speed; } }
            [*] -> Running;
        }
    """)
    python = sim.SimulationRuntime(model, input_source={"speed": 7})
    python.cycle()
    if python.outputs["total"] != 7:
        raise RuntimeError("Base simulation failed")
    with tempfile.TemporaryDirectory() as cache:
        factory = sim.CompiledSimulationFactory(model, cache_dir=cache)
        if extra == "base":
            for name in ("pyfcstm_native", "cmake", "ninja", "ziglang"):
                if importlib.util.find_spec(name):
                    raise RuntimeError(f"Unexpected dependency {name}")
            try:
                factory.prepare()
            except sim.CompiledSimulationBuildError as error:
                # CompiledSimulationBuildError: the optional driver must be absent.
                if error.stage != "load" or "pyfcstm[native]" not in str(error):
                    raise
                print(error)
                return
            raise RuntimeError("Compiled driver is unexpectedly available")
        import pyfcstm_native._driver as driver
        _outside(driver)
        if bool(importlib.util.find_spec("ziglang")) != (extra == "compiled"):
            raise RuntimeError("Incorrect Zig dependency")
        if no_system and extra == "native":
            try:
                factory.prepare()
            except sim.CompiledSimulationBuildError as error:
                # CompiledSimulationBuildError: the slim image deliberately has no C compiler.
                if error.stage != "configure" or "pyfcstm[compiled]" not in str(error):
                    raise
                print("Verified missing compiler diagnostic")
                return
            raise RuntimeError("Unexpected host compiler")
        with factory:
            _exercise(factory)
            built = factory.build_info.library
            if (built.origin == "pip-zig-fallback") != no_system:
                raise RuntimeError(f"Unexpected toolchain selection {built.origin}")
        with sim.CompiledSimulationFactory(model, cache_dir=cache) as second:
            if second.build_info.cache != "disk" or second.build_info.library.build_seconds:
                raise RuntimeError("The installed model was recompiled on a cache hit")
            _exercise(second)
        compiler = "zig" if extra == "compiled" else built.compiler
        with sim.CompiledSimulationFactory(model, compiler=compiler, cache_dir=cache) as explicit:
            _exercise(explicit)
        try:
            sim.CompiledSimulationFactory(model, compiler=Path(cache) / "invalid-cc", cache_dir=cache).prepare()
        except sim.CompiledSimulationBuildError as error:
            # CompiledSimulationBuildError: the explicit compiler path must not fall back.
            if error.stage != "discovery":
                raise
        else:
            raise RuntimeError("An explicit invalid path silently selected a different compiler")
        size = sum(path.stat().st_size for path in Path(cache).rglob("*") if path.is_file())
        print(json.dumps(dict(extra=extra, cache_bytes=size, platform=sys.platform, python=sys.version)))


def check_tests(filename):
    """Reject a missing native marker or an empty semantic fixture run."""
    tests = ElementTree.parse(filename).findall(".//testcase")
    passed = {case.attrib["name"] for case in tests
              if not any(child.tag in ("skipped", "error", "failure") for child in case)}
    for name in ("test_only_committed_transitions_are_visible", "test_interleaved_instances",
                 "test_auto_uses_system_before_packaged_zig", "test_explicit_pip_zig"):
        if name not in passed:
            raise RuntimeError(f"Required native check did not run successfully: {name}")
    if sys.platform.startswith("linux"):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from test.testings.native_semantic_alignment import iter_native_semantic_cases

        required = {f"test_compiled_simulation_alignment[{case.id}]"
                    for case in iter_native_semantic_cases("c")}
        if not required or required - passed:
            raise RuntimeError(f"Missing successful semantic fixtures: {sorted(required - passed)}")
        print(f"Verified {len(required)} compiled fixture results")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choices = parser.add_mutually_exclusive_group(required=True)
    choices.add_argument("--smoke", action="store_true")
    choices.add_argument("--tests", type=Path)
    choices.add_argument("--wheelhouse", type=Path)
    choices.add_argument("--restore", type=Path)
    parser.add_argument("--extra", choices=("base", "native", "compiled"), default="compiled")
    parser.add_argument("--no-system", action="store_true")
    parser.add_argument("--benchmark", type=Path)
    parser.add_argument("--populate", action="store_true")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    if args.smoke:
        smoke(args.extra, args.no_system)
    elif args.tests:
        check_tests(args.tests)
    elif args.restore:
        restore(args.restore)
    elif args.populate:
        populate(args.wheelhouse.resolve())
    elif args.check_only:
        _check_wheels(args.wheelhouse.resolve())
    else:
        offline(args.wheelhouse.resolve(), args.extra, args.no_system, args.benchmark)


if __name__ == "__main__":
    main()

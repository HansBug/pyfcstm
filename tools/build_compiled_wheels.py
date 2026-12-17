"""Build and exercise a driver wheel for each ABI from one staged sdist."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from compiled_wheel_matrix import TARGETS, identifiers, verify

_TOOLS = Path(__file__).resolve().parent
_CHECK = _TOOLS / "check_compiled_install.py"


def _one(paths):
    (path,) = paths
    return path


def _run(*args, **kwargs):
    print("+", *args, flush=True)
    subprocess.run([str(value) for value in args], check=True, **kwargs)


def _venv(interpreter, directory):
    _run(interpreter, "-I", "-m", "venv", directory)
    return directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _environment(job):
    env = dict(os.environ, CIBW_ARCHS=TARGETS[job]["arch"])
    if TARGETS[job]["msvc"]:
        # Git Bash prepends its own link.exe. Put the selected MSVC binaries
        # back first. Old setuptools must not initialize vcvarsall twice.
        compiler = shutil.which("cl.exe")
        if not compiler or not env.get("VSCMD_VER") or not Path(compiler).with_name("link.exe").is_file():
            raise RuntimeError("Activate the MSVC developer environment for " + job)
        tools = Path(compiler).parent
        env.update(PATH=str(tools) + os.pathsep + env["PATH"], DISTUTILS_USE_SDK="1", MSSdk="1")
        print("MSVC linker", shutil.which("link.exe", path=env["PATH"]))
    return env


def check_staged_tests(source):
    """Require the sdist to carry the complete pytest suite for this checkout."""
    def files(root):
        return {path.relative_to(root): path.read_text(encoding="utf-8")
                for path in (root / "test").rglob("*") if path.suffix in (".py", ".fcstm")}

    expected = files(_TOOLS.parent / "native")
    if not expected or files(source) != expected:
        raise ValueError("The staged native sdist does not contain the matching driver tests")


def _wheel_tests(command, cwd, env, records):
    """Stream the logs, retaining only the result of a successful unit suite."""
    with subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, encoding="utf-8", errors="replace") as child:
        for line in child.stdout:
            print(line, end="", flush=True)
            if line.strip().startswith("PYFCSTM_WHEEL_TESTED "):
                records.append(json.loads(line.strip().split(" ", 1)[1]))
        if child.wait():
            raise subprocess.CalledProcessError(child.returncode, command)


def tested_wheels(records):
    """Fail if any interpreter did not run the same nonempty set of tests."""
    counts = {record["passed"] for record in records}
    if len(counts) != 1 or min(counts) <= 0:
        raise ValueError("Missing or inconsistent pytest execution counts")
    return [record["wheel"] for record in records]


def _summarize(job, records):
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as summary:
            print(f"### Native driver tests on {job}\n", file=summary)
            print("| Installed wheel | pytest | Passed | Model build | Unit suite |", file=summary)
            print("| --- | --- | ---: | ---: | ---: |", file=summary)
            for record in records:
                print("| `{wheel}` | {pytest} | {passed} | {compile_seconds:.3f} s | {test_seconds:.3f} s |"
                      .format(**record), file=summary)


def _build(project, output, job, selections):
    """Run cibuildwheel on the staged source and require per-wheel execution."""
    records = []
    env = _environment(job)
    # 2.23 is the last series that includes CPython 3.7 and 3.8. Keep
    # build tools out of the package and the target Python environments.
    for version, older in (("4.4.0", False), ("2.23.4", True)):
        ids = [s for s in selections if s.startswith(("cp37-", "cp38-")) == older]
        if not ids:
            continue
        python = _venv(sys.executable, project.parent / version)
        _run(python, "-I", "-m", "pip", "install", "-q", "cibuildwheel==" + version)
        env["CIBW_BUILD"] = " ".join(ids)
        command = [str(python), "-I", "-m", "cibuildwheel", "--config-file", "cibuildwheel.toml",
                   "--output-dir", str(output), "source"]
        print("+", *command, env["CIBW_BUILD"], flush=True)
        _wheel_tests(command, project, env, records)
    return records


def _host_checks(job, main, output, interpreters, container_wheels, benchmark, project, records):
    """Use the exact repaired wheels for the offline public API and host comparisons."""
    required = set(range(7 if TARGETS[job]["arch"] in ("AMD64", "x86_64") else 8, 15))
    for executable in interpreters:
        minor = int(subprocess.check_output(
            [str(executable), "-I", "-c", "import sys; print(sys.version_info.minor)"], text=True
        ))
        required.remove(minor)
        pattern = f"pyfcstm_native-*-cp3{minor}-*.whl"
        wheel = _one(p for p in output.glob(pattern) if "musllinux" not in p.name)
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            wheelhouse = temp / "wheels"
            wheelhouse.mkdir()
            shutil.copy2(main, wheelhouse)
            shutil.copy2(wheel, wheelhouse)
            python = _venv(executable, temp / "check")
            pip = [python, "-I", "-m", "pip", "--disable-pip-version-check"]
            _run(*pip, "install", "-q", "--upgrade", "pip", "packaging")
            # cibuildwheel 2.x can build arm64 Python 3.8 from an Intel
            # interpreter but may have to leave its test to a native Python.
            if job == "macos-arm64" and minor == 8 and wheel.name not in tested_wheels(records):
                import tomllib

                with (project / "cibuildwheel.toml").open("rb") as stream:
                    requires = tomllib.load(stream)["tool"]["cibuildwheel"]["test-requires"]
                _run(*pip, "install", *requires)
                _run(*pip, "install", "--no-index", wheel)
                _wheel_tests([python, "-I", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short",
                              project / "source" / "test", "--driver-model", project / "model",
                              "--driver-wheel", wheel], temp, os.environ, records)
            command = [python, "-I", _CHECK, "--wheelhouse", wheelhouse]
            _run(*command, "--populate")
            _run(*command, "--extra", "native")
            if minor in (7, 8, 11, 14):
                extra = ["--benchmark", benchmark] if minor == 11 and benchmark else []
                _run(*command, "--extra", "compiled", *extra)
            if minor == 11:
                _run(*command, "--extra", "base")
                if container_wheels:
                    shutil.copytree(wheelhouse, container_wheels)
    if required:
        raise ValueError(f"Missing offline host tests for CPython minor(s) {required}")


def build(args):
    """Give the builder only the driver sdist, generated model and test files."""
    output = args.output.resolve()
    job = args.target
    with tempfile.TemporaryDirectory() as directory:
        project = Path(directory).resolve() / "project"
        project.mkdir()
        with tarfile.open(args.source) as source:
            source.extractall(project, filter="data")
        source_dir = _one(project.iterdir())
        version = (source_dir / "VERSION").read_text(encoding="utf-8").strip()
        if source_dir.name != "pyfcstm_native-" + version:
            raise ValueError("Unexpected native source distribution " + source_dir.name)
        if args.identity and args.identity[1:] != ["v" + version, job]:
            raise ValueError("Staged driver source does not match the release target")
        check_staged_tests(source_dir)
        source_dir.rename(project / "source")
        shutil.copytree(args.model, project / "model")
        shutil.copy2(_TOOLS / "cibuildwheel.toml", project)
        records = _build(project, output, job, identifiers(job, args.host_only))
        if not args.host_only and TARGETS[job]["host"]:
            _host_checks(job, args.pure, output, args.interpreters, args.container_wheels,
                         args.benchmark, project, records)
        tested = tested_wheels(records)
        verify(job, version, output.glob("*.whl"), tested, args.host_only)
        _summarize(job, records)
        if args.test_report:
            args.test_report.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
        print(f"Verified {len(tested)} installed driver wheels for {job}")


def identity(directory, commit, tag, platform_name):
    """Write sidecars consumed by the same gate for release and rehearsal."""
    paths = sorted(directory.glob("pyfcstm_native-*.whl")) + sorted(directory.glob("pyfcstm_native-*.tar.gz"))
    if not paths:
        raise RuntimeError("No native artifacts")
    manifest = []
    for path in paths:
        data = path.read_bytes()
        manifest.append(f"{hashlib.sha256(data).hexdigest()} {len(data)} {path.name}")
    (directory / "artifact-sha256.txt").write_text("\n".join(manifest) + "\n", encoding="utf-8")
    (directory / "build-identity.txt").write_text(
        "schema=pyfcstm-build-identity/v1\nartifact_kind=native-distributions\n"
        f"full_commit={commit}\ndirty=0\ntag={tag}\nplatform={platform_name}\n", encoding="utf-8"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--test-report", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--target", choices=TARGETS)
    parser.add_argument("--host-only", action="store_true", help="Test only the CPython 3.11 host ABI")
    parser.add_argument("--pure", type=Path)
    parser.add_argument("--container-wheels", type=Path)
    parser.add_argument("--benchmark", type=Path)
    parser.add_argument("--python", dest="interpreters", type=Path, nargs="+", default=[])
    parser.add_argument("--identity", nargs=3, metavar=("COMMIT", "TAG", "PLATFORM"))
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    if args.target:
        if not args.source or not args.model or args.host_only and args.identity:
            parser.error("Supply the source and model, and use full builds for release artifacts")
        build(args)
    elif not args.identity or args.identity[-1] != "source":
        parser.error("Specify a build target or collect the driver source identity")
    if args.identity:
        identity(args.output, *args.identity)


if __name__ == "__main__":
    main()

"""Build version-specific CPython wheels from one driver source distribution."""

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_CHECK = Path(__file__).resolve().with_name("check_compiled_install.py")


def _one(paths):
    (path,) = paths
    return path


def _run(*args):
    print("+", *args, flush=True)
    subprocess.run([str(value) for value in args], check=True)


def _wheel(source, interpreter, scratch, output):
    """Build, tag and verify a wheel using its actual target interpreter."""
    runtime = scratch / "build"
    _run(interpreter, "-I", "-m", "venv", runtime)
    python = runtime / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    pip = [python, "-I", "-m", "pip", "--disable-pip-version-check"]
    _run(*pip, "install", "-q", "--upgrade", "pip", "setuptools", "wheel", "packaging")
    _run(*pip, "wheel", "--no-build-isolation", "--no-deps", "--no-cache-dir", "-w", scratch, source)
    wheel = _one(scratch.glob("pyfcstm_native-*.whl"))
    if sys.platform.startswith("linux"):
        _run(sys.executable, "-m", "auditwheel", "repair", "--plat", "manylinux_2_34_" + platform.machine(),
             "--wheel-dir", output, wheel)
    else:
        shutil.copy2(wheel, output)
    return python


def _matrix(source, main, output, interpreters, container_wheels, benchmark):
    """Every produced wheel must execute in a freshly installed environment."""
    created = {}
    for executable in interpreters:
        version = subprocess.check_output(
            [str(executable), "-I", "-c", "import sys; print('%d%d' % sys.version_info[:2])"], text=True
        ).strip()
        if version in created:
            raise ValueError(f"Duplicate CPython target {version}")
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            wheelhouse = temp / "wheels"
            wheelhouse.mkdir()
            python = _wheel(source, executable, temp, wheelhouse)
            wheel = _one(wheelhouse.glob(f"pyfcstm_native-*-cp{version}-*.whl"))
            shutil.copy2(main, wheelhouse)
            command = [python, "-I", _CHECK, "--wheelhouse", wheelhouse]
            _run(*command, "--populate")
            _run(*command, "--extra", "native")
            if version in ("37", "38", "311", "314"):
                extra = ["--benchmark", benchmark] if version == "311" and benchmark else []
                _run(*command, "--extra", "compiled", *extra)
            if version == "311":
                _run(*command, "--extra", "base")
                if container_wheels:
                    shutil.copytree(wheelhouse, container_wheels)
            shutil.copy2(wheel, output)
            created[version] = wheel.name
    print(f"Verified {len(created)} native distributions", created)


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
    parser.add_argument("--pure", type=Path)
    parser.add_argument("--container-wheels", type=Path)
    parser.add_argument("--benchmark", type=Path)
    parser.add_argument("--python", dest="interpreters", type=Path, nargs="+")
    parser.add_argument("--identity", nargs=3, metavar=("COMMIT", "TAG", "PLATFORM"))
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    if args.interpreters:
        if sys.platform == "darwin":
            # A universal interpreter can build both architectures. Produce a
            # single architecture matching the host used for the install test.
            os.environ["ARCHFLAGS"] = "-arch " + platform.machine()
            os.environ["_PYTHON_HOST_PLATFORM"] = "macosx-11.0-" + platform.machine()
            os.environ["MACOSX_DEPLOYMENT_TARGET"] = "11.0"
        _matrix(args.source.resolve(), args.pure.resolve(), args.output.resolve(),
                args.interpreters, args.container_wheels, args.benchmark)
    if args.identity:
        identity(args.output, *args.identity)
    if not args.interpreters and not args.identity:
        parser.error("Specify --python to build wheels or --identity to collect artifacts")


if __name__ == "__main__":
    main()

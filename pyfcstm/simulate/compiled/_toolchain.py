"""Run a private CMake project with the caller's host toolchain."""

import importlib.util
import os
import shlex
import shutil
import struct
import subprocess
import sys
import sysconfig
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryFile
from time import perf_counter
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

from ._render import ASSETS
from .errors import CompiledSimulationBuildError


def _arguments(items) -> Tuple[str, ...]:
    if isinstance(items, (str, bytes)):
        raise TypeError("Pass a sequence of separate arguments, not one command line")
    result = tuple(os.fspath(item) for item in items)
    if any(not token or any(ch in token for ch in ";\0\n\r") for token in result):
        raise ValueError("Use a compiler wrapper for empty arguments, semicolons or newlines")
    return result


@dataclass(frozen=True, init=False)
class CompilerSpec:
    """Configure CMake without changing the parent environment.

    Automatic mode lets CMake select and probe a host compiler, then
    considers the installed ``ziglang`` driver. An explicit compiler or
    toolchain failure is reported to the caller. Use only trusted tools
    and configuration files.

    :param compiler: ``"auto"``, ``"system"``, ``"zig"``, an executable
        name or path, or a sequence beginning with the driver followed
        by its fixed arguments. Use a wrapper for arguments with spaces.
    :type compiler: str or os.PathLike or list or tuple
    :param toolchain_file: CMake toolchain file for automatic mode.
    :type toolchain_file: str or os.PathLike, optional
    :param launcher: Command prefix for compilation, such as ``("ccache",)``.
    :type launcher: sequence of str
    :param compile_options: Additional compiler arguments, one per entry.
    :type compile_options: sequence of str
    :param link_options: Additional linker arguments, one per entry.
    :type link_options: sequence of str
    :param env: Child environment overrides. ``None`` removes a variable.
    :type env: mapping, optional
    :raises ValueError: Conflicting configuration or invalid arguments.

    Select an executable without changing the calling process::

        >>> from pyfcstm.simulate import CompilerSpec
        >>> options = CompilerSpec("clang", env={"CC": None})
        >>> options.compiler
        'clang'
    """

    compiler: object
    toolchain_file: Optional[Path]
    launcher: Tuple[str, ...]
    compile_options: Tuple[str, ...]
    link_options: Tuple[str, ...]
    env: Mapping[str, Optional[str]] = field(repr=False)

    def __init__(self, compiler="auto", *, toolchain_file=None, launcher=(),
                 compile_options=(), link_options=(), env=None):
        if isinstance(compiler, (tuple, list)):
            compiler = _arguments(compiler)
            if not compiler or any(ch.isspace() for arg in compiler[1:] for ch in arg):
                raise ValueError("Supply a compiler and put fixed arguments with spaces in a wrapper")
        if toolchain_file is not None:
            if compiler != "auto":
                raise ValueError("Supply a compiler or a toolchain_file, not both")
            toolchain_file = Path(toolchain_file).absolute()
        environment = dict(env or {})
        for key, value in environment.items():
            if not key or "=" in key or "\0" in key or (value is not None and "\0" in value):
                raise ValueError(f"Invalid environment variable {key!r}")
        object.__setattr__(self, "compiler", compiler)
        object.__setattr__(self, "toolchain_file", toolchain_file)
        object.__setattr__(self, "launcher", _arguments(launcher))
        object.__setattr__(self, "compile_options", _arguments(compile_options))
        object.__setattr__(self, "link_options", _arguments(link_options))
        object.__setattr__(self, "env", MappingProxyType(environment))


@dataclass(frozen=True)
class BuildRequest:
    """Paths and arguments resolved before changing working directory."""

    cmake: Path
    ninja: Path
    zig: Optional[Path]
    args: Tuple[str, ...]
    env: Mapping[str, str] = field(repr=False)


@dataclass(frozen=True)
class BuiltLibrary:
    """Library path and the toolchain that produced it."""

    path: Path
    origin: str
    compiler: Path
    compiler_args: str
    compiler_id: str
    version: str
    target: str
    configure_seconds: float
    build_seconds: float


def _driver(command, env):
    name = os.fspath(command)
    if not isinstance(command, os.PathLike) and not os.path.dirname(name):
        name = shutil.which(name, path=env.get("PATH", os.defpath))
    if not name or not Path(name).is_file() or not os.access(name, os.X_OK):
        raise CompiledSimulationBuildError("discovery", f"Cannot execute {command!r}", command)
    # argv[0] affects driver behavior. Preserve the final symlink.
    return Path(name).absolute().as_posix()


def resolve(spec) -> BuildRequest:
    """Resolve explicit requests. System-vs-Zig selection belongs to CMake."""
    if not isinstance(spec, CompilerSpec):
        spec = CompilerSpec(spec)
    env = os.environ.copy()
    for name, value in spec.env.items():
        if value is None:
            env.pop(name, None)
        else:
            env[name] = value
    toolchain = spec.toolchain_file or env.get("CMAKE_TOOLCHAIN_FILE")
    compiler = spec.compiler
    args = [
        "-DFC_PYTHON:FILEPATH=" + Path(sys.executable).as_posix(),
        "-DFC_POINTER_SIZE=" + str(struct.calcsize("P")),
        "-DFC_HOST=" + sysconfig.get_platform(),
    ]
    if toolchain:
        if compiler not in ("auto", "system") or env.get("CC"):
            raise ValueError("Conflicting compiler, CC and CMAKE_TOOLCHAIN_FILE settings")
        path = Path(toolchain).absolute().as_posix()
        args.append("-DCMAKE_TOOLCHAIN_FILE:FILEPATH=" + _arguments([path])[0])
    if compiler in ("auto", "system", "zig"):
        args.append("-DFC_MODE=" + compiler)
    else:
        command = compiler if isinstance(compiler, tuple) else (compiler,)
        driver = _driver(command[0], env)
        tokens = _arguments([driver, *command[1:]])
        args.append("-DCMAKE_C_COMPILER:STRING=" + ";".join(tokens))
        args.append("-DCMAKE_PROGRAM_PATH:PATH=" + Path(driver).parent.as_posix())
    if compiler not in ("auto", "system"):
        env.pop("CC", None)
    for key, tokens in (
        ("CMAKE_C_COMPILER_LAUNCHER", spec.launcher),
        ("FC_COMPILE_OPTIONS", spec.compile_options),
        ("FC_LINK_OPTIONS", spec.link_options),
    ):
        if tokens:
            # CMake de-duplicates target options before it expands SHELL:
            # groups. Keep the caller's complete argument list as one group,
            # including repeated switches with distinct operands.
            value = ";".join(tokens) if key == "CMAKE_C_COMPILER_LAUNCHER" else (
                "SHELL:" + " ".join(shlex.quote(token) for token in tokens)
            )
            args.append("-D" + key + ":STRING=" + value)
    try:
        import cmake
        import ninja
    except ImportError as error:
        # ImportError: optional build tools are absent from this interpreter.
        raise CompiledSimulationBuildError(
            "discovery", "Install pyfcstm[native] for CMake and Ninja", compiler
        ) from error
    suffix = ".exe" if os.name == "nt" else ""
    package = importlib.util.find_spec("ziglang")
    zig = None
    if package and package.origin:
        zig = Path(package.origin).with_name("zig" + suffix)
        args.append("-DFC_ZIG:FILEPATH=" + zig.as_posix())
    return BuildRequest(Path(cmake.CMAKE_BIN_DIR) / ("cmake" + suffix),
                        Path(ninja.BIN_DIR) / ("ninja" + suffix), zig, tuple(args), env)


def _wait(tool, pool, timeout):
    # On Windows a gate keeps the first child from spawning a compiler before
    # it is part of the job. POSIX process groups exist from the initial exec.
    if os.name == "nt":
        from ..._selfcheck._win32 import attach_process

        with tool.process.stdin as gate:
            tool.job = attach_process(tool.process)
            gate.write(b"1")
    # Popen.wait(timeout=...) polls with a backoff of up to 50 ms on POSIX.
    # Keep the caller interruptible without adding that delay to short builds.
    return pool.submit(tool.process.wait).result(timeout=timeout)


def _execute(stage, command, request, compiler, *, timeout=300):
    """Bound compiler diagnostics and terminate the entire build on interruption."""
    from ..._selfcheck._win32 import JobAssignmentError
    from ..._selfcheck.process import _worker_tree

    argv = [str(arg) for arg in command]
    posix = os.name != "nt"
    if not posix:
        try:
            os.stat(argv[0])
        except OSError as error:
            # OSError: the tool vanished before the Windows launch gate could run it.
            raise CompiledSimulationBuildError(stage, str(error), compiler) from error
        argv = [sys.executable, "-I", "-S", "-c",
                "import sys,subprocess\n"
                "if sys.stdin.buffer.read(1) == b'1': sys.exit(subprocess.call(sys.argv[1:]))",
                *argv]
    with TemporaryFile() as log, ThreadPoolExecutor(max_workers=1) as pool:
        options = dict(env=request.env, stdout=log, stderr=subprocess.STDOUT,
                       start_new_session=posix, stdin=subprocess.DEVNULL if posix else subprocess.PIPE)
        with _worker_tree(argv, options, posix, 0.3) as (tree, spawn_error):
            if spawn_error is not None:
                raise CompiledSimulationBuildError(stage, str(spawn_error), compiler) from spawn_error
            try:
                status = _wait(tree, pool, timeout)
            except FutureTimeout as error:
                # FutureTimeout: the configure or compile process exceeded its deadline.
                raise CompiledSimulationBuildError(stage, f"timed out after {timeout}s", compiler) from error
            except (JobAssignmentError, OSError) as error:
                # JobAssignmentError: Windows refused containment. OSError: pipe or wait failed.
                raise CompiledSimulationBuildError(stage, str(error), compiler) from error
        if status:
            log.seek(max(0, log.seek(0, os.SEEK_END) - 8192))
            raise CompiledSimulationBuildError(stage, log.read().decode("utf-8", "replace"), compiler)


def build_model(sources: Path, spec, build_dir: Path) -> BuiltLibrary:
    """Configure a new private project or build another model in a prepared tree."""
    request = spec if isinstance(spec, BuildRequest) else resolve(spec)
    configured = 0.0
    if not (build_dir / "build.ninja").is_file():
        before = perf_counter()
        query = build_dir / ".cmake" / "api" / "v1" / "query"
        query.mkdir(parents=True, exist_ok=True)
        (query / "cmakeFiles-v1").touch()
        (query / "toolchains-v1").touch()
        _execute("configure", [
            request.cmake, "-S", ASSETS, "-B", build_dir, "-G", "Ninja",
            "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_MAKE_PROGRAM:FILEPATH=" + request.ninja.as_posix(),
            "-DFC_SOURCE:PATH=" + sources.absolute().as_posix(), *request.args,
        ], request, spec if not isinstance(spec, BuildRequest) else "CMake")
        configured = perf_counter() - before
    identity = (build_dir / "identity.txt").read_text(encoding="utf-8").splitlines()
    origin, compiler, args, kind, version, target = identity
    start = perf_counter()
    _execute("build", [request.ninja, "-C", build_dir, "model"], request, compiler)
    finished = perf_counter()
    path = Path((build_dir / "model-path.txt").read_text(encoding="utf-8"))
    return BuiltLibrary(path, origin, Path(compiler), args, kind, version, target,
                        configured, finished - start)

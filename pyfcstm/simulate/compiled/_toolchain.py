"""Run a private CMake project with the caller's host toolchain."""

import importlib.util
import os
import shutil
import struct
import subprocess
import sys
import sysconfig
from dataclasses import dataclass
from pathlib import Path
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

    :param compiler: "auto", "system", "zig", an executable name, a path,
        or a sequence beginning with a driver and its required arguments.
    :param toolchain_file: Optional CMake toolchain file for automatic mode.
    :param launcher: Command prefix for compilation, for example ("ccache",).
    :param compile_options: Additional C compiler arguments.
    :param link_options: Additional linker arguments.
    :param env: Child environment overrides. None removes a variable.
    """

    compiler: object
    toolchain_file: Optional[Path]
    launcher: Tuple[str, ...]
    compile_options: Tuple[str, ...]
    link_options: Tuple[str, ...]
    env: Mapping[str, Optional[str]]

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
    env: Mapping[str, str]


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
            args.append("-D" + key + ":STRING=" + ";".join(tokens))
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


def _execute(stage, command, request, compiler):
    try:
        result = subprocess.run([str(arg) for arg in command], env=request.env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as error:
        # OSError: the operating system could not start CMake or Ninja.
        raise CompiledSimulationBuildError(stage, str(error), compiler) from error
    if result.returncode:
        raise CompiledSimulationBuildError(
            stage, result.stdout[-8192:].decode("utf-8", "replace"), compiler
        )


def build_model(sources: Path, spec, build_dir: Path) -> BuiltLibrary:
    """Configure a new private project or build another model in a prepared tree."""
    request = spec if isinstance(spec, BuildRequest) else resolve(spec)
    before = perf_counter()
    if not (build_dir / "build.ninja").is_file():
        _execute("configure", [
            request.cmake, "-S", ASSETS, "-B", build_dir, "-G", "Ninja",
            "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_MAKE_PROGRAM:FILEPATH=" + request.ninja.as_posix(),
            "-DFC_SOURCE:PATH=" + sources.absolute().as_posix(), *request.args,
        ], request, spec if not isinstance(spec, BuildRequest) else "CMake")
    identity = (build_dir / "identity.txt").read_text(encoding="utf-8").splitlines()
    origin, compiler, args, kind, version, target = identity
    start = perf_counter()
    _execute("build", [request.ninja, "-C", build_dir, "model"], request, compiler)
    finished = perf_counter()
    path = Path((build_dir / "model-path.txt").read_text(encoding="utf-8"))
    return BuiltLibrary(path, origin, Path(compiler), args, kind, version, target,
                        start - before, finished - start)

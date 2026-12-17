"""Compiler options and model build records shared with the lazy preparation path."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Mapping, Optional, Tuple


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


_Names = Tuple[str, ...]


@dataclass(frozen=True)
class _ModelLayout:
    """Keep the exact column and event order used when generating a library."""

    variable_names: _Names
    variable_types: _Names
    parameter_names: _Names
    parameter_types: _Names
    input_names: _Names
    input_types: _Names
    output_names: _Names
    events: _Names
    digest: str
    key: str

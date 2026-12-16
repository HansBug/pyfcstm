"""Run the same CMake project with explicit and discovered host compilers."""

import ctypes
import os
import shutil
import subprocess
import sys

import pytest

from pyfcstm.simulate.compiled._render import render_model
from pyfcstm.simulate.compiled._toolchain import CompilerSpec, build_model
from pyfcstm.simulate.compiled.errors import CompiledSimulationBuildError

pytestmark = [pytest.mark.unittest, pytest.mark.native_toolchain]


@pytest.fixture
def sources(controller, tmp_path):
    directory = tmp_path / "模型 source"
    render_model(controller, directory)
    return directory


def test_explicit_invalid_compiler_never_falls_back(sources, tmp_path):
    for index, requested in enumerate((
        tmp_path / "missing", "pyfcstm-no-such-compiler", sys.executable,
        CompilerSpec(env={"CC": "pyfcstm-no-such-compiler"}),
    )):
        with pytest.raises(CompiledSimulationBuildError) as failure:
            build_model(sources, requested, tmp_path / str(index))
        assert failure.value.stage in {"discovery", "configure"}
        assert len(failure.value.log) <= 8192


def test_auto_uses_system_before_packaged_zig(sources, tmp_path):
    spec = CompilerSpec(env={"CC": None, "CMAKE_TOOLCHAIN_FILE": None})
    built = build_model(sources, spec, tmp_path / "build")
    assert built.origin == "system-auto"
    assert built.compiler.is_file()
    assert built.compiler_id and built.version and built.target
    assert ctypes.CDLL(str(built.path)).pyfcstm_model_api
    assert built.configure_seconds > 0 and built.build_seconds > 0


@pytest.mark.skipif(os.name == "nt", reason="the test creates a POSIX compiler symlink")
def test_custom_compiler_in_unicode_path(sources, tmp_path):
    directory = tmp_path / "工具 chain"
    directory.mkdir()
    compiler = directory / "my cc"
    # Apple's /usr/bin/cc dispatches by argv[0]. Its alias would ask
    # xcode-select for a tool literally named "my cc".
    target = (subprocess.check_output(["xcrun", "--find", "clang"], text=True).strip()
              if sys.platform == "darwin" else shutil.which("cc"))
    compiler.symlink_to(target)
    spec = CompilerSpec(compiler, compile_options=("-DHELLO=1",),
                        link_options=("-lm",), env={"CC": "broken-cc"})
    built = build_model(sources, spec, tmp_path / "private build")
    assert built.compiler == compiler and built.origin == "explicit"
    assert built.path.is_file()
    ninja = (tmp_path / "private build" / "build.ninja").read_text("utf-8")
    assert "-DHELLO=1" in ninja and "-lm" in ninja


def test_toolchain_and_launcher(sources, tmp_path):
    toolchain = tmp_path / "target setup.cmake"
    toolchain.write_text('set(CMAKE_C_FLAGS_INIT "-DHOST_PROBED")\n', encoding="utf-8")
    logfile = tmp_path / "launcher.log"
    launcher = tmp_path / "launcher.py"
    launcher.write_text(
        "import os, subprocess, sys\n"
        "from pathlib import Path\n"
        "Path(os.environ['PYFCSTM_LOG_TEST']).write_text('ran')\n"
        "raise SystemExit(subprocess.call(sys.argv[1:]))\n", encoding="utf-8")
    spec = CompilerSpec(toolchain_file=toolchain, launcher=(sys.executable, launcher),
                        env={"CC": None, "PYFCSTM_LOG_TEST": str(logfile)})
    built = build_model(sources, spec, tmp_path / "build")
    assert built.origin == "explicit" and built.path.exists()
    assert logfile.read_text() == "ran"
    assert "PYFCSTM_LOG_TEST" not in os.environ


def test_failure_building_model_does_not_change_compiler(sources, tmp_path):
    (sources / "model.c").write_text("#error BROKEN_MODEL\n", encoding="utf-8")
    with pytest.raises(CompiledSimulationBuildError) as failure:
        build_model(sources, "system", tmp_path / "build")
    assert failure.value.stage == "build"
    assert "BROKEN_MODEL" in failure.value.log


def test_explicit_pip_zig(sources, tmp_path):
    built = build_model(sources, "zig", tmp_path / "build")
    assert built.origin == "explicit-zig" and built.compiler_id == "Zig"
    assert ctypes.CDLL(str(built.path)).pyfcstm_model_api


@pytest.mark.skipif(sys.platform != "linux", reason="requires a Linux host without SDK lookup")
def test_auto_without_host_compilers_prefers_installed_zig(sources, tmp_path):
    # Break the default PATH candidate and the alternate clang candidate.
    for name in ("cc", "gcc", "clang"):
        (tmp_path / name).symlink_to("/bin/false")
    spec = CompilerSpec(env={"PATH": str(tmp_path), "CC": None, "CMAKE_TOOLCHAIN_FILE": None})
    built = build_model(sources, spec, tmp_path / "build")
    assert built.origin == "pip-zig-fallback"
    assert ctypes.CDLL(str(built.path)).pyfcstm_model_api


@pytest.mark.parametrize("options", [
    {"compiler": ()}, {"compiler": ("cc", "bad arg")},
    {"compiler": "cc", "toolchain_file": "tools"},
    {"compiler": "gcc", "env": {"CMAKE_TOOLCHAIN_FILE": "conflict"}},
    {"compile_options": "-O0"}, {"link_options": ("a;b",)},
    {"launcher": ("",)}, {"env": {"A=B": "hi"}},
])
def test_unrepresentable_configuration_is_rejected(options, tmp_path):
    with pytest.raises((ValueError, TypeError)):
        build_model(tmp_path, CompilerSpec(**options), tmp_path / "build")


def test_driver_with_required_argument_and_incremental_rebuild(sources, tmp_path):
    from pyfcstm.simulate.compiled._toolchain import resolve

    command = (resolve("zig").zig, "cc")
    build = tmp_path / "tree"
    request = resolve(command)
    first = build_model(sources, request, build)
    assert first.origin == "explicit" and first.compiler_args == "cc"
    assert first.path.is_file()
    first.path.unlink()
    second = build_model(sources, request, build)
    assert second.path == first.path and second.path.is_file()


def test_missing_optional_tooling(monkeypatch, tmp_path):
    from pyfcstm.simulate.compiled._toolchain import resolve

    monkeypatch.setitem(sys.modules, "ziglang", None)
    assert resolve("auto").zig is None
    with pytest.raises(CompiledSimulationBuildError, match="ziglang"):
        build_model(tmp_path, "zig", tmp_path / "build")
    monkeypatch.setitem(sys.modules, "cmake", None)
    with pytest.raises(CompiledSimulationBuildError, match="CMake and Ninja"):
        resolve("auto")


def test_tool_disappears_between_discovery_and_configure(tmp_path):
    from dataclasses import replace

    from pyfcstm.simulate.compiled._toolchain import resolve

    request = replace(resolve("auto"), cmake=tmp_path / "removed")
    with pytest.raises(CompiledSimulationBuildError) as failure:
        build_model(tmp_path, request, tmp_path / "build")
    assert failure.value.stage == "configure"
    assert isinstance(failure.value.__cause__, OSError)


@pytest.mark.skipif(os.name == "nt", reason="GCC/Clang forced includes")
def test_repeated_option_groups_preserve_arguments_and_order(sources, tmp_path):
    first = tmp_path / "first header.h"
    second = tmp_path / "second header.h"
    first.write_text("#define FIRST_HEADER 1\n", encoding="utf-8")
    second.write_text("#ifndef FIRST_HEADER\n#error wrong order\n#endif\n#define SECOND_HEADER 1\n", encoding="utf-8")
    with (sources / "model.c").open("a", encoding="utf-8") as out:
        out.write("\n#ifndef SECOND_HEADER\n#error second header missing\n#endif\n")
    spec = CompilerSpec("cc", compile_options=("-include", first, "-include", second))
    assert build_model(sources, spec, tmp_path / "tree").path.is_file()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="GNU-compatible linker switches")
def test_repeated_linker_switch_preserves_both_operands(sources, tmp_path):
    spec = CompilerSpec("cc", link_options=("-Xlinker", "--as-needed", "-Xlinker", "--no-as-needed"))
    assert build_model(sources, spec, tmp_path / "tree").path.is_file()


def test_compiler_without_cmake_abi_metadata_checks_pointer_size(sources, tmp_path):
    from dataclasses import replace
    from pyfcstm.simulate.compiled._toolchain import resolve

    # Some toolchain files skip CMake's built-in ABI check. A probe with
    # no size information also occurs on an otherwise functional MSVC host.
    toolchain = tmp_path / "preconfigured.cmake"
    toolchain.write_text("set(CMAKE_C_COMPILER_FORCED TRUE)\n", encoding="utf-8")
    request = resolve(CompilerSpec(toolchain_file=toolchain, env={"CC": None}))
    assert build_model(sources, request, tmp_path / "matching").path.is_file()
    wrong = replace(request, args=request.args + ("-DFC_POINTER_SIZE=1",))
    with pytest.raises(CompiledSimulationBuildError, match="pointer sizes"):
        build_model(sources, wrong, tmp_path / "wrong")

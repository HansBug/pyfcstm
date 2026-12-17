"""Cross-process model reuse, invalidation and collision resistance."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from pyfcstm.model import load_state_machine_from_text
from pyfcstm.simulate import CompiledSimulationBuildError, CompiledSimulationFactory, CompilerSpec


pytestmark = [pytest.mark.unittest, pytest.mark.native_toolchain]

TEXT = """
    param int gain = 2;
    input int x;
    output int y = 0;
    state Root {
        [*] -> Run;
        state Run { during { y = x * gain; } }
    }
"""


@pytest.fixture
def model():
    return load_state_machine_from_text(TEXT)


def _use(cache, text=TEXT):
    run = subprocess.run(
        [sys.executable, "-c", """
import json, sys
from pyfcstm.model import load_state_machine_from_text
from pyfcstm.simulate import CompiledSimulationFactory
model = load_state_machine_from_text(sys.argv[2])
with CompiledSimulationFactory(model, cache_dir=sys.argv[1]) as factory:
    info = factory.build_info
    with factory.create(input_source={"x": 4}) as rt:
        rt.cycle()
        print(json.dumps([info.cache, str(info.library.path), info.library.build_seconds, rt.vars["y"]]))
""", str(cache), text],
        check=True, text=True, stdout=subprocess.PIPE,
    )
    return json.loads(run.stdout)


def test_one_build_for_concurrent_processes(tmp_path):
    with ThreadPoolExecutor(max_workers=8) as pool:
        reports = list(pool.map(_use, [tmp_path] * 8))
    assert sum(item[0] == "miss" for item in reports) == 1
    assert sum(item[0] == "disk" for item in reports) == 7
    assert len({item[1] for item in reports}) == 1
    assert sum(item[2] > 0 for item in reports) == 1
    assert all(item[3] == 8 for item in reports)


def test_hits_do_not_invoke_tools(model, tmp_path, monkeypatch):
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as first:
        built = first.build_info.library
        assert first.build_info.cache == "miss"

        def no_process(*args, **kwargs):
            pytest.fail("A validated cache hit must not launch CMake, Ninja or any compiler")

        monkeypatch.setattr(subprocess, "Popen", no_process)
        with CompiledSimulationFactory(load_state_machine_from_text(TEXT), cache_dir=tmp_path) as second:
            assert second.build_info.cache == "memory"
            assert second.build_info.library.path == built.path
            with second.create(parameters={"gain": 3}, input_source={"x": 5}) as runtime:
                runtime.cycle()
                assert runtime.vars["y"] == 15
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as third:
        assert third.build_info.cache == "disk"
        assert third.build_info.library.build_seconds == 0
        assert third.build_info.library.configure_seconds == 0


def test_cmake_resolves_an_alias_of_the_bundled_selector(model, tmp_path, monkeypatch):
    """A Windows venv can see an 8.3 name where CMake reports the full path."""
    from pyfcstm.simulate.compiled import _cache, _render, _toolchain

    # Use equivalent spellings accepted everywhere, even on filesystems
    # with short names disabled. CMake normalizes the parent component.
    alias = _render.ASSETS / ".." / _render.ASSETS.name
    for module in (_cache, _render, _toolchain):
        monkeypatch.setattr(module, "ASSETS", alias)
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as first:
        original = first.build_info.library.path
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as second:
        assert second.build_info.cache == "disk"
        assert second.build_info.library.path == original
        assert second.build_info.library.configure_seconds == 0
        assert second.build_info.library.build_seconds == 0


@pytest.fixture
def short_directory():
    """Keep CMake's persistent workspace below the Windows tool path limit."""
    with tempfile.TemporaryDirectory() as folder:
        yield Path(folder)


def test_same_name_different_region_order(load_case, short_directory):
    original = load_case("region_controller_interlock_prototype_trace")
    swapped = load_case("region_controller_interlock_swapped_order_stops_one_cycle_later")
    with CompiledSimulationFactory(original, cache_dir=short_directory) as first:
        with CompiledSimulationFactory(swapped, cache_dir=short_directory) as second:
            assert second.build_info.cache == "miss"
            assert second.build_info.library.configure_seconds == 0
            assert second.build_info.library.path != first.build_info.library.path
            assert second.pack_steps([]).model_key != first.pack_steps([]).model_key
        with CompiledSimulationFactory(original, cache_dir=short_directory) as third:
            assert third.build_info.library.path == first.build_info.library.path


def test_changed_toolchain_dependency(model, tmp_path):
    toolchain = tmp_path / "target.cmake"
    dependency = tmp_path / "options.cmake"
    toolchain.write_text('include("${CMAKE_CURRENT_LIST_DIR}/options.cmake")\n', encoding="utf-8")
    spec = CompilerSpec(toolchain_file=toolchain, env={"CC": None})
    dependency.write_text('set(CMAKE_C_FLAGS_INIT "-DVALUE=1")\n', encoding="utf-8")
    with CompiledSimulationFactory(model, compiler=spec, cache_dir=tmp_path) as first:
        path = first.build_info.library.path
    with CompiledSimulationFactory(model, compiler=spec, cache_dir=tmp_path) as same:
        assert same.build_info.library.path == path
    dependency.write_text('set(CMAKE_C_FLAGS_INIT "-DVALUE=2")\n', encoding="utf-8")
    with CompiledSimulationFactory(model, compiler=spec, cache_dir=tmp_path) as second:
        assert second.build_info.library.path != path
        assert second.build_info.library.configure_seconds > 0


def test_compiler_flags_and_env_have_distinct_keys(model, tmp_path):
    paths = []
    for spec in (CompilerSpec(), CompilerSpec(compile_options=("-DMEASURE=1",)),
                 CompilerSpec(env={"FC_SAMPLE_TOKEN": "private-value"})):
        with CompiledSimulationFactory(model, compiler=spec, cache_dir=tmp_path) as factory:
            paths.append(factory.build_info.library.path)
            assert "private-value" not in repr(spec)
    assert len(set(paths)) == 3
    for manifest in tmp_path.rglob("*.json"):
        assert b"private-value" not in manifest.read_bytes()


def test_corrupt_entry_while_old_instance_lives(model, tmp_path):
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as original:
        before = original.build_info.library.path
        with original.create(history_size=0, input_source={"x": 1}) as rt:
            step = rt.bind_step("y")
            assert step((1,)) == 2
            invalid = tmp_path / "truncated"
            invalid.write_bytes(b"not a library")
            if os.name == "nt":
                with pytest.raises(PermissionError):
                    os.replace(str(invalid), str(before))
                (before.parent / "index.json").write_bytes(b"truncated")
            else:
                os.replace(str(invalid), str(before))
            with CompiledSimulationFactory(model, cache_dir=tmp_path) as rebuilt:
                assert rebuilt.build_info.cache == "miss"
                assert rebuilt.build_info.library.path != before
                assert step((2,)) == 4
                with CompiledSimulationFactory(model, cache_dir=tmp_path) as again:
                    assert again.build_info.library.path == rebuilt.build_info.library.path
    assert _use(tmp_path)[0] == "disk"


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable permissions")
def test_changed_custom_driver_is_reconfigured(model, tmp_path):
    compiler = tmp_path / "my-cc"
    spec = CompilerSpec(compiler)
    images = []
    for i in range(2):
        compiler.write_text('#!/bin/sh\nexec "{}" -DBUILD={} "$@"\n'.format(shutil.which("cc"), i),
                            encoding="utf-8")
        compiler.chmod(0o700)
        with CompiledSimulationFactory(model, compiler=spec, cache_dir=tmp_path) as factory:
            images.append(factory.build_info.library.path)
            assert factory.build_info.library.configure_seconds > 0
    assert images[0] != images[1]


@pytest.mark.skipif(os.name == "nt", reason="POSIX cache owner and mode checks")
def test_shared_cache_is_rejected(model, tmp_path):
    cache = tmp_path / "shared"
    cache.mkdir()
    cache.chmod(0o777)
    with pytest.raises(CompiledSimulationBuildError, match="private"):
        CompiledSimulationFactory(model, cache_dir=cache).prepare()
    cache.chmod(0o700)
    link = tmp_path / "redirect"
    link.symlink_to(cache, target_is_directory=True)
    with pytest.raises(CompiledSimulationBuildError, match="private"):
        CompiledSimulationFactory(model, cache_dir=link).prepare()


def test_unusable_cache_has_a_named_stage(model, tmp_path):
    destination = tmp_path / "file"
    destination.touch()
    with pytest.raises(CompiledSimulationBuildError) as error:
        CompiledSimulationFactory(model, cache_dir=destination).prepare()
    assert error.value.stage == "cache"
    assert isinstance(error.value.__cause__, OSError)


def test_corrupt_index_cannot_select_another_path(model, tmp_path):
    from pyfcstm.simulate.compiled import _cache
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        index = factory.build_info.library.path.parent / "index.json"
        original = _cache._read(index)
        _cache._publish(index, dict(original, file="../../../unrelated.so"))
        with CompiledSimulationFactory(model, cache_dir=tmp_path) as repaired:
            assert repaired.build_info.cache == "miss"
            assert repaired.build_info.library.path.parent == index.parent
        index.write_text('{"data": {}, "sha256": "mismatch"}', encoding="utf-8")
        assert _cache._read(index) == {}


def test_missing_declared_dependency_is_not_a_hit(model, tmp_path):
    toolchain = tmp_path / "toolchain.cmake"
    toolchain.write_text('set(CMAKE_C_FLAGS_INIT "-DORIGINAL")\n', encoding="utf-8")
    compiler = CompilerSpec(toolchain_file=toolchain, env={"CC": None})
    with CompiledSimulationFactory(model, compiler=compiler, cache_dir=tmp_path):
        toolchain.unlink()
        with pytest.raises(CompiledSimulationBuildError) as failure:
            CompiledSimulationFactory(model, compiler=compiler, cache_dir=tmp_path).prepare()
        assert failure.value.stage == "configure"


def test_opaque_toolchain_inputs_are_not_reused(model, tmp_path):
    # A custom file with the bundled selector's name is still opaque.
    toolchain = tmp_path / "select.cmake"
    toolchain.write_text('file(READ "${CMAKE_CURRENT_LIST_FILE}" local_self)\n', encoding="utf-8")
    spec = CompilerSpec(toolchain_file=toolchain, env={"CC": None})
    with CompiledSimulationFactory(model, compiler=spec, cache_dir=tmp_path) as first:
        with CompiledSimulationFactory(model, compiler=spec, cache_dir=tmp_path) as second:
            assert second.build_info.library.path != first.build_info.library.path
            assert second.build_info.library.configure_seconds > 0


@pytest.mark.skipif(os.name == "nt", reason="uses a POSIX compiler launcher")
def test_launcher_script_and_sdk_are_tracked(model, tmp_path):
    launcher = tmp_path / "trace_launcher.py"
    launcher.write_text("import subprocess,sys\nsys.exit(subprocess.call(sys.argv[1:]))\n", encoding="utf-8")
    compiler = CompilerSpec((shutil.which("cc"),), launcher=(sys.executable, launcher),
                            env={"WindowsSdkDir": str(tmp_path / "sdk")})
    with CompiledSimulationFactory(model, compiler=compiler, cache_dir=tmp_path) as first:
        with CompiledSimulationFactory(model, compiler=compiler, cache_dir=tmp_path) as original:
            assert original.build_info.cache == "memory"
        launcher.write_text(launcher.read_text(encoding="utf-8") + "# changed\n", encoding="utf-8")
        with CompiledSimulationFactory(model, compiler=compiler, cache_dir=tmp_path) as changed:
            assert changed.build_info.library.path != first.build_info.library.path


@pytest.mark.skipif(os.name == "nt", reason="Windows locks the image for the lifetime of the handle")
def test_replacement_during_load_is_not_published(model, tmp_path, monkeypatch):
    from pyfcstm.simulate.compiled import factory as module

    opened = module._load

    def replace_image(driver, built, layout):
        library = opened(driver, built, layout)
        built.path.write_bytes(b"changed")
        return library
    monkeypatch.setattr(module, "_load", replace_image)
    with pytest.raises(CompiledSimulationBuildError, match="changed while loading"):
        CompiledSimulationFactory(model, cache_dir=tmp_path).prepare()
    assert not list(tmp_path.rglob("index.json"))


def test_preparation_without_driver_does_not_start_compilation(model, tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "pyfcstm_native", None)

    def unexpected(*args, **kwargs):
        pytest.fail("Missing driver must be diagnosed before probing the compiler")

    monkeypatch.setattr(subprocess, "Popen", unexpected)
    with pytest.raises(CompiledSimulationBuildError, match="pyfcstm.*native"):
        CompiledSimulationFactory(model, cache_dir=tmp_path).prepare()
    assert list(tmp_path.iterdir()) == []


def test_interrupted_publication_preserves_previous_entry(model, tmp_path, monkeypatch):
    from pyfcstm.simulate.compiled import _cache

    with CompiledSimulationFactory(model, cache_dir=tmp_path) as factory:
        index = factory.build_info.library.path.parent / "index.json"
        before = index.read_bytes()

    def interrupt(*args):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt)
        with pytest.raises(KeyboardInterrupt):
            _cache._publish(index, {"partial": True})
    assert index.read_bytes() == before
    assert not list(tmp_path.rglob("*.part"))
    with CompiledSimulationFactory(model, cache_dir=tmp_path) as fresh:
        assert fresh.build_info.cache == "disk"


def test_delayed_retirement_is_logged(tmp_path, monkeypatch, caplog):
    from pathlib import Path
    from pyfcstm.simulate.compiled import _cache

    old = tmp_path / ("f" * 32 + ".dll")
    old.touch()
    current = tmp_path / ("e" * 32 + ".dll")
    current.touch()
    unlink = Path.unlink

    def locked(path, *args, **kwargs):
        if path == old:
            raise PermissionError("mapped image")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", locked)
        with caplog.at_level("DEBUG", logger=_cache.__name__):
            _cache._retire(tmp_path, current)
        assert old.name in caplog.text
    _cache._retire(tmp_path, current)
    assert current.exists() and not old.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows DLL loader path limit")
@pytest.mark.parametrize("compiler", ["system", "cl.exe"])
def test_load_and_reopen_cached_library_beyond_win32_path_limit(tmp_path, model, compiler):
    # CMake and cl.exe create long paths during their ABI checks. The
    # published image itself also crosses MAX_PATH.
    folder = tmp_path / ("workspace " + "x" * max(1, 175 - len(str(tmp_path))))
    for expected in ("miss", "disk"):
        with CompiledSimulationFactory(model, compiler=compiler, cache_dir=folder) as factory:
            info = factory.build_info
            assert len(str(info.library.path)) > 260
            assert folder in info.library.path.parents
            assert info.cache == expected
            assert info.library.origin == ("system-only" if compiler == "system" else "explicit")
            with factory.create(input_source={"x": 3}) as rt:
                rt.cycle()
                assert rt.outputs["y"] == 6


def test_short_build_workspace_keeps_only_the_published_cache(model, tmp_path, short_directory, monkeypatch):
    from pyfcstm.simulate.compiled import _cache

    # Exercise the Windows workspace strategy on every host, with a real
    # compiler. A failed publication must clean both temporary directories.
    cache, temp = tmp_path / "private", short_directory / "scratch"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setattr(_cache, "_needs_short_workspace", lambda folder: True)
    real_build = _cache.build_model

    def checked_build(sources, request, build_dir):
        assert temp in sources.parents and temp in build_dir.parents
        return real_build(sources, request, build_dir)

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(_cache, "build_model", checked_build)
    with monkeypatch.context() as patch:
        patch.setattr(_cache, "_load_checked", interrupt)
        with pytest.raises(KeyboardInterrupt):
            CompiledSimulationFactory(model, cache_dir=cache).prepare()
    assert not list(temp.iterdir())
    assert not list(cache.rglob("index.json"))
    with CompiledSimulationFactory(model, cache_dir=cache) as factory:
        assert factory.build_info.cache == "miss"
        path = factory.build_info.library.path
        assert cache in path.parents
    assert not list(temp.iterdir())
    assert not list(cache.rglob("build.ninja"))
    with CompiledSimulationFactory(model, cache_dir=cache) as reopened:
        assert reopened.build_info.cache == "disk"
        assert reopened.build_info.library.path == path
        assert reopened.build_info.library.configure_seconds == reopened.build_info.library.build_seconds == 0
    assert not list(temp.iterdir())


@pytest.mark.parametrize("prefix", ["toolchains", "cmakeFiles"])
def test_corrupt_cmake_reply_reconfigures_before_changing_model(prefix, model, short_directory):
    with CompiledSimulationFactory(model, cache_dir=short_directory):
        pass
    reply, = short_directory.rglob(prefix + "-v1-*.json")
    reply.write_text("{", encoding="utf-8")
    other = load_state_machine_from_text(TEXT.replace("x * gain", "x + gain"))
    with CompiledSimulationFactory(other, cache_dir=short_directory) as factory:
        assert factory.build_info.library.configure_seconds > 0
        with factory.create(input_source={"x": 7}) as rt:
            rt.cycle()
            assert rt.outputs["y"] == 9


def test_toolchain_launcher_changes_invalidate_the_loaded_model(model, short_directory):
    launcher = short_directory / "custom launcher.py"
    launcher.write_text("import subprocess, sys\nsys.exit(subprocess.call(sys.argv[1:]))\n", encoding="utf-8")
    toolchain = short_directory / "host.cmake"
    toolchain.write_text(
        f'set(CMAKE_C_COMPILER_LAUNCHER "{Path(sys.executable).as_posix()};{launcher.as_posix()}")\n',
        encoding="utf-8",
    )
    compiler = CompilerSpec(toolchain_file=toolchain, env={"CC": None})
    with CompiledSimulationFactory(model, compiler=compiler, cache_dir=short_directory) as first:
        with first.create(input_source={"x": 5}) as running:
            with CompiledSimulationFactory(model, compiler=compiler, cache_dir=short_directory) as same:
                assert same.build_info.cache == "memory"
            launcher.write_text("raise SystemExit(73)\n", encoding="utf-8")
            with pytest.raises(CompiledSimulationBuildError):
                CompiledSimulationFactory(model, compiler=compiler, cache_dir=short_directory).prepare()
            running.cycle()
            assert running.outputs["y"] == 10


@pytest.mark.skipif(os.name == "nt", reason="GCC/Clang forced includes")
def test_nested_forced_include_change_is_not_a_cache_hit(model, tmp_path):
    top, config = tmp_path / "prelude.h", tmp_path / "config.h"
    top.write_text('#include "config.h"\n', encoding="utf-8")
    config.write_text("#define ENABLE_MEASUREMENT 1\n", encoding="utf-8")
    spec = CompilerSpec("cc", compile_options=("-include", top))
    with CompiledSimulationFactory(model, compiler=spec, cache_dir=tmp_path):
        config.write_text("#error CHANGED_CONFIGURATION\n", encoding="utf-8")
        with pytest.raises(CompiledSimulationBuildError, match="CHANGED_CONFIGURATION"):
            CompiledSimulationFactory(model, compiler=spec, cache_dir=tmp_path).prepare()

"""Exercise the storage and source-export options through complete public renders."""

import os
import runpy
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from pyfcstm.dsl import parse_with_grammar_entry
from pyfcstm.model import parse_dsl_node_to_state_machine
from pyfcstm.render import StateMachineCodeRenderer
from pyfcstm.template import extract_template
from test.testings.template_options import configured_template

_NATIVE = ("c", "c_poll", "cpp", "cpp_poll")
_COUNTER = """
    def int ticks = 0;
    state Counter {
        [*] -> Running;
        state Running { during { ticks = ticks + 1; } }
    }
"""
_LOOP = """
    state Counter {
        event Start;
        [*] -> Idle;
        state Idle;
        pseudo state Again;
        Idle -> Again : /Start;
        Again -> Again;
    }
"""


def _render(directory, target, source, **options):
    model = parse_dsl_node_to_state_machine(
        parse_with_grammar_entry(source, "state_machine_dsl")
    )
    template = configured_template(target, directory / "template", **options)
    output = directory / "machine"
    StateMachineCodeRenderer(str(template)).render(model, str(output))
    return output, str(model.to_ast_node())


@pytest.mark.unittest
@pytest.mark.parametrize("target", ("python",) + _NATIVE)
def test_builtin_configuration_defaults(tmp_path, target):
    template = Path(extract_template(target, str(tmp_path)))
    config = yaml.safe_load((template / "config.yaml").read_text(encoding="utf-8"))
    assert config["globals"]["embed_dsl_source"] is True
    if target != "python":
        assert config["globals"]["compact_storage"] is False


@pytest.mark.unittest
def test_python_source_export_and_repeat_render(tmp_path):
    for embed in (True, False):
        first, source = _render(
            tmp_path / str(embed), "python", _COUNTER, embed_dsl_source=embed
        )
        namespace = runpy.run_path(str(first / "machine.py"))
        machine = namespace["CounterMachine"]()
        assert machine.DSL_SOURCE == (source if embed else "")
        machine.cycle()
        previous = machine.vars
        machine.cycle()
        assert dict(previous) == {"ticks": 1}
        assert dict(machine.vars) == {"ticks": 2}
    again, _ = _render(tmp_path / "again", "python", _COUNTER)
    assert (again / "machine.py").read_bytes() == (
        tmp_path / "True" / "machine" / "machine.py"
    ).read_bytes()


@pytest.fixture
def compiler():
    cmake = shutil.which("cmake")
    if not cmake:
        pytest.skip("CMake is required to build a standalone generated consumer")
    return cmake


_PROBES = (
    "PYFCSTM_OBSERVE_TRANSITION",
    "COUNTER_MACHINE_ARENA_CAPACITY=4",
    "COUNTER_MACHINE_TRAIL_CAPACITY=5",
)


def _configure(compiler, directory, consumer, definitions=()):
    """Build the generated translation unit and consumer with identical flags."""
    (directory / "consumer.c").write_text(consumer, encoding="utf-8")
    project = """cmake_minimum_required(VERSION 3.5)
project(consumer C)
set(CMAKE_C_STANDARD 99)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_C_EXTENSIONS OFF)
if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang" AND NOT MSVC)
    add_compile_options(-Wall -Wextra -Werror -pedantic-errors)
endif()
add_executable(consumer consumer.c machine.c)
set_target_properties(consumer PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}"
                                        RUNTIME_OUTPUT_DIRECTORY_RELEASE "${CMAKE_BINARY_DIR}")
if(NOT MSVC)
    target_link_libraries(consumer PRIVATE m)
endif()
"""
    project += "target_compile_definitions(consumer PRIVATE PYFCSTM_GENERATED_NO_HEAP %s)\n" % " ".join(definitions)
    for i, macro in enumerate(_PROBES):
        project += "add_library(header%d OBJECT EXCLUDE_FROM_ALL consumer.c)\n" % i
        project += "target_compile_definitions(header%d PRIVATE %s)\n" % (i, macro)
    (directory / "CMakeLists.txt").write_text(project, encoding="utf-8")
    build = directory / "build"
    build.mkdir()
    generator = ["-G", "MinGW Makefiles"] if os.name == "nt" else []
    subprocess.run([compiler] + generator + [str(directory)], cwd=str(build), check=True)
    subprocess.run([compiler, "--build", ".", "--config", "Release", "--target", "consumer"], cwd=str(build), check=True)
    return build / ("consumer.exe" if os.name == "nt" else "consumer")


def _probe(compiler, directory, poll, cycle=True):
    step = "CounterMachine_cycle(&m)" if poll else "CounterMachine_cycle(&m, NULL, 0u)"
    check = (
        "if (!%s || CounterMachine_vars(&m)->ticks != 1) return 2;" % step
        if cycle
        else ""
    )
    program = (
        r"""
#include "machine.h"
#include <stdio.h>
int main(void) {
    CounterMachine m;
    if (!CounterMachine_init(&m)) return 1;
    %s
    printf("%%lu\n", (unsigned long)sizeof(m));
    fputs(CounterMachine_dsl_source(), stdout);
    return 0;
}
"""
        % check
    )
    binary = _configure(compiler, directory, program)
    text = subprocess.check_output([str(binary)], cwd=str(directory), text=True)
    size, source = text.split("\n", 1)
    return int(size), source


def _check_header(compiler, directory, macro, allowed):
    result = subprocess.run(
        [compiler, "--build", ".", "--config", "Release", "--target", "header%d" % _PROBES.index(macro)],
        cwd=str(directory / "build"),
        capture_output=True,
        text=True,
    )
    if allowed:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0
        assert "ordinary" in result.stderr + result.stdout


@pytest.mark.unittest
@pytest.mark.parametrize("target", _NATIVE)
def test_storage_and_text_are_independent(tmp_path, compiler, target):
    sizes = {}
    for compact in (False, True):
        for embed in (False, True):
            output, source = _render(
                tmp_path / str(compact) / str(embed),
                target,
                _COUNTER,
                compact_storage=compact,
                embed_dsl_source=embed,
            )
            size, exported = _probe(compiler, output, target.endswith("poll"))
            assert exported == (source if embed else "")
            assert sizes.setdefault(compact, size) == size
            if compact:
                for name in ("README.md", "README_zh.md"):
                    assert "compact_storage" in (output / name).read_text(
                        encoding="utf-8"
                    )
            for macro in _PROBES:
                _check_header(compiler, output, macro, allowed=not compact)
    assert sizes[True] < sizes[False]


@pytest.mark.unittest
@pytest.mark.parametrize("target", _NATIVE)
def test_cyclic_search_keeps_observable_storage(tmp_path, compiler, target):
    sizes = []
    for compact in (False, True):
        output, source = _render(
            tmp_path / str(compact), target, _LOOP, compact_storage=compact
        )
        size, exported = _probe(compiler, output, target.endswith("poll"), cycle=False)
        assert exported == source
        _check_header(compiler, output, "PYFCSTM_OBSERVE_TRANSITION", allowed=True)
        sizes.append(size)
    assert sizes[0] == sizes[1]


@pytest.mark.unittest
@pytest.mark.parametrize("target", ("python",) + _NATIVE)
def test_source_export_rejects_quoted_boolean(tmp_path, target):
    with pytest.raises(TypeError, match="embed_dsl_source"):
        _render(tmp_path, target, _COUNTER, embed_dsl_source="true")


@pytest.mark.unittest
@pytest.mark.parametrize("target", _NATIVE)
def test_storage_rejects_quoted_boolean(tmp_path, target):
    with pytest.raises(TypeError, match="compact_storage"):
        _render(tmp_path, target, _COUNTER, compact_storage="false")

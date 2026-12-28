"""Select public generation options in a private copy of a packaged template."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from pyfcstm.model import load_state_machine_from_text
from pyfcstm.render import StateMachineCodeRenderer
from pyfcstm.template import extract_template


def duplicate_macro_define_names(header):
    """Count adjacent platform alternatives as one definition, including API exports."""
    seen = set()
    duplicates = []
    # Match only a direct chain of definitions of the *same* name. A third
    # definition outside the conditional still conflicts with that name.
    definitions = re.compile(
        r"^#define[ \t]+(\w+)\b[^\n]*"
        r"(?:\n#(?:elif [^\n]+|else)\n#define[ \t]+\1\b[^\n]*)*",
        re.M,
    )
    for name in definitions.findall(header):
        if name in seen and name not in duplicates:
            duplicates.append(name)
        seen.add(name)
    return duplicates


def configured_template(name, destination, **options):
    """Preserve every built-in setting except the explicitly requested globals."""
    template = extract_template(name, str(destination))
    if options:
        config = Path(template) / "config.yaml"
        settings = yaml.safe_load(config.read_text(encoding="utf-8"))
        for key, value in options.items():
            assert type(settings["globals"][key]) is bool, (name, key)
            settings["globals"][key] = value
        config.write_text(
            yaml.safe_dump(settings, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    return template


def render_machine(directory, target, source, **options):
    """Render all files once in a fresh directory using the public API."""
    model = load_state_machine_from_text(source)
    template = configured_template(target, directory / "template", **options)
    output = directory / "machine"
    StateMachineCodeRenderer(str(template)).render(model, str(output))
    return output, str(model.to_ast_node())


def cmake_executable():
    cmake = shutil.which("cmake")
    if not cmake:
        if os.environ.get("PYFCSTM_RUN_NATIVE_TOOLCHAIN", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }:
            pytest.fail("explicit native template suites require cmake")
        pytest.skip("CMake is required to build a standalone generated consumer")
    return cmake


def build_consumer(directory, consumer, definitions=(), header_probes=()):
    """Build the generated translation unit and consumer with identical flags."""
    cmake = cmake_executable()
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
if(NOT WIN32)
    target_link_libraries(consumer PRIVATE m)
endif()
"""
    project += (
        "target_compile_definitions(consumer PRIVATE PYFCSTM_GENERATED_NO_HEAP %s)\n"
        % " ".join(definitions)
    )
    for i, macro in enumerate(header_probes):
        project += "add_library(header%d OBJECT EXCLUDE_FROM_ALL consumer.c)\n" % i
        project += "target_compile_definitions(header%d PRIVATE %s)\n" % (i, macro)
    (directory / "CMakeLists.txt").write_text(project, encoding="utf-8")
    build = directory / "build"
    build.mkdir()
    generator = ["-G", "MinGW Makefiles"] if os.name == "nt" else []
    subprocess.run([cmake] + generator + [str(directory)], cwd=str(build), check=True)
    subprocess.run(
        [cmake, "--build", ".", "--config", "Release", "--target", "consumer"],
        cwd=str(build),
        check=True,
    )
    return build / ("consumer.exe" if os.name == "nt" else "consumer")


def check_header(directory, index, allowed):
    """Build an isolated consumer with one of the requested macro definitions."""
    result = subprocess.run(
        [
            cmake_executable(),
            "--build",
            ".",
            "--config",
            "Release",
            "--target",
            "header%d" % index,
        ],
        cwd=str(directory / "build"),
        capture_output=True,
        text=True,
    )
    if allowed:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0
        assert "ordinary" in result.stderr + result.stdout

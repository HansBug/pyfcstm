"""Exercise the storage and source-export options through complete public renders."""

import runpy
import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml
from hbutils.testing import simulate_entry
from jinja2 import TemplateRuntimeError

from pyfcstm.entry.dispatch import pyfcstmcli
from pyfcstm.model import load_state_machine_from_text
from pyfcstm.render import StateMachineCodeRenderer
from pyfcstm.template import extract_template
from test.testings.template_options import (
    build_consumer,
    check_header,
    configured_template,
    render_machine,
)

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


@pytest.mark.unittest
@pytest.mark.parametrize("target", ("python",) + _NATIVE)
def test_builtin_configuration_defaults(tmp_path, target):
    template = Path(extract_template(target, str(tmp_path)))
    config = yaml.safe_load((template / "config.yaml").read_text(encoding="utf-8"))
    assert config["globals"]["embed_dsl_source"] is True
    if target != "python":
        assert config["globals"]["compact_storage"] is False


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "python"])
@pytest.mark.parametrize("current_copy", ["checkout", "archive"])
def test_legacy_project_loads_matching_components(tmp_path, monkeypatch, target, current_copy):
    """Either a branch switch or a mounted directory can leave one old copy."""
    sources = tmp_path / "templates"
    current = Path(extract_template(target, str(sources)))
    (sources / "pyfcstm-links.json").write_text("{}", encoding="utf-8")
    package = tmp_path / "pyfcstm" / "template"
    package.mkdir(parents=True)
    if current_copy == "checkout":
        with ZipFile(str(package / (target + ".zip")), "w") as archive:
            archive.writestr(target + "/config.yaml", "{}")
    else:
        shutil.make_archive(str(package / target), "zip", str(sources), target)
        (current / "components").rename(tmp_path / "unmounted")
    monkeypatch.setattr("pyfcstm.template.__file__", str(package / "__init__.py"))

    project = tmp_path / "external"
    project.mkdir()
    if target == "c":
        helper = "pyfcstm.render.emit.native.NativePlan"
        entry = """{% set p = plan(model, false, false, true, machine_class_name(model),
                      machine_macro_name(model), render_c_reset_vars_body) %}
{{ p.engine }}"""
        expected = "run_cycle"
    else:
        helper = "pyfcstm.render.emit.python_plan.ModulePlan"
        entry = "{{ plan(model, true).writeback([]) }}"
        expected = "_execute_operation_block"
    config = yaml.safe_load((current / "config.yaml").read_text(encoding="utf-8"))
    config["globals"]["plan"] = {"type": "import", "from": helper}
    (project / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    (project / "snippet.j2").write_text(entry, encoding="utf-8")
    output = tmp_path / "out"
    StateMachineCodeRenderer(str(project)).render(load_state_machine_from_text(_COUNTER), str(output))
    assert expected in (output / "snippet").read_text(encoding="utf-8")


@pytest.mark.unittest
def test_python_source_export_and_repeat_render(tmp_path):
    for embed in (True, False):
        first, source = render_machine(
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
    again, _ = render_machine(tmp_path / "again", "python", _COUNTER)
    assert (again / "machine.py").read_bytes() == (
        tmp_path / "True" / "machine" / "machine.py"
    ).read_bytes()


_HEADER_PROBES = (
    "PYFCSTM_OBSERVE_TRANSITION",
    "COUNTER_MACHINE_ARENA_CAPACITY=4",
    "COUNTER_MACHINE_TRAIL_CAPACITY=5",
)


def _probe(directory, poll, cycle=True):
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
    binary = build_consumer(directory, program, header_probes=_HEADER_PROBES)
    text = subprocess.check_output([str(binary)], cwd=str(directory), text=True)
    size, source = text.split("\n", 1)
    return int(size), source


@pytest.mark.unittest
@pytest.mark.parametrize("target", _NATIVE)
def test_storage_and_text_are_independent(tmp_path, target):
    sizes = {}
    for compact in (False, True):
        for embed in (False, True):
            output, source = render_machine(
                tmp_path / str(compact) / str(embed),
                target,
                _COUNTER,
                compact_storage=compact,
                embed_dsl_source=embed,
            )
            size, exported = _probe(output, target.endswith("poll"))
            assert exported == (source if embed else "")
            assert sizes.setdefault(compact, size) == size
            if compact:
                for name in ("README.md", "README_zh.md"):
                    assert "compact_storage" in (output / name).read_text(
                        encoding="utf-8"
                    )
            for index, _ in enumerate(_HEADER_PROBES):
                check_header(output, index, allowed=not compact)
    assert sizes[True] < sizes[False]


@pytest.mark.unittest
@pytest.mark.parametrize("target", _NATIVE)
def test_cyclic_search_keeps_observable_storage(tmp_path, target):
    sizes = []
    for compact in (False, True):
        output, source = render_machine(
            tmp_path / str(compact), target, _LOOP, compact_storage=compact
        )
        size, exported = _probe(output, target.endswith("poll"), cycle=False)
        assert exported == source
        check_header(output, 0, allowed=True)
        sizes.append(size)
    assert sizes[0] == sizes[1]


@pytest.mark.unittest
@pytest.mark.parametrize("target", ("python",) + _NATIVE)
def test_source_export_rejects_quoted_boolean(tmp_path, target):
    with pytest.raises(TemplateRuntimeError, match="embed_dsl_source"):
        render_machine(tmp_path, target, _COUNTER, embed_dsl_source="true")


@pytest.mark.unittest
@pytest.mark.parametrize("target", _NATIVE)
def test_storage_rejects_quoted_boolean(tmp_path, target):
    with pytest.raises(TemplateRuntimeError, match="compact_storage"):
        render_machine(tmp_path, target, _COUNTER, compact_storage="false")


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize(
    "content",
    [
        "温度高于上限时报警。" * 160,
        "温度 🌡️ 触发报警 ??/",
        r"Escaped delimiters: \u0027 \u003c \u003e \u0026, ??/",
    ],
    ids=["long_utf8", "astral", "escape_text"],
)
def test_canonical_source_round_trips_utf8_under_strict_c99(tmp_path, target, content):
    source = "/* %s */\n" % content + _COUNTER
    output, canonical = render_machine(tmp_path, target, source)
    assert content in canonical
    program = r"""
#include "machine.h"
#include <stdio.h>
int main(void) {
    return fputs(CounterMachine_dsl_source(), stdout) < 0;
}
"""
    binary = build_consumer(output, program)
    exported = subprocess.check_output([str(binary)]).replace(b"\r\n", b"\n")
    assert exported == canonical.encode("utf-8")


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
def test_hook_documentation_cannot_splice_c_source_lines(tmp_path, target):
    source = r"""
        state Pump {
            [*] -> Active;
            state Active {
                /* Save logs in C:\data\
                 * Check status ??/
                 */
                enter abstract Log;
            }
        }
    """
    output, canonical = render_machine(tmp_path, target, source)
    program = r"""
#include "machine.h"
#include <stdio.h>
int main(void) {
    return fputs(PumpMachine_dsl_source(), stdout) < 0;
}
"""
    binary = build_consumer(output, program)
    header = (output / "machine.h").read_text(encoding="utf-8")
    assert "Save logs" in header and "Check status" in header
    comments = (line for line in header.splitlines() if line.lstrip().startswith("//"))
    assert all(not line.rstrip().endswith(("\\", "??/")) for line in comments)
    exported = subprocess.check_output([str(binary)]).replace(b"\r\n", b"\n")
    assert exported == canonical.encode("utf-8")


@pytest.mark.unittest
@pytest.mark.parametrize("target", ("python",) + _NATIVE)
def test_disabling_export_omits_canonical_and_inline_documentation(tmp_path, target):
    source = """
        /* model_notes */
        state Pump {
            /* event_notes */
            event Demand;
            [*] -> Idle;
            state Idle {
                /* action_notes */
                enter abstract Log;
            }
            /* transition_notes */
            Idle -> Idle : /Demand;
        }
    """
    for embed in (True, False):
        output, canonical = render_machine(
            tmp_path / str(embed), target, source, embed_dsl_source=embed
        )
        for marker in (
            "model_notes",
            "action_notes",
            "transition_notes",
            "event_notes",
        ):
            assert marker in canonical
            for path in output.iterdir():
                if not embed or path.name in (
                    "machine.py",
                    "machine.c",
                    "README.md",
                    "README_zh.md",
                ):
                    assert (marker in path.read_text(encoding="utf-8")) is embed, path


@pytest.mark.unittest
@pytest.mark.parametrize("target", _NATIVE)
@pytest.mark.parametrize("compact", [False, True])
def test_generated_build_recipes_match_selected_storage(tmp_path, target, compact):
    output, _ = render_machine(tmp_path, target, _COUNTER, compact_storage=compact)
    for name in ("README.md", "README_zh.md"):
        guide = (output / name).read_text(encoding="utf-8")
        assert ("-DCOUNTER_MACHINE_ARENA_CAPACITY=" in guide) is not compact
        assert "PYFCSTM_GENERATED_STATIC_DIAGNOSTICS" in guide
        assert "PYFCSTM_GENERATED_NO_CONFIGURATION_TEXT" in guide
        assert "PYFCSTM_GENERATED_NO_HEAP" in guide


@pytest.mark.unittest
@pytest.mark.parametrize("target", ("c", "c_poll"))
@pytest.mark.parametrize("compact", [False, True])
def test_custom_native_names_apply_to_the_whole_kernel(tmp_path, target, compact):
    template = configured_template(target, tmp_path / "tpl", compact_storage=compact)
    config = Path(template) / "config.yaml"
    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    settings["globals"]["machine_class_name"]["template"] = "BoardMachine"
    settings["globals"]["machine_macro_name"]["template"] = "BOARD_FSM"
    config.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    output = tmp_path / "out"
    StateMachineCodeRenderer(template).render(
        load_state_machine_from_text(_COUNTER), str(output)
    )
    program = r"""
#include "machine.h"
int main(void) {
    BoardMachine m;
    if (!BoardMachine_init(&m) || !BoardMachine_cycle(&m%s)) return 1;
    return BoardMachine_vars(&m)->ticks == 1 ? 0 : 2;
}
""" % ("" if target.endswith("poll") else ", NULL, 0u")
    subprocess.check_call([str(build_consumer(output, program))])


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "python"])
def test_invalid_option_is_reported_as_a_template_error(tmp_path, target):
    source = tmp_path / "input.fcstm"
    source.write_text(_COUNTER, encoding="utf-8")
    template = configured_template(target, tmp_path / "tpl", embed_dsl_source="true")
    result = simulate_entry(
        pyfcstmcli,
        [
            "pyfcstm",
            "generate",
            "-i",
            str(source),
            "-t",
            template,
            "-o",
            str(tmp_path / "out"),
        ],
    )
    assert result.exitcode != 0
    message = result.stderr or result.stdout
    assert "embed_dsl_source" in message
    assert "Traceback" not in message


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True])
def test_custom_native_initializers_handle_parameters_and_variables(
    tmp_path, target, compact
):
    template = configured_template(target, tmp_path / "tpl", compact_storage=compact)
    config = Path(template) / "config.yaml"
    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    settings["globals"]["render_c_reset_vars_body"] = {
        "type": "template",
        "params": ["defines", "cls", "macro"],
        "template": (
            "    (void)machine;\n"
            "    scope->{% if parameters | default(false) %}limit = 11"
            "{% else %}ticks = 7{% endif %};\n"
            "    return {{ macro }}_SUCCESS;"
        ),
    }
    config.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    output = tmp_path / "out"
    StateMachineCodeRenderer(template).render(
        load_state_machine_from_text("param int limit = 0;" + _COUNTER), str(output)
    )
    consumer = r"""
#include "machine.h"
int main(void) {
    CounterMachine m;
    if (!CounterMachine_init(&m)) return 1;
    if (CounterMachine_get_param_limit(&m) != 11) return 2;
    return CounterMachine_vars(&m)->ticks == 7 ? 0 : 3;
}
"""
    subprocess.check_call([str(build_consumer(output, consumer))])


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True])
def test_parallel_owner_without_a_completing_branch(tmp_path, target, compact):
    source = """
        state Root {
            [*] -> Run;
            state Run {
                enter abstract Boot;
                region L { [*] -> A; state A; }
                region R { [*] -> B; state B; }
            }
            state Idle;
            Run -> Idle;
        }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    consumer = r"""
#include "machine.h"
int main(void) {
    RootMachine m;
    RootMachineConfiguration config;
    if (!RootMachine_init(&m) || !RootMachine_cycle(&m%s)) return 1;
    if (!RootMachine_get_configuration(&m, &config)) return 2;
    return config.at == ROOT_MACHINE_STATE_ROOT_RUN ? 0 : 3;
}
""" % ("" if target.endswith("poll") else ", NULL, 0u")
    subprocess.check_call([str(build_consumer(output, consumer))])


@pytest.mark.unittest
@pytest.mark.parametrize("target", ("python",) + _NATIVE)
def test_extracted_project_uses_its_own_components_across_models(tmp_path, target):
    project = Path(extract_template(target, str(tmp_path / "templates")))
    if target == "python":
        part, output_file, prefix = "module.py.j2", "machine.py", "#"
    else:
        part, output_file, prefix = "native/prelude.c.j2", "machine.c", "//"
    component = project / "components" / part
    assert component.is_file()
    component.write_text(
        prefix + " local {{ model.root_state.name }}\n" + component.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    renderer = StateMachineCodeRenderer(str(project))
    for name in ("Clock", "Sensor"):
        model = load_state_machine_from_text(
            "state %s { [*] -> On; state On; }" % name
        )
        output = tmp_path / name
        renderer.render(model, str(output))
        assert not (output / "components").exists()
        text = (output / output_file).read_text(encoding="utf-8")
        assert text.count(prefix + " local " + name + "\n") == 1
        assert name + "Machine" in text


@pytest.mark.unittest
def test_poll_cache_and_cycle_use_the_same_project_condition(tmp_path):
    """An edited guard must select the cache definition and its call together."""
    template = Path(extract_template("c_poll", str(tmp_path / "templates")))
    probes = template / "components" / "native" / "probes.c.j2"
    probes.write_text(
        probes.read_text(encoding="utf-8").replace(
            "PYFCSTM_OBSERVE_TRANSITION", "LOCAL_OBSERVER"
        ),
        encoding="utf-8",
    )
    source = "state Panel { [*] -> On; state On;" + "".join(
        "event Key%d; On -> On : /Key%d;" % (i, i) for i in range(16)
    ) + "}"
    output = tmp_path / "out"
    StateMachineCodeRenderer(str(template)).render(
        load_state_machine_from_text(source), str(output)
    )
    text = (output / "machine.c").read_text(encoding="utf-8")
    assert "#if !defined(LOCAL_OBSERVER) && PANEL_MACHINE_ARENA_CAPACITY" in text
    assert text.count("#if !(!defined(LOCAL_OBSERVER) && PANEL_MACHINE_ARENA_CAPACITY") == 2
    build_consumer(
        output, '#include "machine.h"\nint main(void) { return 0; }\n',
        definitions=("LOCAL_OBSERVER",),
    )

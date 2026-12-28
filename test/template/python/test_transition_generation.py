"""Check repeated Python generation work through the public renderer."""

import runpy
from collections import Counter
from pathlib import Path

import pytest
import yaml

from pyfcstm.model import State, load_state_machine_from_text
from pyfcstm.render import StateMachineCodeRenderer
from test.testings.template_options import configured_template

pytestmark = pytest.mark.unittest


def _sequence(size):
    lines = [
        "input int pulse; output int total = 0; output int tag = -1;",
        "state Conveyor { [*] -> Step0;",
    ]
    for i in range(size):
        lines.append(f"state Step{i};")
        for threshold, increment in [(2, 10), (1, 1)]:
            lines.append(
                f"Step{i} -> Step{(i + 1) % size} : if [pulse >= {threshold}] "
                f"effect {{ tag = {i * 2 + threshold}; total = total + {increment}; }}"
            )
    return load_state_machine_from_text("\n".join(lines + ["}"]))


def test_repeated_steps_visit_only_their_own_choices(tmp_path, monkeypatch):
    template = configured_template("python", tmp_path / "template")
    renderer = StateMachineCodeRenderer(template)
    # Count actual work on the public render path without a machine-dependent
    # timeout. Both probes delegate to the original Jinja operations.
    calls = Counter()
    compare = renderer.env.tests["equalto"]
    compile_text = renderer.env.from_string

    def equalto(left, right):
        calls["row comparisons"] += 1
        return compare(left, right)

    def from_string(*args, **kwargs):
        calls["fragment compilations"] += 1
        return compile_text(*args, **kwargs)

    monkeypatch.setitem(renderer.env.tests, "equalto", equalto)
    monkeypatch.setattr(renderer.env, "from_string", from_string)
    measurements = []
    for size in (3, 24):
        calls.clear()
        target = tmp_path / str(size)
        renderer.render(_sequence(size), str(target))
        measurements.append(calls.copy())
        runtime = runpy.run_path(str(target / "machine.py"))["ConveyorMachine"]()
        runtime.cycle(inputs={"pulse": 0})
        total = 0
        for i in range(2 * size):
            runtime.cycle(inputs={"pulse": 0})
            assert str(runtime.configuration) == f"Conveyor.Step{i % size}"
            runtime.cycle(inputs={"pulse": 1 + i % 2})
            total += 10 if i % 2 else 1
            assert runtime.vars["total"] == total
            assert runtime.vars["tag"] == (i % size) * 2 + 1 + i % 2
        assert str(runtime.configuration) == "Conveyor.Step0"

    small, large = measurements
    # At most a few checks per edge, even for the reversed DFS enumeration.
    assert large["row comparisons"] <= 8 * 48, measurements
    # A distinct tag on every edge still uses the same assignment template.
    # Allow for other pieces emitted once per state.
    assert large["fragment compilations"] <= 2 * small["fragment compilations"] + 48, (
        measurements
    )


def test_shared_action_references_follow_only_their_own_chain(tmp_path, monkeypatch):
    size = 32
    source = [
        "state Line { [*] -> Step0;",
        "state Library { enter abstract Register; }",
    ]
    for i in range(size):
        source.append(f"state Step{i} {{ enter ref /Library.Register; }}")
        source.append(f"Step{i} -> Step{(i + 1) % size};")
    model = load_state_machine_from_text("\n".join(source + ["}"]))
    template = configured_template("python", tmp_path / "template")
    renderer = StateMachineCodeRenderer(template)
    visits = 0
    original_range = renderer.env.globals["range"]

    def counted_range(*args):
        nonlocal visits
        items = original_range(*args)
        visits += len(items)
        return items

    monkeypatch.setitem(renderer.env.globals, "range", counted_range)
    target = tmp_path / "out"
    renderer.render(model, str(target))
    module = runpy.run_path(str(target / "machine.py"))
    calls = []

    class Line(module["LineMachine"]):
        def _abstract_hook_Line_Library_Register(self, ctx):
            calls.append(ctx.state_path)

    machine = Line()
    for _ in range(size):
        machine.cycle()
    assert calls == [("Line", f"Step{i}") for i in range(size)]
    for guide in ("README.md", "README_zh.md"):
        text = (target / guide).read_text(encoding="utf-8")
        assert text.count("def _abstract_hook_Line_Library_Register(") == 1
    # Each reference follows just one link, including for the two guides.
    assert visits <= 12 * (size + 1)


def test_multiple_wide_steps_share_the_composite_entry_check(tmp_path, monkeypatch):
    size = 32
    lines = [
        "input int mode; output int tag = -1;",
        "state Line { [*] -> Step0;",
    ]
    for i in range(size):
        lines.append(f"state Step{i};")
        for j in range(8):
            lines.append(
                f"Step{i} -> Step{(i + 1) % size} : if [mode == {j}] "
                f"effect {{ tag = {i * 8 + j}; }}"
            )
    model = load_state_machine_from_text("\n".join(lines + ["}"]))
    template = configured_template("python", tmp_path / "template")
    renderer = StateMachineCodeRenderer(template)
    visits = 0
    outgoing = State.transitions_from.fget
    names = Counter()
    state_path = renderer.env.filters["state_path"]

    def count_name(state):
        names[state.path] += 1
        return state_path(state)

    def count_outgoing(state):
        nonlocal visits
        visits += 1
        return outgoing(state)

    monkeypatch.setattr(State, "transitions_from", property(count_outgoing))
    monkeypatch.setitem(renderer.env.filters, "state_path", count_name)
    target = tmp_path / "program"
    renderer.render(model, str(target))
    machine = runpy.run_path(str(target / "machine.py"))["LineMachine"]()
    machine.cycle(inputs={"mode": -1})
    for j in range(8):
        for i in range(size):
            machine.cycle(inputs={"mode": j})
            assert machine.vars["tag"] == i * 8 + j
    # This property scans the enclosing transition list. Count all readers,
    # including model export, but exclude a full graph traversal per source.
    assert visits <= 24 * (size + 1)
    # One copy of the qualified name per file suffices for every edge.
    assert max(names.values(), default=0) <= 3


def test_repeated_fragments_obey_the_roles_of_each_render(tmp_path):
    renderer = StateMachineCodeRenderer(configured_template("python", tmp_path / "tpl"))
    body = """
    output int total = 0;
    state Meter {
        [*] -> Read;
        state Read;
        state Count;
        Read -> Count : if [pulse >= 1] effect { total = total + pulse; }
        Count -> Read : if [pulse >= 1] effect { total = total + pulse; }
    }
    """
    for i, (declaration, inputs, pulse) in enumerate(
        [
            ("input int pulse;", {"pulse": 2}, 2),
            ("param int pulse = 3;", {}, 3),
            ("control int pulse = 5;", {}, 5),
        ]
    ):
        folder = tmp_path / str(i)
        renderer.render(load_state_machine_from_text(declaration + body), str(folder))
        cls = runpy.run_path(str(folder / "machine.py"))["MeterMachine"]
        meter = cls()
        for n in range(5):
            meter.cycle(inputs=inputs)
            assert meter.vars["total"] == n * pulse


@pytest.mark.parametrize(
    "styles", [("python_integer",), ("python_runtime", "python_integer")]
)
def test_integer_tags_follow_the_configured_assignment_format(tmp_path, styles):
    template = configured_template("python", tmp_path / "template")
    config = Path(template) / "config.yaml"
    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    for name in styles:
        style = settings["stmt_styles"][name]
        style.setdefault("expr_templates", {})["Integer"] = (
            "int({{ node.value | repr }})"
        )
        style["state_var_target"] = "_v[str({{ name | tojson }})]"
        style["assign"] = "# assign {{ name }}\n" + style["assign"]
    config.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    output = tmp_path / "out"
    StateMachineCodeRenderer(template).render(_sequence(3), str(output))
    text = (output / "machine.py").read_text(encoding="utf-8")
    assert text.count("# assign total") > 0
    assert text.count("# assign tag") == text.count("# assign total")
    if "python_runtime" in styles:
        # A customized checked assignment must also handle literal tags.
        assert '_v[str("tag")] = self._evaluate_runtime_expr(' in text
        assert "lambda: int(2)," in text
    else:
        assert '_v[str("tag")] = int(' in text
    runtime = runpy.run_path(str(output / "machine.py"))["ConveyorMachine"]()
    runtime.cycle(inputs={"pulse": 0})
    runtime.cycle(inputs={"pulse": 2})
    assert runtime.vars["tag"] == 2 and runtime.vars["total"] == 10


@pytest.mark.parametrize("custom", ["assignment", "guard", "nested_literal"])
def test_runtime_style_overrides_still_apply_to_simple_cycles(tmp_path, custom):
    template = configured_template("python", tmp_path / "tpl")
    config = Path(template) / "config.yaml"
    settings = yaml.safe_load(config.read_text(encoding="utf-8"))
    runtime = settings["stmt_styles"]["python_runtime"]
    if custom == "assignment":
        runtime["assign"] = "{{ target }} = min(10, {{ expr }})"
    elif custom == "guard":
        settings["expr_styles"]["python_scope_expr"]["Name"] = (
            "min(10, scope[{{ node.name | tojson }}])"
        )
    else:
        runtime["expr_templates"].update(
            Integer="{{ node.value | float | expr_render }}",
            Float="min(10.0, {{ node.value | repr }})",
        )
    config.write_text(yaml.safe_dump(settings, sort_keys=False), encoding="utf-8")
    source = """
        def int limit = 12;
        output %s tag = 0;
        state Line {
            [*] -> A;
            state A { during { tag = 12; } }
            state B;
            A -> B : if [limit > 10] effect { tag = 4; }
        }
    """ % ("float" if custom == "nested_literal" else "int")
    target = tmp_path / "out"
    StateMachineCodeRenderer(template).render(
        load_state_machine_from_text(source), str(target)
    )
    machine = runpy.run_path(str(target / "machine.py"))["LineMachine"]()
    machine.cycle()
    assert machine.vars["tag"] == (12 if custom == "guard" else 10)
    machine.cycle()
    assert machine.vars["tag"] == (12 if custom == "guard" else 4)

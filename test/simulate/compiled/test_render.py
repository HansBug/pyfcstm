"""Check the layout used to talk to a private C model."""

import pytest

from pyfcstm.dsl import parse_with_grammar_entry
from pyfcstm.model import parse_dsl_node_to_state_machine
from pyfcstm.simulate.compiled._render import render_model

pytestmark = pytest.mark.unittest


def test_render_uses_model_declaration_order(controller, load_case, tmp_path):
    first = render_model(controller, tmp_path / "a")
    second = render_model(controller, tmp_path / "b")
    swapped = render_model(
        load_case("region_controller_interlock_swapped_order_stops_one_cycle_later"),
        tmp_path / "c",
    )
    assert first == second
    assert first.input_names == ("fault", "requested")
    assert first.variable_names == ("permit", "motor", "__forced_0")
    assert first.output_names == ("motor",)
    assert first.events == ("Controller.Start", "Controller.Stop")
    assert first.digest != swapped.digest
    assert first.key != swapped.key
    for name in ("model.c", "machine.c", "machine.h", "model_api.h"):
        assert (tmp_path / "a" / name).is_file()
    assert '#include "machine.c"' in (tmp_path / "a" / "model.c").read_text("utf-8")


@pytest.mark.parametrize("width", [0, 1, 17, 64])
def test_zero_and_wide_layouts(tmp_path, width):
    inputs = {f"i{k}": "float" if k % 2 else "int" for k in range(width)}
    text = "".join(f"input {kind} {name};\n" for name, kind in inputs.items())
    node = parse_with_grammar_entry(
        text + "state Root { [*] -> A; state A; }", "state_machine_dsl"
    )
    layout = render_model(parse_dsl_node_to_state_machine(node), tmp_path)
    assert layout.input_names == tuple(inputs)
    assert layout.input_types == tuple(inputs.values())
    assert not layout.variable_names and not layout.output_names
    assert not layout.parameter_names and not layout.events
    assert "#define FC_MODEL_KEY" in (tmp_path / "stamp.h").read_text("ascii")


def test_compile_renders_only_the_sources_and_preserves_template_bytes(controller, tmp_path):
    from pyfcstm.render import StateMachineCodeRenderer
    from pyfcstm.template import extract_template

    base = tmp_path / "plain"
    target = tmp_path / "compiled"
    renderer = StateMachineCodeRenderer(extract_template("c", str(tmp_path / "template")))
    renderer.render(controller, str(base))
    render_model(controller, target)
    assert {p.name for p in target.iterdir()} == {
        "model.c", "model_api.h", "stamp.h", "machine.h", "machine.c"
    }
    for filename in ("machine.c", "machine.h"):
        assert (base / filename).read_bytes() == (target / filename).read_bytes()


def test_all_generated_failure_codes_have_one_decoder(controller, tmp_path):
    import re

    from pyfcstm.simulate import SimulationRuntimeDfsError, SimulationRuntimeExpressionError
    from pyfcstm.simulate.compiled.errors import _FAILURES, _execution_error

    render_model(controller, tmp_path)
    engine = (tmp_path / "machine.c").read_text("utf-8")
    codes = {int(value): name for name, value in re.findall(r"_K_E_(\w+) = (\d+)", engine)}
    assert codes == {0: "NONE", 1: "LOOP", 2: "STEP", 3: "DEPTH", 4: "CAPACITY", 5: "OTHER"}
    header = (tmp_path / "model_api.h").read_text("utf-8")
    fields = re.search(r"enum \{\s*(FC_DIVISION_BY_ZERO[^}]+)\}", header).group(1)
    first = int(fields.split("=", 1)[1].split(",")[0])
    assert first == 16
    for code, name in enumerate(re.findall(r"FC_(\w+)", fields), first):
        codes[code] = name
        kind = "overflow" if name == "OVERFLOW_ERROR" else name.lower()
        error = _execution_error(code, "failed")
        assert isinstance(error, SimulationRuntimeExpressionError)
        assert error.kind == _FAILURES[code][0] == kind
        assert isinstance(error.__cause__, _FAILURES[code][1])
    assert set(codes) == set(_FAILURES)
    assert all(isinstance(_execution_error(code, "x"), SimulationRuntimeDfsError) for code in range(1, 6))
    assert type(_execution_error(0, "x")) is ValueError
    assert type(_execution_error(999, "x")) is ValueError

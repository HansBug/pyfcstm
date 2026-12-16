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

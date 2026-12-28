"""Public observations of rejected choices and interrupted generated cycles."""

import gc
import runpy
import weakref

import pytest

from test.testings.template_options import render_machine

_ROUTER = """
    input int sample;
    param int minimum = 2;
    def int count = 0;
    def int level = 0;
    state Router {
        event Run;
        [*] -> Idle;
        state Idle;
        pseudo state Check;
        state Record {
            enter abstract Report;
            during { count = count + 1; }
        }
        Idle -> Check : /Run effect { level = sample + 100; }
        Check -> Record : if [sample > minimum];
        Idle -> Record : /Run effect { level = level + sample; }
        Record -> Idle;
    }
"""


@pytest.mark.unittest
@pytest.mark.parametrize("embed", [True, False])
def test_rejected_choice_and_throwing_callback_keep_old_views(tmp_path, embed):
    output, _ = render_machine(tmp_path, "python", _ROUTER, embed_dsl_source=embed)
    module = runpy.run_path(str(output / "machine.py"))
    seen = []

    class Interrupt(RuntimeError):
        pass

    class TracedRouter(module["RouterMachine"]):
        def _abstract_hook_Router_Record_Report(self, ctx):
            seen.append(ctx)
            if len(seen) == 1:
                raise Interrupt("report interrupted")

    machine = TracedRouter()
    machine.cycle(inputs={"sample": 0})
    prior = machine.vars
    initial = machine.configuration
    with pytest.raises(Interrupt, match="report interrupted"):
        machine.cycle(["Router.Run"], inputs={"sample": 1})
    assert machine.cycle_count == 1
    assert machine.configuration == initial
    assert machine.vars == prior == {"count": 0, "level": 0}
    assert machine.last_inputs == {"sample": 0}
    assert len(seen) == 1
    assert seen[0].vars == {"count": 0, "level": 1}
    assert seen[0].inputs == {"sample": 1}
    with pytest.raises(TypeError):
        seen[0].vars["level"] = 4
    machine.cycle(["Router.Run"], inputs={"sample": 1})
    saved = machine.vars
    assert saved == {"count": 1, "level": 1}
    machine.cycle(inputs={"sample": 0})
    machine.cycle(["Router.Run", "Router.Run"], inputs={"sample": 5})
    assert machine.vars == {"count": 2, "level": 105}
    assert saved == {"count": 1, "level": 1}
    assert prior == {"count": 0, "level": 0}
    assert [ctx.vars["level"] for ctx in seen] == [1, 1, 105]
    owner = weakref.ref(machine)
    del machine
    gc.collect()
    assert owner() is None


@pytest.mark.unittest
def test_fallible_later_region_does_not_publish_earlier_writes_or_hooks(tmp_path):
    source = """
        input int divisor;
        def int reads = 0;
        def int result = 0;
        state Meter {
            [*] -> Run;
            state Run {
                region Count {
                    [*] -> Ready;
                    state Ready {
                        during { reads = reads + 1; }
                        during abstract Counted;
                    }
                }
                region Measure {
                    [*] -> Active;
                    state Active { during { result = (reads + 10) % divisor; } }
                }
            }
        }
    """
    output, _ = render_machine(tmp_path, "python", source)
    module = runpy.run_path(str(output / "machine.py"))
    seen = []

    class TracedMeter(module["MeterMachine"]):
        def _abstract_hook_Meter_Run_Count_Ready_Counted(self, ctx):
            seen.append(ctx.vars)

    machine = TracedMeter()
    machine.cycle(inputs={"divisor": 5})
    assert machine.vars == {"reads": 1, "result": 1}
    old = machine.vars
    position = machine.configuration
    with pytest.raises(module["SimulationRuntimeExpressionError"]) as error:
        machine.cycle(inputs={"divisor": 0})
    assert isinstance(error.value.__cause__, ZeroDivisionError)
    assert machine.configuration == position
    assert machine.vars == old
    assert machine.last_inputs == {"divisor": 5}
    assert not machine.last_cycle_was_delta
    assert machine.cycle_count == 1
    machine.cycle(inputs={"divisor": 7})
    assert machine.vars == {"reads": 2, "result": 5}
    assert seen == [{"reads": 1, "result": 0}, {"reads": 2, "result": 1}]
    assert old == {"reads": 1, "result": 1}


@pytest.mark.unittest
@pytest.mark.parametrize(
    "name", ["class", "lambda", "self", "_v", "_s", "math", "__debug__"]
)
def test_action_locals_do_not_shadow_python_names(tmp_path, name):
    # Both names are distinct legal DSL locals, including when one spelling
    # already looks like the generated name of the other.
    source = f"""
        input int sample;
        output int total = 0;
        state Counter {{
            [*] -> Ready;
            state Ready {{ during {{
                {name} = sample + 2;
                _local_{name} = sample + 3;
                if [{name} > 0] {{
                    total = {name} + _local_{name} + sign(sample) + floor(sqrt(4));
                }} else {{
                    total = _local_{name};
                }}
            }} }}
        }}
    """
    output, _ = render_machine(tmp_path, "python", source)
    machine = runpy.run_path(str(output / "machine.py"))["CounterMachine"]()
    for sample, expected in [(1, 10), (-2, 1), (4, 16)]:
        machine.cycle(inputs={"sample": sample})
        assert machine.vars == {"total": expected}

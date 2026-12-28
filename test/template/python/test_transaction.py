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
def test_rejected_last_exit_keeps_the_live_branch_for_the_next_cycle(tmp_path):
    source = """
        input int permit;
        state Root {
            [*] -> Run;
            state Run {
                region R { [*] -> X; state X; X -> [*]; }
            }
            pseudo state Gate;
            state Ready;
            Run -> Gate;
            Gate -> Ready : if [permit > 0];
        }
    """
    output, _ = render_machine(tmp_path, "python", source)
    machine = runpy.run_path(str(output / "machine.py"))["RootMachine"]()
    for permit, expected in [
        (0, "Root.Run{R: X}"),
        (0, "Root.Run{R: X}"),
        (1, "Root.Ready"),
    ]:
        machine.cycle(inputs={"permit": permit})
        assert machine.configuration == expected


@pytest.mark.unittest
def test_region_aspect_runs_at_the_scope_of_each_live_branch(tmp_path):
    source = """
        state Root {
            [*] -> Run;
            state Run {
                region R {
                    >> during before abstract Tick;
                    [*] -> A;
                    state A;
                }
            }
        }
    """
    output, _ = render_machine(tmp_path, "python", source)
    base = runpy.run_path(str(output / "machine.py"))["RootMachine"]
    seen = []
    (hook,) = base.get_abstract_hook_map().values()
    traced = type(
        "Traced", (base,), {hook: lambda self, ctx: seen.append(ctx.state_path)}
    )
    machine = traced()
    for _ in range(2):
        machine.cycle()
    assert seen == [("Root", "Run", "R", "A")] * 2


@pytest.mark.unittest
@pytest.mark.parametrize("guard", ["x > 0", "x < 0"])
def test_hot_pseudo_retries_during_in_the_same_cycle(tmp_path, guard):
    source = (
        """
        def int x = 0;
        state Root {
            [*] -> Ready;
            pseudo state Gate { during { x = x + 1; } }
            state Ready;
            Gate -> Ready : if [%s];
        }
    """
        % guard
    )
    output, _ = render_machine(tmp_path, "python", source)
    module = runpy.run_path(str(output / "machine.py"))
    machine = module["RootMachine"](initial_state="Root.Gate", initial_vars={"x": 0})
    if guard == "x > 0":
        machine.cycle()
        assert machine.configuration == "Root.Ready"
        assert machine.vars["x"] == 1
    else:
        with pytest.raises(
            module["SimulationRuntimeDfsError"], match="step safety limit"
        ):
            machine.cycle()
        assert machine.configuration == "Root.Gate"
        assert machine.vars["x"] == 0

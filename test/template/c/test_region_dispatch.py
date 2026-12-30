"""Observable order and rollback when dispatching events to parallel regions."""

from contextlib import closing

import pytest

from ._utils import build_c_runtime

pytestmark = pytest.mark.unittest


def _annunciator(count):
    source = [
        "input int signal;",
        "param int limit = 10;",
        "output int alarm_count = 0;",
        "output int audit = 0;",
        "state Panel { event Reset; [*] -> Armed;",
    ]
    for index in range(count):
        source.append(f"event Alarm{index}; event Ack{index};")
    source.append("state Armed {")
    for index in range(count):
        source.append(f"""
            region Detector{index} {{
                [*] -> Idle;
                state Idle;
                state Latched;
                Idle -> Latched : /Alarm{index} + [signal + alarm_count >= limit] effect {{
                    alarm_count = alarm_count + 1;
                    audit = (audit * 3 + {index}) % 251;
                }}
                Latched -> Idle : /Ack{index} effect {{
                    alarm_count = alarm_count - 1;
                    audit = (audit * 5 + {index}) % 251;
                }}
                Latched -> Idle : /Reset effect {{
                    alarm_count = alarm_count - 1;
                    audit = (audit * 7 + 1) % 251;
                }}
            }}""")
    return "\n".join(source + ["} }"])


@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
@pytest.mark.parametrize("count", [12, 35], ids=["one_word", "several_words"])
def test_private_alarms_and_a_shared_reset_preserve_row_priority(compact, count):
    final = count - 1
    with closing(build_c_runtime(_annunciator(count), compact=compact)) as runtime:

        def tick(signal, *events):
            runtime.cycle(
                ["Panel." + name for name in events], inputs={"signal": signal}
            )
            assert not runtime.last_cycle_was_delta

        tick(12)
        initial = runtime.configuration
        tick(12, f"Alarm{final}", "Alarm2", "Alarm2", "Alarm0")
        assert runtime.vars == {"alarm_count": 3, "audit": (2 * 3 + final) % 251}
        saved = runtime.configuration
        values = runtime.vars
        assert saved.count("Latched") == 3
        tick(12)
        assert runtime.configuration == saved
        # The global event must be tested on every live detector. A local
        # acknowledgement wins on detector 2, even when listed second.
        tick(12, "Reset", "Ack2")
        audit = ((values["audit"] * 7 + 1) * 5 + 2) * 7 + 1
        assert runtime.vars == {"alarm_count": 0, "audit": audit % 251}
        assert runtime.configuration == initial
        runtime.hot_start(saved, values, {"limit": 20})
        tick(17, "Ack0", "Alarm1")
        # Detector 1 observes the earlier write by detector 0 and rejects.
        assert runtime.vars == {"alarm_count": 2, "audit": values["audit"] * 5 % 251}
        assert runtime.configuration.count("Latched") == 2
        tick(18, "Alarm1")
        assert runtime.vars["alarm_count"] == 3
        tick(18, "Reset")
        assert runtime.configuration == initial


@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_failed_guarded_region_entry_discards_sibling_writes(compact):
    source = """
        input int ready;
        def int trace = 0;
        state Station {
            [*] -> Idle;
            state Idle { during { trace = trace + 1; } }
            Idle -> Running effect { trace = trace + 10; }
            state Running {
                region Motor {
                    [*] -> On effect { trace = trace + 100; }
                    state On;
                }
                region Interlock {
                    [*] -> Secured : if [ready == 1] effect { trace = trace + 1000; }
                    [*] -> Manual : if [ready == 2] effect { trace = trace + 2000; }
                    state Secured;
                    state Manual;
                }
            }
        }
    """
    with closing(build_c_runtime(source, compact=compact)) as runtime:
        for _ in range(3):
            runtime.cycle(inputs={"ready": 0})
            assert runtime.configuration == "Station.Idle"
        assert runtime.vars["trace"] == 3
        runtime.cycle(inputs={"ready": 2})
        assert "Manual" in runtime.configuration
        assert runtime.vars["trace"] == 2113


TRANSFER = """
    input int request;
    def int trace = 0;
    state Transfer {
        [*] -> Sending;
        state Sending {
            region Header {
                [*] -> Busy;
                state Busy;
                Busy -> [*] effect { trace = trace + 1; }
            }
            region Payload {
                [*] -> Busy;
                state Busy { during { trace = trace + 10; } }
                Busy -> [*] effect { trace = trace + 100; }
            }
        }
        pseudo state Accepted;
        state Done { enter { trace = trace + 1000; } }
        state Retried;
        Sending -> Accepted effect { trace = trace + 10000; }
        Accepted -> Done : if [request == 1];
        Sending -> Retried : if [request == 2];
        Done -> Sending;
        Retried -> Sending;
    }
"""


@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_last_exit_requires_a_viable_continuation(compact):
    both = "Transfer.Sending{Header: Busy, Payload: Busy}"
    last = "Transfer.Sending{Header: [done], Payload: Busy}"
    with closing(build_c_runtime(TRANSFER, compact=compact)) as runtime:

        def tick(request, expected, trace, delta=False):
            runtime.cycle(inputs={"request": request})
            assert runtime.configuration == expected
            assert runtime.vars == {"trace": trace}
            assert runtime.last_cycle_was_delta == delta

        tick(0, both, 10)
        # The header may finish. Payload must stay active while neither
        # continuation succeeds, without committing its attempted exit.
        tick(0, last, 21)
        tick(1, "Transfer.Done", 11121)
        tick(0, both, 11131)
        # The first guard fails. Continue to the second owner transition.
        tick(2, "Transfer.Retried", 11232)
        runtime.hot_start(last, {"trace": 21})
        tick(2, "Transfer.Retried", 121)
        runtime.hot_start("Transfer.Accepted", {"trace": 7})
        tick(0, "Transfer.Accepted", 7, delta=True)
        tick(1, "Transfer.Done", 1007)


def _guarded_channels(count, on_entry, local_reset_only=None):
    reset = "Active -> Idle : /Reset effect { latched = latched - 1; }"
    events = " ".join(f"event Fault{i}; event Ack{i};" for i in range(count))
    active = (
        "state Active { enter { entries = entries + 1; } }"
        if on_entry
        else "state Active;"
    )
    channels = "\n".join(
        f"""
        region Zone{i} {{
            [*] -> Idle;
            state Idle;
            {active}
            Idle -> Active : /Fault{i} + [signal >= 0] effect {{
                latched = latched + 1;
                total = total * 3 + {i + 1};
            }}
            Active -> Idle : /Ack{i} effect {{ latched = latched - 1; }}
            {reset if i != local_reset_only else ""}
        }}
    """
        for i in range(count)
    )
    return f"""
        input int signal;
        output int latched = 0;
        output int total = 0;
        output int entries = 0;
        state Panel {{ [*] -> On; event Reset; {events} state On {{ {channels} }} }}
    """


@pytest.mark.parametrize("on_entry", [False, True], ids=["effects", "with_entries"])
def test_wide_guarded_channels_keep_transition_targets_and_effect_rows(on_entry):
    # The first and last zones use distinct effect constants. A real enter
    # action also requires the complete lifecycle before the next zone runs.
    with closing(
        build_c_runtime(_guarded_channels(160, on_entry), compact=True)
    ) as runtime:

        def tick(signal, *names):
            runtime.cycle(
                ["Panel." + name for name in names], inputs={"signal": signal}
            )
            assert not runtime.last_cycle_was_delta

        tick(0)
        initial = runtime.configuration
        tick(-1, "Fault159")
        assert runtime.configuration == initial
        assert runtime.vars == {"latched": 0, "total": 0, "entries": 0}
        tick(1, "Fault159", "Fault63", "Fault0", "Fault63")
        saved, values = runtime.configuration, runtime.vars
        total = (1 * 3 + 64) * 3 + 160
        assert saved.count("Active") == 3
        assert values == {"latched": 3, "total": total, "entries": 3 if on_entry else 0}
        tick(1, "Ack63")
        assert runtime.vars["latched"] == 2
        tick(1, "Reset")
        assert runtime.configuration == initial
        runtime.hot_start(saved, values)
        tick(1, "Ack159", "Fault80", "Reset")
        assert runtime.configuration.count("Active") == 1
        assert runtime.vars == {
            "latched": 1,
            "total": total * 3 + 81,
            "entries": 4 if on_entry else 0,
        }
        tick(1, "Ack80")
        assert runtime.configuration == initial


def test_wide_guarded_channels_preserve_a_local_reset_policy():
    # One alarm requires a local acknowledgement. The following zone still
    # needs its original target and action even though the row lengths differ.
    source = _guarded_channels(160, False, local_reset_only=63)
    with closing(build_c_runtime(source, compact=True)) as runtime:
        runtime.cycle(inputs={"signal": 0})
        initial = runtime.configuration
        runtime.cycle(["Panel.Fault64", "Panel.Fault63"], inputs={"signal": 0})
        assert runtime.configuration.count("Active") == 2
        assert runtime.vars == {"latched": 2, "total": 64 * 3 + 65, "entries": 0}
        runtime.cycle(["Panel.Reset"], inputs={"signal": 0})
        assert runtime.configuration.count("Active") == 1
        assert runtime.vars["latched"] == 1
        runtime.cycle(["Panel.Ack63"], inputs={"signal": 0})
        assert runtime.configuration == initial


@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_parallel_hooks_see_entry_order_and_effects_before_the_next_region(compact):
    lanes = "\n".join(
        f"""
        region Lane{i} {{
            [*] -> Idle;
            state Idle {{ enter abstract Arrive; exit abstract Leave; }}
            state Live {{ enter abstract Start; during abstract Sample; }}
            Idle -> Live : if [level > {i}] effect {{ count = count + {i + 1}; }}
        }}
    """
        for i in range(4)
    )
    source = f"""
        input int level; def int count = 0;
        state Panel {{ [*] -> Run; state Run {{ {lanes} }} }}
    """
    calls = []

    def capture(ctx):
        calls.append((ctx.action_name, ctx.get_var("count"), ctx.configuration))

    with closing(build_c_runtime(source, compact=compact)) as runtime:
        runtime.install_hooks(
            {field: capture for field in runtime.get_abstract_hook_map().values()}
        )
        runtime.cycle(inputs={"level": 0})
        assert len(calls) == 4
        assert [config.count("[init]") for _, _, config in calls] == [3, 2, 1, 0]
        calls.clear()
        runtime.cycle(inputs={"level": 2})
        assert [
            (name, count, config.count("Live")) for name, count, config in calls
        ] == [
            ("Panel.Run.Lane0.Idle.Leave", 0, 0),
            ("Panel.Run.Lane0.Live.Start", 1, 1),
            ("Panel.Run.Lane0.Live.Sample", 1, 1),
            ("Panel.Run.Lane1.Idle.Leave", 1, 1),
            ("Panel.Run.Lane1.Live.Start", 3, 2),
            ("Panel.Run.Lane1.Live.Sample", 3, 2),
        ]

"""Observable event pulls and actions during indexed dispatch."""

from contextlib import closing

import pytest

from ._utils import build_c_runtime

_CHANNELS = (4, 2, 3, 0, 1)


def _receiver():
    # Each row repeats the same checks. A miss on an earlier row must still
    # pull each channel it reaches, even when the input selects a later row.
    lines = [
        "input int address;",
        "def int received = 0;",
        "state Radio {",
        "event Ch0; event Ch1; event Ch2; event Ch3; event Ch4;",
        "[*] -> Listen;",
        "state Listen { enter abstract Tune; during abstract Sample; }",
    ]
    for row in (0, 7, 2, 5):
        for channel in _CHANNELS:
            probe = "Probe{}x{}".format(row, channel)
            lines.extend(
                [
                    "pseudo state {};".format(probe),
                    "Listen -> {} : /Ch{};".format(probe, channel),
                    "{} -> Listen : if [address == {}] effect {{ received = {}; }}".format(
                        probe, row, row * 10 + channel
                    ),
                ]
            )
    return "\n".join(lines + ["}"])


@pytest.mark.unittest
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_receiver_polls_once_and_commits_actions_only_for_a_stable_choice(compact):
    trace = []

    def check(ctx):
        trace.append(
            (ctx.event_path, ctx.get_full_state_path(), ctx.get_var("received"))
        )
        return ctx.event_path in ("Radio.Ch2", "Radio.Ch3")

    def hook(ctx):
        trace.append(
            (ctx.action_name, ctx.get_full_state_path(), ctx.get_var("received"))
        )

    def install(machine):
        machine.install_event_checks(
            {"check_p5_Radio_p3_Ch{}".format(i): check for i in _CHANNELS}
        )
        machine.install_hooks(
            {name: hook for name in machine.get_abstract_hook_map().values()}
        )

    def probes(previous, count):
        return [
            ("Radio.Ch{}".format(i), "Radio.Listen", previous)
            for i in _CHANNELS[:count]
        ]

    def actions(value):
        return [
            ("Radio.Listen." + name, "Radio.Listen", value)
            for name in ("Tune", "Sample")
        ]

    with closing(build_c_runtime(_receiver(), compact=compact)) as machine:
        install(machine)
        machine.cycle(inputs={"address": 0})
        assert trace == actions(0)
        trace.clear()
        machine.cycle(inputs={"address": 0})
        assert trace == probes(0, 2) + actions(2)
        trace.clear()
        machine.cycle(inputs={"address": 5})
        assert trace == probes(2, 5) + actions(52)
        trace.clear()
        machine.cycle(inputs={"address": 3})
        assert trace == probes(52, 5) + actions(52)[1:]
        trace.clear()
        machine.hot_start("Radio.Probe7x3", {"received": 91})
        install(machine)
        machine.cycle(inputs={"address": 5})
        assert trace == []
        assert machine.last_cycle_was_delta
        assert machine.vars == {"received": 91}
        machine.cycle(inputs={"address": 7})
        assert trace == actions(73)
        assert not machine.last_cycle_was_delta

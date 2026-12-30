"""Compare public generated cycles with the simulator on tables with competing rows."""

import runpy
from contextlib import ExitStack, closing

import pytest

from pyfcstm.model import load_state_machine_from_text
from pyfcstm.simulate import SimulationRuntime
from test.template.c._utils import build_c_runtime
from test.template.c_poll._utils import build_c_runtime as build_poll_runtime
from test.testings.template_options import render_machine

pytestmark = pytest.mark.unittest


def _compare(tmp_path, target, source, frames, parameters=None):
    """Read the whole configuration and the committed data after every frame."""
    model = load_state_machine_from_text(source)
    reference = SimulationRuntime(
        model, parameters=parameters, input_source=frames[0][1]
    )
    with ExitStack() as stack:
        if target == "python":
            output, _ = render_machine(tmp_path, "python", source)
            module = runpy.run_path(str(output / "machine.py"))
            cls = module[model.root_state.name + "Machine"]
            machine = cls(parameters=parameters)
        else:
            build = build_poll_runtime if target.endswith("_poll") else build_c_runtime
            machine = stack.enter_context(
                closing(
                    build(
                        source,
                        parameters=parameters,
                        compact=target.startswith("compact"),
                    )
                )
            )
        snapshots = []
        for events, inputs in frames:
            cycle = reference.cycle(events, inputs=inputs)
            machine.cycle(events, inputs=inputs)
            assert machine.configuration == str(reference.configuration)
            assert machine.last_cycle_was_delta == cycle.delta
            assert dict(machine.vars) == dict(reference.vars)
            assert machine.last_inputs == reference.last_inputs
            snapshots.append(dict(machine.vars))
        return snapshots


@pytest.mark.parametrize("target", ["c", "compact", "python"])
@pytest.mark.parametrize("shape", ["steps", "descending", "notched"])
def test_threshold_search_starts_at_the_first_eligible_row(tmp_path, target, shape):
    # Vary both the depth of the decreasing chain and the number of holes.
    # A binary search of the second column alone would select a masked row.
    minimum = list(range(22, 5, -1))
    if shape == "steps":
        minimum = [14, 12, 16, 10, 13, 9, 11, 8, 17, 18, 19, 5, 6, 7, 8, 20, 14]
    elif shape == "notched":
        minimum[3] = 24
    rows = "\n".join(
        f"Run -> Run : if [load - drift < {4 * i + 1} && quality > floor_limit + {low}] "
        f"effect {{ choice = {i}; accepted = accepted + 1; }}"
        for i, low in enumerate(minimum)
    )
    source = (
        """
        input int load; input int quality;
        param int drift = 0; param int floor_limit = 0;
        output int choice = -1; def int accepted = 0;
        state Regulator { [*] -> Run; state Run; %s }
    """
        % rows
    )
    frames = [
        ([], {"load": level, "quality": quality})
        for level in (-8, -6, -5, 6, 9, 58, 59, 95)
        for quality in (0, 9, 10, 11, 13, 17, 23, 25, 26, 28)
    ]
    actual = _compare(
        tmp_path, target, source, frames, parameters={"drift": -6, "floor_limit": 3}
    )
    assert actual[0]["accepted"] == 0
    assert actual[9]["choice"] == 0
    assert actual[-1]["accepted"] == actual[-11]["accepted"]


@pytest.mark.parametrize("target", ["c", "compact", "python"])
@pytest.mark.parametrize("predicate", ["window", "masked", "repeated"])
def test_overlapping_rows_keep_declaration_order(tmp_path, target, predicate):
    def guard(i):
        if predicate == "window":
            return f"code >= {i} && code < {i + 7} && quality > {24 - i}"
        if predicate == "masked":
            return f"quality > {24 - i} && (code & 7) == {i % 8}"
        return f"quality > {i % 5} && code == {i % 12}"

    rows = "\n".join(
        f"Idle -> Idle : if [{guard(i)}] effect {{ choice = {i}; hits = hits + 1; }}"
        for i in range(23)
    )
    source = (
        """
        input int code; input int quality;
        output int choice = -1; def int hits = 0;
        state Reader { [*] -> Idle; state Idle; %s }
    """
        % rows
    )
    frames = [
        ([], {"code": code, "quality": quality})
        for code in (0, 1, 7, 8, 11, 12, 18, 22, 29, -1, 4095)
        for quality in (0, 2, 5, 14, 18, 24, 25)
    ]
    snapshots = _compare(tmp_path, target, source, frames)
    assert snapshots[0]["hits"] == 0
    assert snapshots[6]["choice"] == 0
    assert snapshots[-1]["hits"] > 1


@pytest.mark.parametrize("target", ["c", "c_poll", "compact", "python"])
def test_multiple_events_retain_priority_with_duplicate_codes(tmp_path, target):
    # Both ports 0 and 8 can handle command 0, but port 0 is declared first.
    rows = "\n".join(
        f"event Port{i}; Wait -> Wait : /Port{i} + [command == {i % 8}] "
        f"effect {{ chosen = {i}; count = count + 1; }}"
        for i in range(37)
    )
    source = (
        """
        input int command; output int chosen = -1; def int count = 0;
        state Router { [*] -> Wait; state Wait; %s }
    """
        % rows
    )
    frames = [
        ([f"Router.Port{i}" for i in packet], {"command": command})
        for command, packet in [
            (0, ()),
            (0, (32, 8, 0, 0)),
            (0, (32, 8)),
            (4, (32, 36)),
            (3, (36, 35, 7)),
            (9, (0, 8)),
        ]
    ]
    snapshots = _compare(tmp_path, target, source, frames)
    assert [x["chosen"] for x in snapshots] == [-1, 0, 8, 36, 35, 35]
    assert snapshots[-1]["count"] == 4


@pytest.mark.parametrize("target", ["c", "compact", "python"])
def test_guarded_entry_only_publishes_the_accepted_batch(tmp_path, target):
    declarations = "\n".join(f"def int bin{i} = {i};" for i in range(24))
    writes = "\n".join(f"bin{i} = (bin{i} + dose + {i}) % 2048;" for i in range(24))
    source = """
        input int dose; output int total = 0;
        %s
        state Batcher {
            [*] -> Wait; state Wait;
            state Change {
                enter { %s total = bin0 + bin1; }
                [*] -> Accept : if [total %% 17 < 4 && dose < 48];
                state Accept; Accept -> [*];
            }
            Wait -> Change; Change -> Wait;
        }
    """ % (declarations, writes)
    frames = [([], {"dose": x}) for x in (0, 48, 7, 0, 0, -2, 0, 31, 3, 2, 0)]
    snapshots = _compare(tmp_path, target, source, frames)
    assert snapshots[1] == snapshots[0]
    assert snapshots[2]["bin23"] == 23
    assert snapshots[3]["bin23"] == 46


@pytest.mark.parametrize("target", ["compact", "c_poll", "python"])
def test_owner_switch_and_forced_exit_discard_inactive_branches(tmp_path, target):
    def zone(i):
        return f"""
            region Zone{i} {{
                [*] -> Ready;
                state Ready {{ during {{ work = work + 1; }} }}
                state Active {{ during {{ work = work + {i + 1}; }} }}
                Ready -> Active : if [signal > {10 + i}];
                Active -> Ready : if [signal < 60];
            }}
        """

    def mode(index):
        return f"""
            state Mode{index} {{
                enter {{ count = count + 1; }}
                {"".join(zone(i) for i in range(4))}
            }}
            Idle -> Mode{index} : if [signal % 3 == {index}];
            !Mode{index} -> Idle : if [signal < 17];
        """

    source = """
        input int signal; def int work = 0; output int count = 0;
        state Panel { [*] -> Idle; state Idle; %s }
    """ % "".join(mode(i) for i in range(3))
    frames = [
        ([], {"signal": level}) for level in (0, 30, 80, 80, 0, 31, 19, 9, 32, 90, 60)
    ]
    snapshots = _compare(tmp_path, target, source, frames)
    assert snapshots[-1]["count"] == 3
    assert snapshots[-1]["work"] >= 20


@pytest.mark.parametrize("target", ["c", "compact", "c_poll", "python"])
def test_region_local_exit_predicate_observes_only_accepted_writes(tmp_path, target):
    axes = "\n".join(
        f"""
        region Axis{i} {{
            [*] -> Open; state Open;
            state Process {{
                [*] -> Clamp : if [torque < limit]; state Clamp;
                state Release {{ during {{ power = (power + {i + 3}) % 2048; }} }}
                Clamp -> Release : if [position > {27 + i}];
                Release -> [*] : if [position < 8] effect {{ good = good + 1; }}
            }}
            state Blocked {{ enter {{ errors = errors + 1; }} }}
            Open -> Process : if [order > {32 + i}];
            Process -> Open : if [good % 3 != 0];
            Open -> Blocked : /Halt; Blocked -> Open : /Clear;
        }}
    """
        for i in range(4)
    )
    source = (
        """
        input int position; input int order; input int torque;
        param int limit = 90; output int errors = 0;
        def int good = 0; def int power = 0;
        state Cell { event Clear; event Halt; [*] -> Auto; state Auto { %s } }
    """
        % axes
    )
    frames = [
        (
            [f"Cell.{ev}"] if ev else [],
            {"order": order, "position": pos, "torque": torque},
        )
        for ev, order, pos, torque in [
            ("", 0, 0, 0),
            ("Halt", 40, 0, 92),
            ("Clear", 0, 0, 0),
            ("", 40, 8, 89),
            ("", 40, 36, 89),
            ("", 0, 4, 0),
            ("", 0, 4, 0),
        ]
    ]
    snapshots = _compare(tmp_path, target, source, frames)
    assert snapshots[1]["errors"] == 4
    # The third and fourth probes both see 2, test with 3, then roll back.
    assert snapshots[-1]["good"] == 2
    assert snapshots[-1]["power"] > 0


@pytest.mark.parametrize("target", ["compact", "c_poll", "python"])
def test_nested_regions_read_values_from_this_cycle_in_order(tmp_path, target):
    racks = "\n".join(
        f"""
        region Rack{i} {{ [*] -> Module; state Module {{
            region Sensor {{ [*] -> Read;
                state Read {{ during {{ total = total + (signal + {i}) % 4; }} }} }}
            region Actuator {{ [*] -> Brake; state Brake;
                state Move {{ during {{ accepted = accepted + 1; }} }}
                Brake -> Move : if [quality > {20 + i} && total > 1];
                Move -> Brake : /Trip;
                Move -> Brake : if [quality < 8]; }}
        }} }}
    """
        for i in range(3)
    )
    source = (
        """
        input int signal; input int quality; output int total = 0; def int accepted = 0;
        state Line {
            event Trip; [*] -> Idle; state Idle; Idle -> Auto : if [quality > 27];
            state Auto { >> during before { total = 0; } %s }
        }
    """
        % racks
    )
    frames = [
        (["Line.Trip"] if trip else [], {"signal": x, "quality": quality})
        for x, quality, trip in [
            (0, 0, False),
            (0, 30, False),
            (0, 30, False),
            (0, 30, False),
            (0, 30, True),
            (2, 22, False),
            (3, 29, False),
            (0, 1, False),
        ]
    ]
    snapshots = _compare(tmp_path, target, source, frames)
    assert snapshots[3]["accepted"] > 0
    assert snapshots[4]["accepted"] == snapshots[3]["accepted"]
    assert snapshots[-1]["total"] == 3


@pytest.mark.parametrize("target", ["c", "compact", "c_poll", "python"])
def test_disjoint_groups_apply_interlocks_before_local_events(tmp_path, target):
    def group(name, weight):
        heads = "\n".join(
            f"""
            region Head{i} {{
                [*] -> Rest; state Rest;
                state Work {{ during {{ load = (load + {weight + i}) % 251; }} }}
                state Timeout {{ enter {{ faults = faults + 1; }} }}
                Rest -> Work : /Start + [power > {i + 2}];
                Work -> Timeout : if [power < {i + 1}];
                Work -> Rest : /Cancel;
                Timeout -> Rest : /Retry;
            }}
        """
            for i in range(3)
        )
        return f"""
            state {name} {{
                enter {{ load = 0; }}
                >> during before {{ load = 0; }}
                >> during after {{ previous = load; }}
                {heads}
            }}
            !{name} -> Ready : /Maintain;
            !{name} -> Locked : /Overload;
        """

    source = """
        input int selector; input int power; output int load = 0;
        def int previous = 0; def int faults = 0;
        state Press {
            event Start; event Cancel; event Overload; event Maintain; event Resume; event Retry;
            [*] -> Ready; state Ready; state Locked;
            Ready -> Run : if [selector == 1];
            Ready -> Service : if [selector == 2];
            Locked -> Ready : /Resume;
            %s %s
        }
    """ % (group("Run", 1), group("Service", 10))
    frames = [
        ([f"Press.{x}" for x in packet.split()], {"selector": mode, "power": power})
        for packet, mode, power in [
            ("", 0, 0),
            ("", 1, 8),
            ("Start", 1, 8),
            ("", 1, 8),
            ("Cancel", 1, 2),
            ("Retry", 1, 8),
            ("Maintain", 1, 8),
            ("", 2, 9),
            ("Start", 2, 9),
            ("", 2, 9),
            ("Cancel Overload", 2, 0),
            ("Resume", 2, 9),
            ("", 1, 9),
        ]
    ]
    snapshots = _compare(tmp_path, target, source, frames)
    assert snapshots[3]["previous"] == 6
    assert snapshots[9]["previous"] == 33
    assert snapshots[-1]["faults"] == 1


@pytest.mark.parametrize("target", ["c", "c_poll", "python"])
def test_ranges_keep_first_eligible_event_across_channels(tmp_path, target):
    events = " ".join(f"event Bus{i};" for i in range(8))
    rows = "\n".join(
        f"Ready -> Ready : /Bus{i % 8} + [sample >= {3 * i} && sample < {3 * i + 17} && quality > {i % 5}] "
        f"effect {{ price = {i}; visits = visits + 1; }}"
        for i in range(32)
    )
    source = """
        input int sample; input int quality; output int price = -1; def int visits = 0;
        state Rate { [*] -> Ready; state Ready; %s %s }
    """ % (events, rows)
    frames = [
        (
            [f"Rate.Bus{i}" for i in (7, 3, 0, 2, 3)],
            {"sample": level, "quality": quality},
        )
        for level in (-1, 0, 9, 16, 17, 23, 24, 39, 80, 96, 109, 110)
        for quality in (0, 2, 5)
    ]
    snapshots = _compare(tmp_path, target, source, frames)
    assert snapshots[8]["price"] == 0
    assert snapshots[-1]["price"] == 31


def test_sparse_bank_preserves_shared_reset_and_row_offsets(tmp_path):
    # A broadcast visits the entire bank. A sparse frame must preserve the
    # declaration order even when bits are set in several different words.
    width = 112
    events = " ".join(f"event Read{i};" for i in range(width))
    readers = "\n".join(
        f"""
        region Reader{i} {{ [*] -> Low; state Low; state High;
            Low -> High : /Read{i} effect {{ count = count + 1; total = total + {i + 1}; }}
            High -> Low : /Reset effect {{ count = count - 1; }}
        }}
    """
        for i in range(width)
    )
    source = """
        input int sample; def int count = 0; output int total = 0;
        state Bank { [*] -> Monitor; event Reset; %s state Monitor { %s } }
    """ % (events, readers)
    packet = ["Bank.Read111", "Bank.Read31", "Bank.Read63", "Bank.Read0"]
    frames = [
        (events, {"sample": 0})
        for events in [
            [],
            packet,
            packet,
            ["Bank.Reset", "Bank.Read3"],
            ["Bank.Reset"],
            ["Bank.Read111"],
        ]
    ]
    snapshots = _compare(tmp_path, "compact", source, frames)
    assert [x["count"] for x in snapshots] == [0, 4, 4, 1, 0, 1]
    assert snapshots[-1]["total"] == 112 + 32 + 64 + 1 + 4 + 112


@pytest.mark.parametrize("target", ["c", "compact", "python"])
def test_sparse_overlapping_intervals_keep_interleaved_override(tmp_path, target):
    # A quality override is independent of the sample. It loses to a matching
    # earlier band, but wins over any later band and also applies in the gaps.
    bands = [
        f"level >= {i * 150000} && level < {i * 150000 + 185000} && quality >= {i % 4}"
        for i in range(21)
    ]
    bands.insert(2, "quality == 12")
    rows = "\n".join(
        f"Run -> Run : if [{test}] effect {{ selected = {i}; count = count + 1; }}"
        for i, test in enumerate(bands)
    )
    source = (
        """
        input int level; input int quality;
        output int selected = -1; def int count = 0;
        state Sensor { [*] -> Run; state Run; %s }
    """
        % rows
    )
    samples = [(0, 0), (-1, 0), (300000, 12), (334999, 12), (335000, 12), (335000, 2)]
    samples += [(600000, 0), (3184999, 1), (3185000, 1), (1 << 61, 12)]
    frames = [([], {"level": x, "quality": y}) for x, y in samples]
    snapshots = _compare(tmp_path, target, source, frames)
    assert [s["selected"] for s in snapshots] == [-1, -1, 1, 1, 2, 3, 5, 21, 21, 2]
    assert snapshots[-1]["count"] == 7


@pytest.mark.parametrize("target", ["c", "compact", "c_poll", "python"])
def test_event_order_survives_rejected_channel_entry(tmp_path, target):
    # Event declaration, transition priority and packet order all differ.
    # A failed child entry must also undo the write to the channel number.
    events = " ".join(f"event Port{i};" for i in range(36))
    channels = "\n".join(
        f"""
        state Channel{i} {{
            [*] -> Open : if [permit > {i % 3}]; state Open; Open -> [*];
        }}
        Wait -> Channel{i} : /Port{34 - 2 * i} + [permit >= 0]
            effect {{ last = {i}; count = count + 1; }}
        Channel{i} -> Wait;
        """
        for i in range(18)
    )
    source = """
        input int permit; output int last = -1; def int count = 0;
        state Panel { [*] -> Wait; state Wait; %s %s }
    """ % (events, channels)
    frames = [
        ([f"Panel.Port{i}" for i in packet], {"permit": permit})
        for permit, packet in [
            (1, []),
            (1, [35]),
            (1, [32]),
            (1, [28, 32, 30]),
            (1, []),
            (3, [0, 32, 34, 34]),
            (3, []),
            (3, [0]),
        ]
    ]
    snapshots = _compare(tmp_path, target, source, frames)
    assert [s["last"] for s in snapshots] == [-1, -1, -1, 3, 3, 0, 0, 17]
    assert snapshots[-1]["count"] == 3


@pytest.mark.parametrize("target", ["c", "compact", "c_poll", "python"])
@pytest.mark.parametrize("local", ["i", "slot"])
def test_repeated_channel_updates_keep_the_action_local(tmp_path, target, local):
    # The voltage adjustment is the same for every channel. Its local name
    # must still refer to the sampled value inside a generated store loop.
    channels = range(16)
    declarations = "\n".join(f"output int ch{k} = {k};" for k in channels)
    updates = "\n".join(f"ch{k} = ch{k} + {local};" for k in channels)
    source = f"""
        input int voltage;
        output int applied = 0;
        {declarations}
        state Panel {{
            [*] -> Sample;
            state Sample {{ during {{
                {local} = voltage - 12;
                {updates}
                applied = {local};
            }} }}
        }}
    """
    frames = [([], {"voltage": value}) for value in (15, 5, 12)]
    snapshots = _compare(tmp_path, target, source, frames)
    assert [s["applied"] for s in snapshots] == [3, -7, 0]
    assert [snapshots[-1][f"ch{k}"] for k in channels] == [k - 4 for k in channels]


@pytest.mark.parametrize("target", ["c", "compact", "c_poll", "compact_poll", "python"])
def test_blocked_nested_cold_start_does_not_publish_ancestor_writes(tmp_path, target):
    regions = ["region Lane%d { [*] -> A; state A; }" % index for index in range(7)]
    source = """
        input int ready;
        def int x = 0;
        state Root {
            [*] -> Control effect { x = x + 1; }
            state Control {
                [*] -> Run;
                state Run {
                    %s
                    region Last { [*] -> A : if [ready > 0]; state A; }
                }
            }
        }
    """ % "\n".join(regions)
    frames = [([], {"ready": x}) for x in (0, 0, 1, 0)]
    _compare(tmp_path, target, source, frames)


@pytest.mark.parametrize("target", ["c", "compact", "c_poll", "compact_poll", "python"])
def test_region_leaf_does_not_inherit_the_guard_of_a_sibling_gate(tmp_path, target):
    regions = [
        "region Lane%d { [*] -> Gate; state Gate; Gate -> [*]; }" % index
        for index in range(4)
    ]
    source = """
        input int permit;
        state Root {
            [*] -> Run;
            state Run { %s }
            pseudo state Gate;
            state Done;
            Run -> Gate;
            Gate -> Done : if [permit > 0];
        }
    """ % "\n".join(regions)
    frames = [([], {"permit": x}) for x in (0, 0, 1)]
    _compare(tmp_path, target, source, frames)


@pytest.mark.parametrize("target", ["c", "compact", "c_poll", "compact_poll"])
def test_inlined_action_temporary_cannot_shadow_the_machine(tmp_path, target):
    source = """
        def int x = 0;
        state Root {
            [*] -> A;
            state A { during { fcx = x + 1; x = fcx; } }
            state B;
            A -> B;
            B -> A;
        }
    """
    _compare(tmp_path, target, source, [([], {})] * 4)

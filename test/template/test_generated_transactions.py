"""Rollback and retry through the public interfaces of generated machines."""

import runpy
import subprocess

import pytest

from test.testings.template_options import (
    build_consumer,
    check_header,
    render_machine,
)

_RESTART = """
    input int reading;
    param int limit = 2;
    def int count = 0;
    state Cell {
        [*] -> Run;
        state Run {
            region Log {
                [*] -> Started;
                state Started {
                    enter { count = count + 10; }
                    during { count = count + 1; }
                }
            }
            region Valve {
                [*] -> Closed;
                state Closed;
                pseudo state Check;
                state Open;
                Closed -> Check;
                Check -> Open : if [reading > limit];
            }
        }
    }
"""

_RESTART_CONSUMER = r"""
#include "machine.h"
#include <stdio.h>
#define CHECK(expr) do { if (!(expr)) { fprintf(stderr, "%d: %s\n", __LINE__, #expr); return 1; } } while (0)

static CellMachine m;
static int step(int value) {
    CellMachineInputs input;
    input.reading = value;
#ifdef POLLING
    return CellMachine_cycle_with_inputs(&m, &input);
#else
    return CellMachine_cycle_with_inputs(&m, NULL, 0, &input);
#endif
}

int main(void) {
    CellMachineConfiguration before, after;
    CellMachineParameters parameters = {17};
    CellMachineVars vars = {41};
    const CellMachineStateId check = CELL_MACHINE_STATE_CELL_RUN_VALVE_CHECK;
    int complete, attempt;
    CHECK(CellMachine_init(&m));
    for (complete = 0; complete < 2; ++complete) {
        if (complete) {
            before.at = CELL_MACHINE_STATE_CELL_RUN;
            before.regions[0] = CELL_MACHINE_STATE_CELL_RUN_LOG_STARTED;
            before.regions[1] = check;
            CHECK(CellMachine_hot_start_at_with_parameters(&m, &before, &vars, &parameters));
        } else {
            CHECK(CellMachine_hot_start_with_parameters(&m, check, &vars, &parameters));
        }
        CHECK(CellMachine_get_param_limit(&m) == 17);
        CHECK(!CellMachine_last_inputs(&m));
        CHECK(!CellMachine_last_cycle_was_delta(&m));
        CHECK(CellMachine_get_configuration(&m, &before));
        for (attempt = 0; attempt < 2; ++attempt) {
            CHECK(step(3));
            CHECK(CellMachine_last_cycle_was_delta(&m));
            CHECK(CellMachine_vars(&m)->count == 41);
            CHECK(CellMachine_get_configuration(&m, &after));
            CHECK(after.at == before.at && after.regions[0] == before.regions[0]);
            CHECK(after.regions[1] == check);
        }
        CHECK(step(18));
        CHECK(!CellMachine_last_cycle_was_delta(&m));
        CHECK(CellMachine_get_configuration(&m, &after));
        CHECK(after.regions[1] == CELL_MACHINE_STATE_CELL_RUN_VALVE_OPEN);
        CHECK(CellMachine_vars(&m)->count == (complete ? 42 : 52));
    }
    return 0;
}
"""


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_parameter_restart_rolls_back_sibling_until_pseudo_can_continue(
    tmp_path, target, compact
):
    output, _ = render_machine(tmp_path, target, _RESTART, compact_storage=compact)
    definitions = ("POLLING",) if target == "c_poll" else ()
    binary = build_consumer(output, _RESTART_CONSUMER, definitions)
    subprocess.run([str(binary)], check=True)


_POLL = """
    def int n = 0;
    state Root {
        event Attempt;
        event First;
        event Last;
        [*] -> Idle;
        state Idle;
        pseudo state Test;
        Idle -> Test : /Attempt effect { n = n + 1; }
        Test -> Idle : /First effect { n = n + 10; }
        Test -> Idle : /Last effect { n = n + 20; }
        Idle -> Idle effect { n = n + 100; }
    }
"""

_POLL_CONSUMER = r"""
#include "machine.h"
#include <stdio.h>
static int calls;
static int enabled;
static RootMachine m;
static int query(RootMachine *owner, const RootMachineEventContext *ctx, void *data) {
    (void)owner;
    (void)data;
    ++calls;
    printf("%d %d %ld\n", (int)ctx->event_id, (int)ctx->current_state_id, (long)ctx->vars->n);
    return ctx->event_id == ROOT_MACHINE_EVENT_ROOT_ATTEMPT || enabled;
}
static const RootMachineEventChecks queries = {query, query, query};

int main(void) {
    if (!RootMachine_init(&m)) return 1;
    RootMachine_set_event_checks(&m, &queries, NULL);
    if (!RootMachine_cycle(&m) || calls != 0) return 2;
    /* Both continuations fail. The next row must see the original value. */
    if (!RootMachine_cycle(&m) || RootMachine_vars(&m)->n != 100) return 3;
    enabled = 1;
    /* Probe siblings in reverse, then commit the first declared live edge. */
    if (!RootMachine_cycle(&m) || RootMachine_vars(&m)->n != 111) return 4;
    return calls == 6 ? 0 : 5;
}
"""


@pytest.mark.unittest
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_poll_probes_see_speculative_values_once_even_on_rejection(tmp_path, compact):
    output, _ = render_machine(tmp_path, "c_poll", _POLL, compact_storage=compact)
    binary = build_consumer(output, _POLL_CONSUMER)
    calls = subprocess.check_output([str(binary)], text=True).splitlines()
    assert calls == ["0 1 0", "2 2 1", "1 2 1", "0 1 100", "2 2 101", "1 2 101"]


_WRITEBACK = """
    input float sample;
    def int level = 0;
    def int reads = 0;
    state Meter {
        [*] -> Active;
        state Active { during { reads = reads + 1; level = sample; } }
    }
"""


@pytest.mark.unittest
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_static_float_diagnostics_leave_committed_values_and_inputs_untouched(
    tmp_path, compact
):
    output, _ = render_machine(tmp_path, "c", _WRITEBACK, compact_storage=compact)
    program = r"""
#include "machine.h"
#include <stdio.h>
static MeterMachine m;
int main(void) {
    const MeterMachineInputs ok = {11.0}, fractional = {-0.125};
    if (!MeterMachine_init(&m)) return 1;
    if (!MeterMachine_cycle_with_inputs(&m, NULL, 0, &ok)) return 2;
    if (MeterMachine_cycle_with_inputs(&m, NULL, 0, &fractional)) return 3;
    if (MeterMachine_vars(&m)->level != 11 || MeterMachine_vars(&m)->reads != 1) return 4;
    if (MeterMachine_last_inputs(&m)->sample != 11.0 || MeterMachine_last_cycle_was_delta(&m)) return 5;
    puts(MeterMachine_last_error(&m));
    if (!MeterMachine_cycle_with_inputs(&m, NULL, 0, &ok)) return 6;
    return MeterMachine_vars(&m)->reads == 2 ? 0 : 7;
}
"""
    binary = build_consumer(output, program, ("PYFCSTM_GENERATED_STATIC_DIAGNOSTICS",))
    assert subprocess.check_output([str(binary)], text=True).strip() == (
        "Variable 'level' is int type, cannot assign float -0.125; "
        "non-integer float from operation block writeback"
    )


@pytest.mark.unittest
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
@pytest.mark.parametrize("subtract", [False, True], ids=["offset", "difference"])
def test_ordered_thresholds_keep_wide_bounds_and_padded_rows(
    tmp_path, compact, subtract
):
    upper = "signal - shift <= %d" if subtract else "signal <= %d + shift"
    lower = "quality - minimum >= %d" if subtract else "quality >= minimum + %d"
    rows = "\n".join(
        "Apply -> Apply : if [%s && %s] "
        "effect { speed = %d; accepted = accepted + 1; }"
        % (upper % (70003 + 4 * k), lower % (90016 - k), 40000 + 3 * k)
        for k in range(17)
    )
    source = (
        """
        input int signal;
        input int quality;
        param int minimum = 2;
        param int shift = 7;
        output int speed = 0;
        def int accepted = 0;
        state Derate {
            [*] -> Apply;
            state Apply;
            %s
        }
    """
        % rows
    )
    output, _ = render_machine(tmp_path, "c", source, compact_storage=compact)
    program = r"""
#include "machine.h"
#include <stdint.h>
static DerateMachine m;
int main(void) {
    DerateMachineInputs input = {0, 0};
    int i, k;
    long speed = 0, accepted = 0;
    if (!DerateMachine_init(&m) || !DerateMachine_cycle_with_inputs(&m, NULL, 0, &input)) return 1;
    for (i = 0; i < 900; ++i) {
        input.signal = 70004L + (i % 36) * 2 + (i / 36) % 2;
        input.quality = 89998L + i / 36;
        if (i == 0) { input.signal = INT64_MIN; input.quality = INT64_MAX; }
        if (i == 1) { input.signal = INT64_MAX; input.quality = INT64_MAX; }
        if (i == 2) { input.signal = INT64_MIN; input.quality = INT64_MIN; }
        /* Independent linear scan, including the no-match case. */
        for (k = 0; k < 17; ++k) {
            if (input.signal <= 70010L + 4 * k && input.quality >= 90018L - k) {
                speed = 40000L + 3 * k;
                ++accepted;
                break;
            }
        }
        if (!DerateMachine_cycle_with_inputs(&m, NULL, 0, &input)) return 2;
        if (DerateMachine_vars(&m)->speed != speed || DerateMachine_vars(&m)->accepted != accepted) return 3;
    }
    return speed == 40048L && accepted == 747 ? 0 : 4;
}
"""
    binary = build_consumer(output, program)
    subprocess.run([str(binary)], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
def test_smaller_arena_preserves_capacity_error_and_committed_variables(
    tmp_path, target
):
    source = """
        def int value = 7;
        state Gate {
            [*] -> Test effect { value = 10; }
            pseudo state Test;
            Test -> Run;
            state Run;
        }
    """
    output, _ = render_machine(tmp_path, target, source)
    step = (
        "GateMachine_cycle(&m)"
        if target == "c_poll"
        else "GateMachine_cycle(&m, NULL, 0)"
    )
    program = (
        r"""
#include "machine.h"
#include <stdio.h>
static GateMachine m;
int main(void) {
    int i;
    if (!GateMachine_init(&m)) return 1;
    for (i = 0; i < 2; ++i) {
        if (%s) return 2;
        if (GateMachine_vars(&m)->value != 7) return 3;
        puts(GateMachine_last_error(&m));
    }
    return 0;
}
"""
        % step
    )
    binary = build_consumer(output, program, ("GATE_MACHINE_ARENA_CAPACITY=1",))
    errors = subprocess.check_output([str(binary)], text=True).splitlines()
    assert len(errors) == 2 and errors[0] == errors[1]
    assert "GATE_MACHINE_ARENA_CAPACITY" in errors[0]


_BATCH = """
    input int permit;
    output int count = 0;
    state Batch {
        [*] -> Run;
        state Run {
            region A { [*] -> Work; state Work; Work -> [*] effect { count = count + 1; } }
            region B { [*] -> Work; state Work; Work -> [*] effect { count = count + 1; } }
            region C { [*] -> Work; state Work; Work -> [*] effect { count = count + 1; } }
            region D {
                [*] -> Work;
                state Work { exit { staged = count + 10; count = staged; } }
                state Retry;
                Work -> [*] effect { doubled = count * 2; count = doubled; }
                Work -> Retry : if [count == 3] effect { count = count + 100; }
                Retry -> [*];
            }
        }
        state Done { enter { count = count + 1; } }
        Run -> Done : if [permit > 0];
    }
"""


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_rejected_last_exit_rolls_back_only_persistent_fields(
    tmp_path, target, compact
):
    output, _ = render_machine(tmp_path, target, _BATCH, compact_storage=compact)
    program = r"""
#include "machine.h"
static BatchMachine m;
static int step(int permit, int count) {
    BatchMachineInputs input;
    input.permit = permit;
#ifdef POLLING
    if (!BatchMachine_cycle_with_inputs(&m, &input)) return 0;
#else
    if (!BatchMachine_cycle_with_inputs(&m, NULL, 0, &input)) return 0;
#endif
    return BatchMachine_vars(&m)->count == count && !BatchMachine_last_cycle_was_delta(&m);
}
int main(void) {
    if (!BatchMachine_init(&m) || !step(0, 0)) return 1;
    /* A, B and C commit. D's provisional exit cannot complete its owner. */
    if (!step(0, 113)) return 2;
    if (!step(1, 114)) return 3;
    return 0;
}
"""
    binary = build_consumer(output, program, ("POLLING",) if target == "c_poll" else ())
    subprocess.run([str(binary)], check=True)


_DIVISOR = """
    input int divider;
    def int value = 0;
    state Meter {
        [*] -> Run;
        state Run {
            region Writer {
                [*] -> Active;
                state Active { during { value = value + 1; } }
            }
            region Reader {
                [*] -> Active;
                state Active { during { value = value % divider; } }
            }
        }
    }
"""


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_late_modulo_failure_restores_value_and_guards_error_observer(
    tmp_path, target, compact
):
    output, _ = render_machine(tmp_path, target, _DIVISOR, compact_storage=compact)
    cycle = (
        "MeterMachine_cycle_with_inputs(&m, &input)"
        if target == "c_poll"
        else "MeterMachine_cycle_with_inputs(&m, NULL, 0, &input)"
    )
    program = (
        r"""
#include "machine.h"
#include <string.h>
static MeterMachine m;
static int step(int divider) {
    MeterMachineInputs input;
    input.divider = divider;
    return %s;
}
int main(void) {
    if (!MeterMachine_init(&m) || !step(1)) return 1;
    if (step(0) || !strstr(MeterMachine_last_error(&m), "by zero")) return 2;
    if (MeterMachine_vars(&m)->value != 0 || MeterMachine_last_inputs(&m)->divider != 1) return 3;
    return step(2) && MeterMachine_vars(&m)->value == 1 ? 0 : 4;
}
"""
        % cycle
    )
    binary = build_consumer(
        output, program, header_probes=("PYFCSTM_EXPRESSION_ERROR",)
    )
    subprocess.run([str(binary)], check=True)
    check_header(output, 0, allowed=not compact)


def _router_with_history(observed):
    history = "\n".join("def int history%d = %d;" % (i, i + 10) for i in range(24))
    return (
        history
        + """
        input int sample;
        def int level = 5;
        state Router {
            [*] -> Idle;
            state Idle;
            pseudo state Probe {
                enter {
                    adjusted = level + 1;
                    if [sample >= history0] {
                        level = adjusted + sample;
                    } else {
                        level = adjusted;
                    }
                }
                %s
            }
            pseudo state Check;
            state Live;
            Idle -> Probe effect { level = level + history2; }
            Probe -> Check : if [level > history10] effect { history4 = level; }
            Check -> Live : if [sample > history1];
            Idle -> Idle effect { level = level + 1; }
        }
    """
        % ("enter abstract Observe;" if observed else "")
    )


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
@pytest.mark.parametrize("observed", [False, True], ids=["unobserved", "with_hook"])
def test_single_route_commits_only_the_accepted_writes_and_hooks(
    tmp_path, target, compact, observed
):
    output, _ = render_machine(
        tmp_path, target, _router_with_history(observed), compact_storage=compact
    )
    program = r"""
#include "machine.h"
static RouterMachine m;
#ifdef OBSERVED
static int calls;
static void record(RouterMachine *owner, const RouterMachineExecutionContext *ctx, void *data) {
    (void)owner;
    (void)data;
    ++calls;
    if (ctx->vars->level != 32 || ctx->vars->history4 != 14 || ctx->vars->history7 != 17) calls = -10;
}
static const RouterMachineHooks hooks = {record};
#endif
static int step(int value, int level, int history) {
    RouterMachineInputs input;
    input.sample = value;
#ifdef POLLING
    if (!RouterMachine_cycle_with_inputs(&m, &input)) return 0;
#else
    if (!RouterMachine_cycle_with_inputs(&m, NULL, 0, &input)) return 0;
#endif
    return RouterMachine_vars(&m)->level == level && RouterMachine_vars(&m)->history4 == history
        && RouterMachine_vars(&m)->history7 == 17 && !RouterMachine_last_cycle_was_delta(&m);
}
int main(void) {
    if (!RouterMachine_init(&m)) return 1;
#ifdef OBSERVED
    RouterMachine_set_hooks(&m, &hooks, NULL);
#endif
    if (!step(0, 5, 14)) return 2;
    if (!step(0, 6, 14)) return 3;  /* rejected before the write */
    if (!step(10, 7, 14)) return 4; /* rejected after the write */
#ifdef OBSERVED
    if (calls) return 5;
#endif
    if (!step(12, 32, 32)) return 6;
#ifdef OBSERVED
    if (calls != 1) return 7;
#endif
    return 0;
}
"""
    definitions = ("POLLING",) if target == "c_poll" else ()
    if observed:
        definitions += ("OBSERVED",)
    binary = build_consumer(output, program, definitions)
    subprocess.run([str(binary)], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "cpp"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_guard_table_accepts_packets_of_declared_but_unused_events(
    tmp_path, target, compact
):
    choices = "\n".join(
        "Idle -> Idle : if [sample == %d] effect { selected = %d; }" % (i, i + 1)
        for i in range(16)
    )
    source = (
        """
        input int sample;
        output int selected = 0;
        state Sensor {
            event Left;
            event Right;
            [*] -> Idle;
            state Idle;
            %s
        }
    """
        % choices
    )
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
#include <string.h>
static SensorMachine m;
int main(void) {
    const SensorMachineEventId packet[] = {
        SENSOR_MACHINE_EVENT_SENSOR_LEFT, SENSOR_MACHINE_EVENT_SENSOR_RIGHT,
        SENSOR_MACHINE_EVENT_SENSOR_LEFT, SENSOR_MACHINE_INVALID_EVENT_ID
    };
    SensorMachineInputs input = {2};
    if (!SensorMachine_init(&m)) return 1;
    if (!SensorMachine_cycle_with_inputs(&m, packet, 2, &input)) return 2;
    if (!SensorMachine_cycle_with_inputs(&m, packet, 3, &input)) return 3;
    if (SensorMachine_vars(&m)->selected != 3) return 4;
    input.sample = 13;
    if (SensorMachine_cycle_with_inputs(&m, packet, 4, &input)) return 5;
    if (!strstr(SensorMachine_last_error(&m), "Invalid event id")) return 6;
    if (SensorMachine_cycle_with_inputs(&m, NULL, 1, &input)) return 7;
    if (SensorMachine_last_inputs(&m)->sample != 2 || SensorMachine_vars(&m)->selected != 3) return 8;
    if (!SensorMachine_cycle_with_inputs(&m, packet, 2, &input)) return 9;
    return SensorMachine_vars(&m)->selected == 14 ? 0 : 10;
}
"""
    binary = build_consumer(output, program)
    subprocess.run([str(binary)], check=True)


def _bank_selector(overlap):
    """Route a circular counter through an ordered set of guarded bank entries."""
    banks = []
    for i in range(8):
        initial = "[*] -> Ready : if [channel % 11 == selected];"
        if overlap:
            initial = f"""
                [*] -> Ready : if [channel % 11 == selected && permit > 0];
                [*] -> Ready : if [{i + 1} == channel % 11 && permit > 1];
            """
        banks.append(f"""
            state Bank{i} {{
                enter {{ entries = entries + 1; }}
                {initial}
                state Ready;
            }}
            Idle -> Bank{i} effect {{ selected = {i}; }}
        """)
    return """
        input int channel;
        input int permit;
        def int selected = 31;
        def int entries = 0;
        state Port {
            [*] -> Idle;
            state Idle;
            %s
        }
    """ % "\n".join(banks)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll", "python"])
@pytest.mark.parametrize("overlap", [False, True], ids=["single", "overlap"])
def test_composite_entries_keep_priority_and_undo_rejected_writes(
    tmp_path, target, overlap
):
    options = {} if target == "python" else {"compact_storage": target == "c_poll"}
    output, _ = render_machine(tmp_path, target, _bank_selector(overlap), **options)
    samples = [(channel, permit) for channel in range(-11, 11) for permit in range(3)]
    expected = []
    for channel, permit in samples:
        # A failed inner entry must leave the original state and variables intact.
        for bank in range(8):
            if (channel % 11 == bank and (not overlap or permit)) or (
                overlap and channel % 11 == bank + 1 and permit > 1
            ):
                expected.append((bank, 1))
                break
        else:
            expected.append((31, 0))
    if target == "python":
        cls = runpy.run_path(str(output / "machine.py"))["PortMachine"]
        actual = []
        for channel, permit in samples:
            machine = cls()
            for _ in range(2):
                machine.cycle(inputs={"channel": channel, "permit": permit})
            actual.append((machine.vars["selected"], machine.vars["entries"]))
    else:
        program = r"""
#include "machine.h"
#include <stdio.h>
static PortMachine m;
int main(void) {
    PortMachineInputs input;
    int i;
    for (input.channel = -11; input.channel < 11; ++input.channel) {
        for (input.permit = 0; input.permit < 3; ++input.permit) {
            if (!PortMachine_init(&m)) return 1;
            for (i = 0; i < 2; ++i) {
#ifdef POLLING
                if (!PortMachine_cycle_with_inputs(&m, &input)) return 2;
#else
                if (!PortMachine_cycle_with_inputs(&m, NULL, 0, &input)) return 2;
#endif
            }
            printf("%d %d\n", (int)PortMachine_vars(&m)->selected, (int)PortMachine_vars(&m)->entries);
        }
    }
    return 0;
}
"""
        binary = build_consumer(
            output, program, ("POLLING",) if target == "c_poll" else ()
        )
        lines = subprocess.check_output([str(binary)], text=True).splitlines()
        actual = [tuple(map(int, line.split())) for line in lines]
    assert actual == expected


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_float_defaults_and_restart_checks_follow_declaration_order(
    tmp_path, target, compact
):
    # Distinct calibrations and a repeated default flank a different field
    # type. Presence flags and values have different offsets in their structs.
    gains = "\n".join(f"def float gain{i} = {(i + 1) * 0.25};" for i in range(9))
    zeros = "\n".join(f"def float zero{i} = 1.5;" for i in range(9))
    source = f"""
        {gains}
        def int channel = 4;
        {zeros}
        state Sensor {{ [*] -> Run; state Run; }}
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
#include <math.h>
#include <string.h>
static SensorMachine m;
int main(void) {
    SensorMachineInitOptions options;
    SensorMachineVars vars;
    SensorMachineConfiguration saved;
    memset(&options, 0, sizeof(options));
    options.vars_present.gain5 = options.vars_present.zero7 = 1;
    options.vars.gain5 = -87.5;
    options.vars.zero7 = 6.5;
    if (!SensorMachine_init_with_options(&m, &options)) return 1;
    vars = *SensorMachine_vars(&m);
    if (vars.gain5 != -87.5 || vars.gain8 != 2.25 || vars.channel != 4) return 2;
    if (vars.zero7 != 6.5 || vars.zero8 != 1.5) return 3;
    if (!SensorMachine_get_configuration(&m, &saved)) return 4;
    vars.zero7 = INFINITY;
    vars.gain5 = NAN;
    if (SensorMachine_hot_start_at(&m, &saved, &vars)) return 5;
    if (!strstr(SensorMachine_last_error(&m), "gain5")) return 6;
    vars.gain5 = 42.0;
    if (SensorMachine_hot_start(&m, saved.at, &vars)) return 7;
    if (!strstr(SensorMachine_last_error(&m), "zero7")) return 8;
    if (SensorMachine_vars(&m)->gain5 != -87.5) return 9;
    vars.zero7 = 7.25;
    if (!SensorMachine_hot_start_at(&m, &saved, &vars)) return 10;
    return SensorMachine_vars(&m)->gain5 == 42.0 ? 0 : 11;
}
"""
    subprocess.run([str(build_consumer(output, program))], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("ports", [16, 17])
def test_wide_event_packet_validates_the_tail_before_committing(tmp_path, ports):
    # A valid highest-priority event does not excuse an invalid trailing id.
    # Cover both a power-of-two event count and the next larger count.
    rows = "\n".join(
        f"event Port{i:02}; Wait -> Wait : /Port{i:02} effect {{ selected = {i}; }}"
        for i in range(ports)
    )
    source = f"""
        output int selected = -1;
        state Bus {{ [*] -> Wait; state Wait; {rows} }}
    """
    output, _ = render_machine(tmp_path, "c", source, compact_storage=True)
    program = r"""
#include "machine.h"
#include <string.h>
static BusMachine m;
int main(void) {
    BusMachineEventId packet[] = {8, 9, 7, 10, 6, 15, 4, 4, 0};
    if (!BusMachine_init(&m) || !BusMachine_cycle(&m, NULL, 0)) return 1;
    if (!BusMachine_cycle(&m, packet, 8) || BusMachine_vars(&m)->selected != 4) return 2;
    packet[7] = BUS_MACHINE_EVENT_COUNT;
    if (BusMachine_cycle(&m, packet, 9) || BusMachine_vars(&m)->selected != 4) return 3;
    packet[7] = 0;
    packet[8] = BUS_MACHINE_INVALID_EVENT_ID;
    if (BusMachine_cycle(&m, packet, 9) || BusMachine_vars(&m)->selected != 4) return 4;
    if (!strstr(BusMachine_last_error(&m), "Invalid event id: -1")) return 5;
    packet[8] = 3;
    if (!BusMachine_cycle(&m, packet, 9) || BusMachine_vars(&m)->selected != 0) return 6;
    return 0;
}
"""
    subprocess.run([str(build_consumer(output, program))], check=True)


def _check_channel_counters(tmp_path, target, compact, effects):
    totals = {"local_row": 0, "alarms": 0}
    expected = ["0 0"]
    rows = []
    for address, (field, increment) in enumerate(effects):
        rows.append(
            f"Wait -> Wait : if [address == {address}] effect {{ "
            f"{field} = {field} + {increment}; }}"
        )
        totals[field] += increment
        expected.append(f"{totals['local_row']} {totals['alarms']}")
    expected.append(expected[-1])
    transitions = "\n".join(rows)
    source = f"""
        input int address;
        output int local_row = 0;
        output int alarms = 0;
        state Table {{ [*] -> Wait; state Wait; {transitions} }}
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
#include <stdio.h>
static TableMachine m;
int main(void) {
    TableMachineInputs input;
    int address;
    if (!TableMachine_init(&m)) return 1;
    for (address = -1; address <= 24; ++address) {
        input.address = address;
#ifdef POLLING
        if (!TableMachine_cycle_with_inputs(&m, &input)) return 2;
#else
        if (!TableMachine_cycle_with_inputs(&m, NULL, 0, &input)) return 2;
#endif
        printf("%d %d\n", (int)TableMachine_vars(&m)->local_row,
               (int)TableMachine_vars(&m)->alarms);
    }
    return 0;
}
"""
    binary = build_consumer(output, program, ("POLLING",) if target == "c_poll" else ())
    assert subprocess.check_output([str(binary)], text=True).splitlines() == expected


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_equal_channel_effects_can_update_a_field_named_local_row(
    tmp_path, target, compact
):
    # The selection depends on the address, but the update uses no row index.
    _check_channel_counters(tmp_path, target, compact, [("local_row", 1)] * 24)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
@pytest.mark.parametrize("varying", ["neither", "alarms", "local_row"])
def test_interleaved_channel_groups_use_only_the_indexes_they_need(
    tmp_path, target, compact, varying
):
    # Alarm channels have a fixed stride. Only the other channels need a
    # rank lookup, and only when their increments depend on the address.
    effects = []
    for address in range(24):
        field = "alarms" if address % 3 == 0 else "local_row"
        effects.append((field, address + 1 if varying == field else 1))
    _check_channel_counters(tmp_path, target, compact, effects)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_hot_pseudo_runs_during_and_rechecks_before_publishing(
    tmp_path, target, compact
):
    source = """
        param int limit = 4;
        def int x = 0;
        state Root {
            [*] -> Ready;
            pseudo state Gate { during { x = x + 1; } }
            state Ready;
            Gate -> Ready : if [x >= limit];
        }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"

static RootMachine m;
int main(void) {
    RootMachineVars vars = {0};
    RootMachineParameters params = {1};
    RootMachineConfiguration start, after;
    int complete;
    if (!RootMachine_init(&m)) return 1;
    for (complete = 0; complete < 2; ++complete) {
        if (!complete) {
            if (!RootMachine_hot_start_with_parameters(&m, ROOT_MACHINE_STATE_ROOT_GATE,
                                                        &vars, &params)) return 2;
            if (!RootMachine_get_configuration(&m, &start)) return 3;
        } else if (!RootMachine_hot_start_at_with_parameters(&m, &start, &vars, &params)) {
            return 4;
        }
        if (!RootMachine_cycle(&m%s) || RootMachine_last_cycle_was_delta(&m)) return 5;
        if (RootMachine_vars(&m)->x != 1) return 6;
        if (!RootMachine_get_configuration(&m, &after)) return 7;
        if (after.at != ROOT_MACHINE_STATE_ROOT_READY) return 8;
    }
    return 0;
}
""" % ("" if target.endswith("poll") else ", NULL, 0u")
    subprocess.check_call([str(build_consumer(output, program))])

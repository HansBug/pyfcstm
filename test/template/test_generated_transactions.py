"""Rollback and retry across public, separately compiled native entry points."""

import subprocess

import pytest

from test.testings.template_options import build_consumer, render_machine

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
def test_ordered_thresholds_keep_wide_bounds_and_padded_rows(tmp_path, compact):
    rows = "\n".join(
        "Apply -> Apply : if [signal <= %d + shift && quality >= minimum + %d] "
        "effect { speed = %d; accepted = accepted + 1; }"
        % (70003 + 4 * k, 90016 - k, 40000 + 3 * k)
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

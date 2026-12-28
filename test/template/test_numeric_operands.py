"""Selected operand types and precision in generated native expressions."""

import shutil
import subprocess
import sys

import pytest

from test.testings.template_options import build_consumer, render_machine


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_single_stack_domain_checks_compile_with_optimized_ubsan(
    tmp_path, target, compact
):
    gcc = shutil.which("gcc")
    if sys.platform != "linux" or gcc is None:
        pytest.skip("This optimized instrumentation check requires GCC on Linux")
    source = """
        def float r = 0.0;
        state Root {
            state A { during { r = log(0); } }
            [*] -> A;
        }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    # GCC performs the bounds analysis after inlining. A syntax-only check
    # misses it. Compile an object without requiring a sanitizer runtime.
    subprocess.run(
        [
            gcc,
            "-std=c99",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-pedantic-errors",
            "-fno-strict-aliasing",
            "-fsanitize=undefined",
            "-c",
            "machine.c",
        ],
        cwd=str(output),
        check=True,
    )


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_numeric_choice_checks_the_same_divisor_it_uses(tmp_path, target, compact):
    source = """
        input int sample;
        input int exponent;
        input int base;
        input float fallback;
        output int bits = 0;
        state Compare {
            [*] -> Run;
            state Run { during {
                bits = 0;
                if [sample ** exponent > fallback] { bits = bits + 1; }
                if [abs(-((exponent >= 0) ? sample : fallback)) * 1 > fallback] {
                    bits = bits + 2;
                }
                if [11 % (((exponent >= 0) ? sample : fallback) - base) == 0] {
                    bits = bits + 4;
                }
                if [((exponent != 0) ? sample : (1 / exponent)) > fallback] {
                    bits = bits + 8;
                }
            } }
        }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
#include <stdio.h>
static CompareMachine m;
static int step(CompareMachineInt sample, int exponent) {
    CompareMachineInputs input;
    input.base = ((CompareMachineInt)1 << 53);
    input.sample = sample;
    input.exponent = exponent;
    input.fallback = 9007199254740992.0;
#ifdef POLLING
    return CompareMachine_cycle_with_inputs(&m, &input);
#else
    return CompareMachine_cycle_with_inputs(&m, NULL, 0, &input);
#endif
}
int main(void) {
    CompareMachineInt edge = (CompareMachineInt)1 << 53;
    if (!CompareMachine_init(&m)) return 1;
    if (!step(edge + 1, 1) || CompareMachine_vars(&m)->bits != 15) return 2;
    if (step(edge, 1)) return 3;
    puts(CompareMachine_last_error(&m));
    if (CompareMachine_last_inputs(&m)->sample != edge + 1 || CompareMachine_vars(&m)->bits != 15) return 4;
    if (step(edge + 1, 0)) return 5;
    puts(CompareMachine_last_error(&m));
    if (step(edge + 1, -1)) return 6;
    puts(CompareMachine_last_error(&m));
    if (!step(edge + 2, 1) || CompareMachine_vars(&m)->bits != 11) return 7;
    return 0;
}
"""
    binary = build_consumer(output, program, ("POLLING",) if target == "c_poll" else ())
    errors = subprocess.check_output([str(binary)], text=True).splitlines()
    # The wording for a zero remainder divisor depends on the numeric type
    # and the Python version used to generate the diagnostic.
    with pytest.raises(ZeroDivisionError) as integer_modulo:
        _ = 11 % 0
    with pytest.raises(ZeroDivisionError) as division:
        _ = 1 / 0
    with pytest.raises(ZeroDivisionError) as float_modulo:
        _ = 11 % 0.0
    assert [message.rsplit(": ", 1)[-1] for message in errors] == [
        str(error.value) for error in (integer_modulo, division, float_modulo)
    ]


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_comparison_preserves_selected_integer_until_conversion(
    tmp_path, target, compact
):
    source = """
        input int sample;
        input int exponent;
        input int base;
        input float fallback;
        output int bits = 0;
        state Convert {
            [*] -> Run;
            state Run { during {
                bits = 0;
                if [floor((sample > 0) ? sample : fallback) == sample] { bits = bits + 1; }
                if [ceil((sample > 0) ? sample : fallback) == sample] { bits = bits + 2; }
                if [round((sample > 0) ? sample : fallback) == sample] { bits = bits + 4; }
                if [trunc((sample > 0) ? sample : fallback) == sample] { bits = bits + 8; }
                if [sign(((sample > 0) ? sample : fallback) - base) == 1] { bits = bits + 16; }
                if [2 ** exponent > 0] { bits = bits + 32; }
                if [1 / (((sample > 0) ? sample : fallback) - base) > 0] { bits = bits + 64; }
            } }
        }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
static ConvertMachine m;
static int step(ConvertMachineInt sample, int exponent, double fallback) {
    ConvertMachineInputs input;
    input.base = ((ConvertMachineInt)1 << 53);
    input.sample = sample;
    input.exponent = exponent;
    input.fallback = fallback;
#ifdef POLLING
    return ConvertMachine_cycle_with_inputs(&m, &input);
#else
    return ConvertMachine_cycle_with_inputs(&m, NULL, 0, &input);
#endif
}
int main(void) {
    ConvertMachineInt edge = (ConvertMachineInt)1 << 53;
    ConvertMachineInt limit = ((edge - 1) * 1024) + 1023;
    if (!ConvertMachine_init(&m)) return 1;
    if (!step(edge + 1, 63, 1.5) || ConvertMachine_vars(&m)->bits != 127) return 2;
    if (!step(limit, 64, 1.5) || ConvertMachine_vars(&m)->bits != 127) return 3;
    if (!step(0, -1, 0.5) || ConvertMachine_vars(&m)->bits != 45) return 4;
    if (step(edge, 1, 1.5)) return 5;
    if (ConvertMachine_last_inputs(&m)->sample != 0 || ConvertMachine_vars(&m)->bits != 45) return 6;
    return 0;
}
"""
    binary = build_consumer(output, program, ("POLLING",) if target == "c_poll" else ())
    subprocess.run([str(binary)], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_numeric_local_keeps_its_value_across_branch_and_writeback(
    tmp_path, target, compact
):
    source = """
        input int sample;
        input int exponent;
        input float threshold;
        output int stored = 0;
        output int greater = 0;
        state Capture {
            [*] -> Run;
            state Run { during {
                reading = sample;
                low = reading & 1;
                if [exponent < 0] { reading = threshold; }
                saved = reading;
                reading = sample ** exponent;
                greater = 0;
                if [saved > threshold] { greater = greater + 1; }
                if [reading > threshold] { greater = greater + 2; }
                if [low == 1] { greater = greater + 4; }
                stored = saved;
            } }
        }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
static CaptureMachine m;
static int step(CaptureMachineInt sample, int exponent, double threshold) {
    CaptureMachineInputs input;
    input.sample = sample;
    input.exponent = exponent;
    input.threshold = threshold;
#ifdef POLLING
    return CaptureMachine_cycle_with_inputs(&m, &input);
#else
    return CaptureMachine_cycle_with_inputs(&m, NULL, 0, &input);
#endif
}
int main(void) {
    CaptureMachineInt x = ((CaptureMachineInt)1 << 53) + 1;
    CaptureMachineInt limit = (x - 2) * 1024 + 1023;
    if (!CaptureMachine_init(&m)) return 1;
    if (!step(x, 1, 9007199254740992.0)) return 2;
    if (CaptureMachine_vars(&m)->greater != 7 || CaptureMachine_vars(&m)->stored != x) return 3;
    if (!step(limit, 1, 0.5) || CaptureMachine_vars(&m)->stored != limit) return 4;
    if (!step(x, -1, 3.0) || CaptureMachine_vars(&m)->stored != 3) return 5;
    if (CaptureMachine_vars(&m)->greater != 4) return 6;
    if (step(x, -1, 1.25)) return 7;
    if (CaptureMachine_vars(&m)->stored != 3 || CaptureMachine_last_inputs(&m)->threshold != 3.0) return 8;
    return 0;
}
"""
    binary = build_consumer(output, program, ("POLLING",) if target == "c_poll" else ())
    subprocess.run([str(binary)], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_integer_operation_checks_the_selected_local_type(tmp_path, target, compact):
    source = """
        input int sample;
        input int pick;
        input float fallback;
        output int result = 0;
        state Flags {
            [*] -> Run;
            state Run { during {
                saved = sample;
                if [pick == 2] { saved = fallback; }
                mask = (pick == 1) ? fallback : 3;
                result = 0;
                if [(saved & mask) > 0.5] { result = 1; }
            } }
        }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
#include <string.h>
static FlagsMachine m;
static int step(int pick) {
    FlagsMachineInputs in;
    in.sample = ((FlagsMachineInt)1 << 53) + 1;
    in.pick = pick;
    in.fallback = 2.0;
#ifdef POLLING
    return FlagsMachine_cycle_with_inputs(&m, &in);
#else
    return FlagsMachine_cycle_with_inputs(&m, NULL, 0, &in);
#endif
}
int main(void) {
    if (!FlagsMachine_init(&m)) return 1;
    if (!step(0) || FlagsMachine_vars(&m)->result != 1) return 2;
    if (step(1) || !strstr(FlagsMachine_last_error(&m), "'int' and 'float'")) return 3;
    if (step(2) || !strstr(FlagsMachine_last_error(&m), "'float' and 'int'")) return 4;
    if (FlagsMachine_vars(&m)->result != 1 || FlagsMachine_last_inputs(&m)->pick != 0) return 5;
    return 0;
}
"""
    binary = build_consumer(output, program, ("POLLING",) if target == "c_poll" else ())
    subprocess.run([str(binary)], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_constant_integer_power_initializer_keeps_low_bit(tmp_path, target, compact):
    source = """
        output int result = 9007199254740993 ** (2 - 1);
        state Reading { [*] -> Run; state Run; }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
static ReadingMachine m;
int main(void) {
    if (!ReadingMachine_init(&m)) return 1;
    if (ReadingMachine_vars(&m)->result != ((ReadingMachineInt)1 << 53) + 1) return 2;
    return 0;
}
"""
    binary = build_consumer(output, program)
    subprocess.run([str(binary)], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_integer_shift_uses_runtime_type_before_testing_count(
    tmp_path, target, compact
):
    source = """
        input int count;
        input int sample;
        input float fallback;
        output int result = 0;
        state Shift {
            [*] -> Run;
            state Run { during {
                width = (count == -2) ? fallback : count;
                if [sample == 0] { result = sample << width; }
                else { result = sample >> width; }
            } }
        }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
#include <string.h>
static ShiftMachine m;
static int step(int sample, int count) {
    ShiftMachineInputs in;
    in.count = count;
    in.sample = sample;
    in.fallback = -1.0;
#ifdef POLLING
    return ShiftMachine_cycle_with_inputs(&m, &in);
#else
    return ShiftMachine_cycle_with_inputs(&m, NULL, 0, &in);
#endif
}
int main(void) {
    if (!ShiftMachine_init(&m)) return 1;
    if (!step(-7, 1) || ShiftMachine_vars(&m)->result != -4) return 2;
    if (!step(0, 80) || ShiftMachine_vars(&m)->result != 0) return 3;
    if (!step(-7, 80) || ShiftMachine_vars(&m)->result != -1) return 4;
    if (step(1, -1) || !strstr(ShiftMachine_last_error(&m), "negative shift count")) return 5;
    if (step(1, -2) || !strstr(ShiftMachine_last_error(&m), "'int' and 'float'")) return 6;
    if (ShiftMachine_vars(&m)->result != -1 || ShiftMachine_last_inputs(&m)->count != 80) return 7;
    return 0;
}
"""
    binary = build_consumer(output, program, ("POLLING",) if target == "c_poll" else ())
    subprocess.run([str(binary)], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_unselected_invalid_integer_operand_keeps_valid_assignment(
    tmp_path, target, compact
):
    source = """
        input int pick;
        input int sample;
        input float fallback;
        output int result = 0;
        state Select {
            [*] -> Run;
            state Run { during {
                saved = (pick > 0) ? (fallback & 3) : sample;
                result = saved;
                if [pick < 0] {
                    voltage = fallback;
                    invalid = voltage & 3;
                    result = invalid;
                }
            } }
        }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
#include <string.h>
static SelectMachine m;
static int step(int pick, int sample) {
    SelectMachineInputs in;
    in.pick = pick;
    in.sample = sample;
    in.fallback = 5.0;
#ifdef POLLING
    return SelectMachine_cycle_with_inputs(&m, &in);
#else
    return SelectMachine_cycle_with_inputs(&m, NULL, 0, &in);
#endif
}
int main(void) {
    if (!SelectMachine_init(&m)) return 1;
    if (!step(0, 11) || SelectMachine_vars(&m)->result != 11) return 2;
    if (step(1, 22) || !strstr(SelectMachine_last_error(&m), "'float' and 'int'")) return 3;
    if (SelectMachine_vars(&m)->result != 11 || SelectMachine_last_inputs(&m)->pick != 0) return 4;
    if (!step(0, 33) || SelectMachine_vars(&m)->result != 33) return 5;
    if (step(-1, 44) || !strstr(SelectMachine_last_error(&m), "'float' and 'int'")) return 6;
    if (SelectMachine_vars(&m)->result != 33 || SelectMachine_last_inputs(&m)->pick != 0) return 7;
    return 0;
}
"""
    binary = build_consumer(output, program, ("POLLING",) if target == "c_poll" else ())
    subprocess.run([str(binary)], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_integer_shift_keeps_full_width_and_sign(tmp_path, target, compact):
    source = """
        input int sample;
        input int width;
        output int high = 0;
        output int scaled = 0;
        output int down = 0;
        state Scale {
            [*] -> Run;
            state Run { during {
                high = (width < 63) ? (1 << width) : 0;
                scaled = (sample < 0) ? (sample << 1) : (0 << width);
                down = sample >> width;
            } }
        }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
#include <string.h>
static ScaleMachine m;
static int step(ScaleMachineInt sample, int width) {
    ScaleMachineInputs in;
    in.sample = sample;
    in.width = width;
#ifdef POLLING
    return ScaleMachine_cycle_with_inputs(&m, &in);
#else
    return ScaleMachine_cycle_with_inputs(&m, NULL, 0, &in);
#endif
}
int main(void) {
    ScaleMachineInt edge = (ScaleMachineInt)1 << 40;
    if (!ScaleMachine_init(&m)) return 1;
    if (!step(-7, 40) || ScaleMachine_vars(&m)->high != edge) return 2;
    if (ScaleMachine_vars(&m)->scaled != -14 || ScaleMachine_vars(&m)->down != -1) return 3;
    if (!step(edge, 80) || ScaleMachine_vars(&m)->down != 0) return 4;
    if (ScaleMachine_vars(&m)->scaled != 0 || ScaleMachine_vars(&m)->high != 0) return 5;
    if (!step(-edge, 80) || ScaleMachine_vars(&m)->down != -1) return 6;
    if (step(1, -1) || !strstr(ScaleMachine_last_error(&m), "negative shift count")) return 7;
    if (ScaleMachine_vars(&m)->scaled != -2 * edge || ScaleMachine_last_inputs(&m)->width != 80) return 8;
    return 0;
}
"""
    binary = build_consumer(output, program, ("POLLING",) if target == "c_poll" else ())
    subprocess.run([str(binary)], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_integer_operands_are_wide_before_the_comparison(tmp_path, target, compact):
    source = """
        input int sample;
        output int total = 50000 * 50000;
        output int bits = 0;
        state Gauge {
            [*] -> On;
            state On { during {
                bits = 0;
                if [((sample > 0) ? 50000 : 100000) * 50000 > 2499999999.5] { bits = bits + 1; }
                if [2147483647 + 1 == 2147483648.0] { bits = bits + 2; }
                if [sign(sample) * 2147483647 * 2 == 4294967294.0] { bits = bits + 4; }
                if [-9223372036854775808 == -9223372036854775808.0] { bits = bits + 8; }
                if [-0x80000000 < -2147483647.0] { bits = bits + 16; }
                if [(0 - 2147483647) - 2 < -2147483648.0] { bits = bits + 32; }
            } }
        }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
static GaugeMachine m;
static int step(int sample) {
    GaugeMachineInputs in;
    in.sample = sample;
#ifdef POLLING
    return GaugeMachine_cycle_with_inputs(&m, &in);
#else
    return GaugeMachine_cycle_with_inputs(&m, NULL, 0, &in);
#endif
}
int main(void) {
    if (!GaugeMachine_init(&m)) return 1;
    if (GaugeMachine_vars(&m)->total != (GaugeMachineInt)50000 * 50000) return 2;
    if (!step(1) || GaugeMachine_vars(&m)->bits != 63) return 3;
    if (!step(-1) || GaugeMachine_vars(&m)->bits != 59) return 4;
    return 0;
}
"""
    binary = build_consumer(output, program, ("POLLING",) if target == "c_poll" else ())
    subprocess.run([str(binary)], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_negating_a_mask_uses_the_machine_integer_width(tmp_path, target, compact):
    source = """
        input int sample;
        output int magnitude = -(0x7fffffff ^ -1);
        output int matched = 0;
        state Sensor {
            [*] -> On;
            state On { during {
                magnitude = -(((sample > 0) ? 0x7fffffff : 0x3fffffff) ^ -1);
                if [-((-2147483647) & -8) > 2147483647.5] { matched = matched + 1; }
            } }
        }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
static SensorMachine m;
static int step(int sample) {
    SensorMachineInputs in;
    in.sample = sample;
#ifdef POLLING
    return SensorMachine_cycle_with_inputs(&m, &in);
#else
    return SensorMachine_cycle_with_inputs(&m, NULL, 0, &in);
#endif
}
int main(void) {
    const SensorMachineInt high = (SensorMachineInt)2147483647 + 1;
    if (!SensorMachine_init(&m) || SensorMachine_vars(&m)->magnitude != high) return 1;
    if (!step(1) || SensorMachine_vars(&m)->magnitude != high) return 2;
    if (!step(-1) || SensorMachine_vars(&m)->magnitude != high / 2) return 3;
    if (SensorMachine_vars(&m)->matched != 2) return 4;
    return 0;
}
"""
    binary = build_consumer(output, program, ("POLLING",) if target == "c_poll" else ())
    subprocess.run([str(binary)], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_no_heap_integer_absolute_value_stays_exact(tmp_path, target, compact):
    source = """
        input int sample;
        output int magnitude = abs(-7);
        output int above = 0;
        state Meter {
            [*] -> On;
            state On { during {
                magnitude = abs(sample);
                if [abs(sample) > 9007199254740992.0] { above = above + 1; }
            } }
        }
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
static MeterMachine m;
static int step(MeterMachineInt sample) {
    MeterMachineInputs in;
    in.sample = sample;
#ifdef POLLING
    return MeterMachine_cycle_with_inputs(&m, &in);
#else
    return MeterMachine_cycle_with_inputs(&m, NULL, 0, &in);
#endif
}
int main(void) {
    const MeterMachineInt threshold = (MeterMachineInt)1 << 53;
    if (!MeterMachine_init(&m) || MeterMachine_vars(&m)->magnitude != 7) return 1;
    if (!step(-threshold - 1) || MeterMachine_vars(&m)->magnitude != threshold + 1) return 2;
    if (!step(threshold) || MeterMachine_vars(&m)->magnitude != threshold) return 3;
    if (!step(0) || MeterMachine_vars(&m)->magnitude != 0) return 4;
    if (MeterMachine_vars(&m)->above != 1) return 5;
    return 0;
}
"""
    binary = build_consumer(output, program, ("POLLING",) if target == "c_poll" else ())
    subprocess.run([str(binary)], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
def test_numeric_helpers_needed_only_by_parameter_defaults(tmp_path, target, compact):
    source = """
        param int gain = abs(-7);
        param int mask = 3 << 5;
        param int channel = 29 >> 2;
        state Controller;
    """
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
static ControllerMachine m;
int main(void) {
    if (!ControllerMachine_init(&m)) return 1;
    if (ControllerMachine_get_param_gain(&m) != 7) return 2;
    if (ControllerMachine_get_param_mask(&m) != 96) return 3;
    if (ControllerMachine_get_param_channel(&m) != 7) return 4;
    return 0;
}
"""
    binary = build_consumer(output, program)
    subprocess.run([str(binary)], check=True)


@pytest.mark.unittest
@pytest.mark.parametrize("target", ["c", "c_poll"])
@pytest.mark.parametrize("compact", [False, True], ids=["ordinary", "compact"])
@pytest.mark.parametrize("static", [False, True], ids=["stdio", "static"])
def test_parameter_default_error_keeps_its_value_and_full_context(
    tmp_path, target, compact, static
):
    # The name occurs twice in the message. Account for both copies when
    # sizing the compact buffer, even if no state action can report a float.
    name = "secondary_zone_discharge_temperature_alarm_reset_threshold"
    source = f"param int {name} = 1.5; state Controller;"
    output, _ = render_machine(tmp_path, target, source, compact_storage=compact)
    program = r"""
#include "machine.h"
#include <stdio.h>
static ControllerMachine m;
int main(void) {
    if (ControllerMachine_init(&m)) return 1;
    puts(ControllerMachine_last_error(&m));
    return 0;
}
"""
    definitions = ("PYFCSTM_GENERATED_STATIC_DIAGNOSTICS",) if static else ()
    binary = build_consumer(output, program, definitions)
    message = subprocess.check_output([str(binary)], text=True).strip()
    assert message == (
        f"Variable '{name}' is int type, cannot assign float 1.5; "
        f"non-integer float from variable '{name}' initializer"
    )

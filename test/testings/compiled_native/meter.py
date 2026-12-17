"""One meter layout for allocation probes and interruption tests."""

from pyfcstm.model import load_state_machine_from_text

METER_START = (None, (None, None), (None,))
METER_ROW = ((2, 3.0), ())


def load_meter(calculations=0):
    """Scale work per tick without changing input, variable, event or parameter slots."""
    extra = "reading = atan(reading + numerator);\n" * calculations
    return load_state_machine_from_text("""
        input int denominator;
        input float numerator;
        param int gain = 2;
        output float reading = 0.0;
        control int samples = 0;
        state Meter {
            [*] -> A;
            state A {
                during {
                    reading = gain * numerator / denominator;
                    %s
                    samples = samples + 1;
                }
            }
            A -> A :: Pulse;
        }
    """ % extra)

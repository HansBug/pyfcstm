"""Retain the selected numeric type until a native comparison consumes it.

C's conditional operator applies the usual arithmetic conversions before its
result reaches the comparison. Two struct-valued arms avoid that conversion
while keeping the inactive arm unevaluated. Ordinary scalar comparisons do
not need any of these declarations.
"""

_NUMBER = """/* A conditional can select an exact integer or a floating value. */
typedef struct {
    int integral;
    PYFCSTM_GENERATED_INT64 integer;
    double real;
} @T@Number;

static PYFCSTM_GENERATED_UNUSED @T@Number @P@number_int(PYFCSTM_GENERATED_INT64 x)
{
    @T@Number value = {1, x, 0.0};
    return value;
}

static PYFCSTM_GENERATED_UNUSED @T@Number @P@number_float(double x)
{
    @T@Number value = {0, 0, x};
    return value;
}

static PYFCSTM_GENERATED_UNUSED double @P@as_double(@T@Number x)
{
    return x.integral ? (double)x.integer : x.real;
}

static PYFCSTM_GENERATED_UNUSED double @P@compare_numbers(@T@Number x, @T@Number y)
{
    if (x.integral && y.integral) {
        return (x.integer > y.integer) - (x.integer < y.integer);
    }
    if (x.integral) return @P@compare_i64_f64(x.integer, y.real);
    if (y.integral) return -@P@compare_i64_f64(y.integer, x.real);
    /* Infinities of the same sign compare equal. Preserve unordered NaNs. */
    return x.real == y.real ? 0.0 : x.real - y.real;
}
"""

_BINARY = """
static PYFCSTM_GENERATED_UNUSED @T@Number @P@number_@NAME@(@T@Number x, @T@Number y)
{
    if (x.integral && y.integral) {
        return @P@number_int(@INTEGER@);
    }
    return @P@number_float(@REAL@);
}
"""

_ROUND = """
static PYFCSTM_GENERATED_UNUSED PYFCSTM_GENERATED_INT64 @P@number_@NAME@(@T@Number x)
{
    return x.integral ? x.integer : (PYFCSTM_GENERATED_INT64)@VALUE@;
}
"""

_POWER = """
static PYFCSTM_GENERATED_UNUSED @T@Number @P@number_power(@T@Number x, @T@Number y)
{
    if (x.integral && y.integral && y.integer >= 0) {
        PYFCSTM_GENERATED_UINT64 n = (PYFCSTM_GENERATED_UINT64)y.integer;
        int negative = x.integer < 0 && (n & 1u) != 0;
        PYFCSTM_GENERATED_UINT64 limit = ((PYFCSTM_GENERATED_UINT64)1 << 63) - !negative;
        PYFCSTM_GENERATED_UINT64 factor = (PYFCSTM_GENERATED_UINT64)x.integer;
        PYFCSTM_GENERATED_UINT64 product = 1u;
        if (x.integer < 0) factor = 0u - factor;
        /* Retain the original floating power outside the signed integer range.
           A wrapped product could change even the sign of a comparison. */
        while (n) {
            if (n & 1u) {
                if (factor && product > limit / factor) break;
                product *= factor;
            }
            n >>= 1;
            if (!n) break;
            if (factor && factor > limit / factor) break;
            factor *= factor;
        }
        if (!n) {
            if (negative) return @P@number_int(-(PYFCSTM_GENERATED_INT64)(product - 1u) - 1);
            return @P@number_int((PYFCSTM_GENERATED_INT64)product);
        }
    }
    return @P@number_float(pow(@P@as_double(x), @P@as_double(y)));
}
"""

_INTEGER_ABSOLUTE = """
/* No-heap builds omit <stdlib.h>. Keep the argument at machine width and
   negate in unsigned arithmetic to avoid signed overflow at INT64_MIN. */
static PYFCSTM_GENERATED_UNUSED PYFCSTM_GENERATED_INT64 @P@abs_i64(PYFCSTM_GENERATED_INT64 x)
{
    if (x >= 0) return x;
    return (PYFCSTM_GENERATED_INT64)(0u - (PYFCSTM_GENERATED_UINT64)x);
}
"""

_ABSOLUTE = """
static PYFCSTM_GENERATED_UNUSED @T@Number @P@number_abs(@T@Number x)
{
    if (!x.integral) return @P@number_float(fabs(x.real));
    return @P@number_int(@P@abs_i64(x.integer));
}
"""

_SHIFT_LEFT = """
static PYFCSTM_GENERATED_UNUSED PYFCSTM_GENERATED_INT64 @P@shift_left(
    PYFCSTM_GENERATED_INT64 value, PYFCSTM_GENERATED_INT64 count)
{
    PYFCSTM_GENERATED_UINT64 bits;
    if ((PYFCSTM_GENERATED_UINT64)count >= 64u) return 0;
    bits = (PYFCSTM_GENERATED_UINT64)value << count;
    if (bits >> 63) return -1 - (PYFCSTM_GENERATED_INT64)~bits;
    return (PYFCSTM_GENERATED_INT64)bits;
}
"""

_SHIFT_RIGHT = """
static PYFCSTM_GENERATED_UNUSED PYFCSTM_GENERATED_INT64 @P@shift_right(
    PYFCSTM_GENERATED_INT64 value, PYFCSTM_GENERATED_INT64 count)
{
    if ((PYFCSTM_GENERATED_UINT64)count >= 64u) return value < 0 ? -1 : 0;
    if (value >= 0) return value >> count;
    return -1 - ((-1 - value) >> count);
}
"""


def numeric_helpers(layout, sections):
    """Emit only the local numeric operations referenced by the selected bodies."""
    from pyfcstm.render.c_kernel import _fill
    from pyfcstm.render.c_runtime import _integral_value_text

    def called(name):
        symbol = layout.fill("@P@" + name + "(")
        return any(symbol in text for text in sections)

    parts = []
    if called("abs_i64") or called("number_abs"):
        parts.append(_INTEGER_ABSOLUTE)
    if called("shift_left"):
        parts.append(_SHIFT_LEFT)
    if called("shift_right"):
        parts.append(_SHIFT_RIGHT)
    if not any(layout.fill("@P@number_") in text for text in sections):
        return layout.fill("".join(parts))
    parts.append(_NUMBER)
    if called("number_abs"):
        parts.append(_ABSOLUTE)
    if called("number_power"):
        parts.append(_POWER)
    for name in ("ceil", "floor", "round", "trunc"):
        if called("number_" + name):
            parts.append(
                _fill(
                    _ROUND,
                    {"NAME": name, "VALUE": _integral_value_text(name, "x.real")},
                )
            )
    for name, op in (
        ("add", "+"),
        ("subtract", "-"),
        ("multiply", "*"),
        ("mod", "%"),
    ):
        if not called("number_" + name):
            continue
        if op == "%":
            integer = "@P@floormod_i64(x.integer, y.integer)"
            real = "@P@floormod_f64(@P@as_double(x), @P@as_double(y))"
        else:
            integer = (
                "(PYFCSTM_GENERATED_INT64)((PYFCSTM_GENERATED_UINT64)x.integer "
                + op
                + " (PYFCSTM_GENERATED_UINT64)y.integer)"
            )
            real = "@P@as_double(x) " + op + " @P@as_double(y)"
        parts.append(
            _fill(
                _BINARY,
                {"NAME": name, "INTEGER": integer, "REAL": real},
            )
        )
    return layout.fill("".join(parts))

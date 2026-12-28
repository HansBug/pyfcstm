"""Emit the bounded diagnostic writer alongside the native kernel."""

_WRITER = r"""/* Only for format strings emitted by this generator. Fixed storage, no stdio. */
static void @PREFIX@write_diagnostic(char *dest, size_t size, const char *fmt, va_list args)
{
    size_t used = 0;
    if (size == 0u) return;
    while (*fmt && used < size - 1u) {
        char number[32];
        const char *value;
        if (*fmt != '%') {
            dest[used++] = *fmt++;
            continue;
        }
        ++fmt;
        if (*fmt == 's') {
            value = va_arg(args, const char *);
            if (!value) value = "(null)";
        } else if (*fmt == 'd') {
            int x = va_arg(args, int);
            unsigned magnitude = x < 0 ? 0u - (unsigned)x : (unsigned)x;
            char *cursor = number + sizeof(number);
            *--cursor = '\0';
            do {
                *--cursor = (char)('0' + magnitude % 10u);
                magnitude /= 10u;
            } while (magnitude && cursor > number + 1);
            if (x < 0) *--cursor = '-';
            value = cursor;
        } else if (*fmt == '%') {
            value = "%";
@FLOAT_CASE@        } else {
            /* Do not read an unknown variadic type or terminate the device. */
            const char *unsupported = "Unsupported diagnostic format";
            used = 0;
            while (*unsupported && used < size - 1u) dest[used++] = *unsupported++;
            break;
        }
        ++fmt;
        while (*value && used < size - 1u) dest[used++] = *value++;
    }
    dest[used] = '\0';
}
"""

_BINARY64 = r"""/* Fixed-size %.15g diagnostics for IEEE-754 binary64 under round-to-nearest-even.
 * Scaling by 2 or 5 produces the exact finite decimal expansion. 88 base-1e9
 * limbs hold 792 digits, more than ceil(log10((2^53 - 1) * 5^1074)). */
#include <stdint.h>
#include <string.h>
#include <float.h>
#if FLT_RADIX != 2 || DBL_MANT_DIG != 53 || DBL_MAX_EXP != 1024 || DBL_MIN_EXP != -1021
#error Requires IEEE-754 binary64
#endif
typedef char @PREFIX@requires_binary64[(sizeof(double) == sizeof(uint64_t)) ? 1 : -1];
static void @PREFIX@format_g15(char *out, double v) {
    uint64_t bits;
    uint32_t limb[88];
    int i, exponent, negative, shift, top = 0, count = 0, power, decimal = 0, tail = 0;
    char digits[16];
    memcpy(&bits, &v, sizeof(bits));
    negative = (int)(bits >> 63);
    exponent = (int)((bits >> 52) & 2047u);
    bits &= (UINT64_C(1) << 52) - 1u;
    if (negative) *out++ = '-';
    if (exponent == 2047) { memcpy(out, bits ? "nan" : "inf", 4u); return; }
    if (exponent == 0 && bits == 0) { memcpy(out, "0", 2u); return; }
    if (exponent) bits |= UINT64_C(1) << 52;
    shift = (exponent ? exponent : 1) - 1075;
    while (shift < 0 && !(bits & 1u)) { bits >>= 1; ++shift; }
    if (shift < 0) decimal = shift;
    while (bits) { limb[top++] = (uint32_t)(bits % 1000000000u); bits /= 1000000000u; }
    while (shift) {
        uint32_t factor = 1u;
        uint64_t carry = 0u;
        if (shift > 0) {
            int k = shift > 29 ? 29 : shift;
            factor <<= k;
            shift -= k;
        } else {
            while (shift && factor <= 100000000u) { factor *= 5u; ++shift; }
        }
        for (i = 0; i < top; ++i) {
            carry += (uint64_t)limb[i] * factor;
            limb[i] = (uint32_t)(carry % 1000000000u);
            carry /= 1000000000u;
        }
        if (carry) limb[top++] = (uint32_t)carry;
    }
    while (top) {
        uint32_t x = limb[--top];
        uint32_t divisor;
        for (divisor = 100000000u; divisor; divisor /= 10u) {
            int digit = (int)(x / divisor);
            x %= divisor;
            if (!count && !digit) continue;
            if (count < 16) digits[count] = (char)('0' + digit);
            else if (digit) tail = 1;
            ++count;
        }
    }
    power = count + decimal - 1;
    if (count > 15) {
        if (digits[15] > '5' || (digits[15] == '5' && (tail || ((digits[14]-'0') & 1)))) {
            i = 14;
            while (i >= 0 && digits[i] == '9') digits[i--] = '0';
            if (i >= 0) ++digits[i];
            else { digits[0]='1'; ++power; }
        }
        count = 15;
    }
    while (count > 1 && digits[count-1] == '0') --count;
    if (power < -4 || power >= 15) {
        *out++ = digits[0];
        if (count > 1) *out++ = '.';
        for (i=1; i<count; ++i) *out++ = digits[i];
        *out++ = 'e'; *out++ = power < 0 ? '-' : '+';
        if (power < 0) power = -power;
        if (power >= 100) *out++ = (char)('0' + power / 100);
        *out++ = (char)('0' + power / 10 % 10);
        *out++ = (char)('0' + power % 10);
    } else if (power < 0) {
        *out++ = '0'; *out++ = '.';
        for (i=-1; i>power; --i) *out++='0';
        for (i=0; i<count; ++i) *out++=digits[i];
    } else {
        for (i=0; i<=power; ++i) *out++= i<count ? digits[i] : '0';
        if (i < count) *out++='.';
        for (;i<count;++i) *out++=digits[i];
    }
    *out = '\0';
}
"""

_FLOAT_CASE = r"""        } else if (*fmt == '.' && strncmp(fmt, ".15g", 4u) == 0) {
            @PREFIX@format_g15(number, va_arg(args, double));
            value = number;
            fmt += 3;
"""


def static_diagnostics(plan):
    """Select the decimal converter only when a diagnostic can print a double."""
    floating = any(
        "%.15g" in section
        for section in (
            plan.tables,
            plan.reset,
            plan.reset_parameters,
            plan.engine,
            plan.default_engine,
            plan.bridge,
            plan.modulo,
            plan.events,
            plan.init_check,
            plan.hot_check,
        )
    )
    prefix = "_" + plan.layout.cls + "_"
    writer = _WRITER.replace("@FLOAT_CASE@", _FLOAT_CASE if floating else "")
    return ((_BINARY64 if floating else "") + writer).replace("@PREFIX@", prefix)

// ScorePacket arithmetic, bit-exact with cursed_words_solver/engine/packet.py.
//
// A Packet is a finite int64 or +-inf.  Python finite values are unbounded ints that
// are clamped to +-inf by add/sub/mul only (packet._clamp); raw ints produced elsewhere
// (word-bonus values, hook addends, money) are carried here as checked int64 and the
// caller signals FALLBACK on overflow (spec scoring_frame.md C3), never saturates.
//
// Float rules (spec C1, C11): every np.float32(<python int>) is (float)(double)x, the
// scale product is computed in double, rounding is banker's (nearbyint, FE_TONEAREST).
// Build with /fp:precise (MSVC) or -ffp-contract=off (gcc/clang), never fast-math.
#pragma once

#include <cmath>
#include <cstdint>

#if defined(_MSC_VER) && !defined(__clang__)
#include <intrin.h>
#endif

namespace cws {

struct Packet {
    int64_t v;   // finite value (0 when inf != 0)
    int8_t inf;  // 0 finite, +1 = +inf, -1 = -inf
};

static constexpr int64_t I64_MAX = INT64_MAX;
static constexpr int64_t I64_MIN = INT64_MIN;

inline Packet fin(int64_t v) { return Packet{v, 0}; }
inline Packet pinf(int s) { return Packet{0, (int8_t)(s < 0 ? -1 : 1)}; }

// --- checked int64 primitives (true = overflow) ------------------------------------
inline bool add_ovf(int64_t a, int64_t b, int64_t* r) {
#if defined(__GNUC__) || defined(__clang__)
    return __builtin_add_overflow(a, b, r);
#else
    uint64_t u = (uint64_t)a + (uint64_t)b;
    *r = (int64_t)u;
    return ((a ^ *r) & (b ^ *r)) < 0;
#endif
}
inline bool sub_ovf(int64_t a, int64_t b, int64_t* r) {
#if defined(__GNUC__) || defined(__clang__)
    return __builtin_sub_overflow(a, b, r);
#else
    uint64_t u = (uint64_t)a - (uint64_t)b;
    *r = (int64_t)u;
    return ((a ^ b) & (a ^ *r)) < 0;
#endif
}
inline bool mul_ovf(int64_t a, int64_t b, int64_t* r) {
#if defined(__GNUC__) || defined(__clang__)
    return __builtin_mul_overflow(a, b, r);
#else
    int64_t hi;
    int64_t lo = _mul128(a, b, &hi);
    *r = lo;
    return hi != (lo >> 63);
#endif
}

// --- packet ops (packet.py:32-94) --------------------------------------------------
inline Packet p_add(Packet a, Packet b) {
    if (a.inf || b.inf) {
        if (a.inf && b.inf && (a.inf > 0) != (b.inf > 0)) return fin(0);
        return a.inf ? a : b;
    }
    int64_t r;
    if (add_ovf(a.v, b.v, &r)) return pinf(a.v < 0 ? -1 : 1);
    return fin(r);
}

inline Packet p_sub(Packet a, Packet b) {
    if (a.inf || b.inf) {
        if (a.inf && b.inf && (a.inf > 0) == (b.inf > 0)) return fin(0);
        if (a.inf) return a;
        return pinf(b.inf > 0 ? -1 : 1);
    }
    int64_t r;
    if (sub_ovf(a.v, b.v, &r)) return pinf(a.v >= 0 ? 1 : -1);
    return fin(r);
}

inline Packet p_mul(Packet a, Packet b) {
    if (a.inf && b.inf) return pinf((a.inf > 0) == (b.inf > 0) ? 1 : -1);
    if (a.inf || b.inf) {
        int64_t f = a.inf ? b.v : a.v;
        int8_t s = a.inf ? a.inf : b.inf;
        if (f == 0) return fin(0);
        bool neg = (s < 0) ^ (f < 0);
        return pinf(neg ? -1 : 1);
    }
    int64_t r;
    if (mul_ovf(a.v, b.v, &r)) return pinf(((a.v < 0) ^ (b.v < 0)) ? -1 : 1);
    return fin(r);
}

// div: *zero set when Python would raise ZeroDivisionError (finite b == 0).
inline Packet p_div(Packet a, Packet b, bool* zero) {
    if (!b.inf && b.v == 0) {
        *zero = true;
        return fin(0);
    }
    if (a.inf) {
        bool bneg = b.inf ? (b.inf < 0) : (b.v < 0);
        return pinf(((a.inf < 0) ^ bneg) ? -1 : 1);
    }
    if (b.inf) return fin(0);
    if (a.v == I64_MIN && b.v == -1) return pinf(1);
    return fin(a.v / b.v);  // C++ truncates toward zero == Python abs // abs with sign
}

// np.float32(<python int>): int -> double -> float (double rounding, spec C1).
inline float f32_of_int(int64_t x) { return (float)(double)x; }

// scale(a, f): ok=false when the unclamped Python int leaves int64 (spec R3).
inline Packet p_scale(Packet a, float f, bool* ok) {
    if (a.inf) return a;
    double p = (double)f32_of_int(a.v) * (double)f;
    double r = std::nearbyint(p);
    if (!(r < 9223372036854775808.0) || r < -9223372036854775808.0) {
        *ok = false;
        return fin(0);
    }
    return fin((int64_t)r);
}

// P.round_to_int(float32 value): ok=false on non-finite (Python raises) or out of int64.
inline int64_t round_to_int_f32(float x, bool* ok) {
    if (!std::isfinite(x)) {
        *ok = false;
        return 0;
    }
    double r = std::nearbyint((double)x);
    if (!(r < 9223372036854775808.0) || r < -9223372036854775808.0) {
        *ok = false;
        return 0;
    }
    return (int64_t)r;
}

// items._c_int: low 32 bits sign-extended, 0 for inf.
inline int64_t c_int(Packet a) {
    if (a.inf) return 0;
    return (int64_t)(int32_t)(uint32_t)(uint64_t)a.v;
}

}  // namespace cws

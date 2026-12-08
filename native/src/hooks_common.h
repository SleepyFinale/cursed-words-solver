// Shared helpers for item hooks (spec item_hooks.md sections 1.4-1.7, 5).
//
// Rules every hook follows:
//  * Read tiles through c.t[i] (path order); never touch c.path beyond c.n.
//  * Write ts only via tadd / tmul / tscale, the word bonus only via wb_mult / wb_add
//    (last writer in a step wins, like items._mult / _add).
//  * Integer arithmetic that Python does unbounded goes through ck_add / ck_mul / ck_neg
//    (FALLBACK on int64 overflow, spec C3).  Float32 math: one `float` op per np op.
//  * Only classes in calc._STATEFUL may write ItemState, and only their own (it is a
//    per-call copy; other items' ItemState points at the plan's compiled values, and
//    the test-only check mode, cws_native.set_state_check, flags any write to it).
//  * plan.unpacked items are P.unpacked records (original, uncloned instances): read
//    them with c.state_of(r) or P.items[r].init, never assume they are slot records.
//  * Anything a hook cannot reproduce exactly: c.fail(S_HOOK) and return.
#pragma once

#include <cmath>
#include <cstdint>

#include "hooks.h"
#include "packet.h"
#include "plan.h"

namespace cws {

// ---- tile predicates (model.py) ----------------------------------------------------
// Tile.IsTileType: purple counts as red and blue (Handbag extra types are DLC-only).
inline bool is_type(const Tile& t, uint8_t tt) {
    if (t.tile_type == TT_PURPLE && (tt == TT_RED || tt == TT_BLUE)) return true;
    return t.tile_type == tt;
}
inline bool is_number(const Tile& t) { return t.glyph == GL_NUMBER || t.glyph == GL_FRACTION; }
inline bool is_blank(const Tile& t) { return t.glyph == GL_BLANK; }
inline bool is_chess(const Tile& t) { return t.glyph == GL_CHESS; }
inline bool srep_is(const Tile& t, uint32_t flag) { return (t.srep_flags & flag) != 0; }
// float(t.fraction_float()) as np.float32: (double)a/(double)b (0 when b == 0), then f32.
inline double fraction_double(const Tile& t) {
    if (!t.has_frac) return 0.0;  // fraction None -> (0, 1) -> 0.0
    if (t.frac_b == 0) return 0.0;
    return (double)t.frac_a / (double)t.frac_b;
}

// ---- item accessors ----------------------------------------------------------------
inline int64_t var(const ItemState& s, int i = 0) { return i < s.nvar ? s.var[i] : 0; }
inline int64_t level(const ItemState& s, int i = 0) { return i < s.nlev ? s.level[i] : 1; }
inline uint8_t colour0(const ItemRec& r, uint8_t dflt) { return r.ncol > 0 ? r.col[0] : dflt; }
inline bool has_state(const ItemState& s, int slot) { return (s.has >> slot) & 1u; }
inline int64_t state_or(const ItemState& s, int slot, int64_t dflt) {
    return has_state(s, slot) ? s.s[slot] : dflt;
}
inline void set_state(ItemState& s, int slot, int64_t v) {
    s.s[slot] = v;
    s.has |= (1u << slot);
}

// ---- previous words -----------------------------------------------------------------
// ctx.last_prev_word() (state.py:154): the last prev_words entry with skipped == False.
inline const PrevWord* last_prev_word(const Plan& P) {
    return P.last_prev >= 0 ? &P.prev_words[(size_t)P.last_prev] : nullptr;
}

// ---- checked raw-int arithmetic (FALLBACK instead of a Python big int) --------------
inline int64_t ck_add(Call& c, int64_t a, int64_t b) {
    int64_t r;
    if (add_ovf(a, b, &r)) {
        c.fail(S_OVERFLOW);
        return 0;
    }
    return r;
}
inline int64_t ck_sub(Call& c, int64_t a, int64_t b) {
    int64_t r;
    if (sub_ovf(a, b, &r)) {
        c.fail(S_OVERFLOW);
        return 0;
    }
    return r;
}
inline int64_t ck_mul(Call& c, int64_t a, int64_t b) {
    int64_t r;
    if (mul_ovf(a, b, &r)) {
        c.fail(S_OVERFLOW);
        return 0;
    }
    return r;
}
inline int64_t ck_neg(Call& c, int64_t a) { return ck_sub(c, 0, a); }

// ---- step writes (items._tadd / _tmul / _mult / _add) -------------------------------
inline void tadd(Call& c, int i, int64_t a) { c.ts[i] = p_add(c.ts[i], fin(a)); }
inline void tmul(Call& c, int i, int64_t f) { c.ts[i] = p_mul(c.ts[i], fin(f)); }
inline void tscale(Call& c, int i, float f) {
    bool ok = true;
    Packet r = p_scale(c.ts[i], f, &ok);
    if (!ok) {
        c.fail(S_SCALE_RANGE);
        return;
    }
    c.ts[i] = r;
}
inline void wb_mult(Call& c, int64_t pct) {
    c.has_wb = true;
    c.wb_mult = true;
    c.wb_val = pct;
}
inline void wb_add(Call& c, int64_t v) {
    c.has_wb = true;
    c.wb_mult = false;
    c.wb_val = v;
}
inline void cons_add(Call& c, int64_t k) {  // consumables = min(10, consumables + k)
    int64_t v = ck_add(c, c.cons, k);
    c.cons = v < 10 ? v : 10;
}
inline void money_add(Call& c, int64_t k) { c.money = ck_add(c, c.money, k); }

// Step boundaries (only ApplyHook implementations need these; the frame opens and
// closes the tile+word and submission steps itself).
inline void open_step(Call& c) {
    c.has_wb = false;
    c.wb_mult = false;
    c.wb_val = 0;
}
inline void close_step(Call& c) {
    if (c.has_wb) c.wbs->push_back(WB{fin(c.wb_val), c.wb_mult});
    c.has_wb = false;
}

// ---- selections / curse types -------------------------------------------------------
inline bool is_take(const Call& c, int i) {
    return c.method[i] == M_TAKE || c.method[i] == M_EN_PASSANT;
}
// _selection_curse_types as a bitmask: base | Wobbly if vl or sel.wobbly.
inline uint16_t curse_mask(const Call& c, int i) {
    const Tile& t = *c.t[i];
    return (uint16_t)(t.curse_base | ((t.vl || c.wobbly[i]) ? CU_WOBBLY : 0));
}
inline bool cursed(const Call& c, int i) { return c.t[i]->cursed != 0; }  // ctx.cursed[i]

inline int popcount32(uint32_t x) {
    int n = 0;
    while (x) {
        x &= x - 1;
        ++n;
    }
    return n;
}

// _distinct_colours: raw tile_type set without normal, as a bitmask over TileType.
inline uint32_t distinct_colours_mask(const Call& c) {
    uint32_t m = 0;
    for (int i = 0; i < c.n; ++i)
        if (c.t[i]->tile_type != TT_NORMAL) m |= 1u << (c.t[i]->tile_type & 31);
    return m;
}

// ---- grid ---------------------------------------------------------------------------
// GridUtility.GetTilesAdjacentToCoordinates (EGrid.adjacent): 8-neighbourhood without
// void tiles, deduplicated; with wrap, column width-1 / 0 at dy -1..1 without the void
// filter.  Writes grid idx into out (capacity >= 11); returns the count.
inline int adjacent(const Plan& P, const Tile& t, bool wrap, int32_t* out) {
    int k = 0;
    auto seen = [&](int32_t idx) {
        for (int j = 0; j < k; ++j)
            if (out[j] == idx) return true;
        return false;
    };
    for (int dx = -1; dx <= 1; ++dx)
        for (int dy = -1; dy <= 1; ++dy) {
            if (dx == 0 && dy == 0) continue;
            int32_t a = P.at((int64_t)t.x + dx, (int64_t)t.y + dy);
            if (a >= 0 && !P.tiles[a].in_void && !seen(a)) out[k++] = a;
        }
    if (wrap) {
        int64_t wx = 0;
        bool any = false;
        if (t.x == 0) {
            wx = P.width - 1;
            any = true;
        } else if (t.x == P.width - 1) {
            wx = 0;
            any = true;
        }
        if (any) {
            for (int dy = -1; dy <= 1; ++dy) {
                int32_t a = P.at(wx, (int64_t)t.y + dy);
                if (a >= 0 && !seen(a)) out[k++] = a;
            }
        }
    }
    return k;
}
// GridUtility.AreAdjacentTiles (never wraps).
inline bool are_adjacent(const Tile& a, const Tile& b) {
    int64_t dx = (int64_t)a.x - b.x, dy = (int64_t)a.y - b.y;
    if (dx >= -1 && dx <= 1 && dy >= -1 && dy <= 1) return !(dx == 0 && dy == 0);
    return false;
}

}  // namespace cws

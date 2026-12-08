// Batch 6: poker word hooks and Scissors (B6): Giraffe, Peacock, Pear, PeasOfAPod, Kadomatsu, Hanafuda, LasVegas, Scissors (ApplyHook).
//
// Spec: native/spec/item_hooks.md sections 2.2, 2.3, 3 and 5 (B6).  The poker predicates
// come unchanged from poker.h.  Every raw-int product / sum goes through ck_* (FALLBACK on
// int64 overflow, never saturate).
#include "hooks.h"
#include "hooks_common.h"
#include "poker.h"

namespace cws {
namespace {

inline int martini_req(const Call& c) { return (c.P->flags & PF_MARTINI_ALL) ? 3 : 5; }

// items.py:824 (Slide): get_straight(tiles, 3 if ctx.martini else 5) -> add(var()).
// ctx.martini is plan.martini_all on the fast path (no scattered-martini test here).
void giraffe(const ItemRec&, ItemState& s, Call& c) {
    if (get_straight(c, martini_req(c))) wb_add(c, var(s));
}

// items.py:1077: flush of 3 if martini_all or a "martini" scattered tile on the path, else 5.
void peacock(const ItemRec&, ItemState& s, Call& c) {
    int req = ((c.P->flags & PF_MARTINI_ALL) || c.path_martini) ? 3 : 5;
    if (get_flush(c, req)) wb_mult(c, ck_mul(c, 100, var(s)));
}

// items.py:1084: pair -> money += var().
void pear(const ItemRec&, ItemState& s, Call& c) {
    if (get_x_of_a_kind(c, 2)) money_add(c, var(s));
}

// items.py:1090: four of a kind -> mult(100 * var()).
void peas(const ItemRec&, ItemState& s, Call& c) {
    if (get_x_of_a_kind(c, 4)) wb_mult(c, ck_mul(c, 100, var(s)));
}

// items.py:916: three of a kind -> add(var()).
void kadomatsu(const ItemRec&, ItemState& s, Call& c) {
    if (get_x_of_a_kind(c, 3)) wb_add(c, var(s));
}

// items.py:851: x = 2/3/4 by level(0); x of a kind -> n = available suited tiles not on
// the path (identity: distinct grid tiles); n > 0 -> add(n * var()).
// extras[0] (encode_b6) = number of grid.available tiles with suit != none.
void hanafuda(const ItemRec& r, ItemState& s, Call& c) {
    int64_t lv = level(s, 0);
    int x = lv == 1 ? 2 : (lv == 2 ? 3 : 4);
    if (!get_x_of_a_kind(c, x)) return;
    if (r.extra_len < 1) {
        c.fail(S_HOOK);
        return;
    }
    int64_t n = c.P->extra(r)[0];
    for (int i = 0; i < c.n; ++i) {
        const Tile& t = *c.t[i];
        if (t.in_void || t.suit == SU_NONE) continue;
        bool dup = false;
        for (int j = 0; j < i; ++j)
            if (c.path[j] == c.path[i]) {
                dup = true;
                break;
            }
        if (!dup) --n;
    }
    if (n > 0) wb_add(c, ck_mul(c, n, var(s)));
}

// items.py:922: jokers J, distinct non-joker suits S; S + J >= min(var(), 4) -> mult(100*var()).
void las_vegas(const ItemRec&, ItemState& s, Call& c) {
    if (c.n <= 0) return;
    int64_t jokers = 0, suits = 0;
    uint64_t seen[4] = {0, 0, 0, 0};
    for (int i = 0; i < c.n; ++i) {
        uint8_t su = c.t[i]->suit;
        if (su == SU_JOKER) {
            ++jokers;
        } else if (su != SU_NONE) {
            uint64_t bit = 1ull << (su & 63);
            if (!(seen[su >> 6] & bit)) {
                seen[su >> 6] |= bit;
                ++suits;
            }
        }
    }
    int64_t v = var(s);
    int64_t need = v < 4 ? v : 4;
    if (suits + jokers >= need) wb_mult(c, ck_mul(c, 100, v));
}

// items.py:1234 scissors_steps: one step per distinct pair with wb mult(var() + 100); no
// pairs: one blank step (no wb).
void scissors(const ItemRec&, ItemState& s, Call& c) {
    int pairs = max_distinct_pairs(c);
    if (pairs <= 0) {
        open_step(c);
        close_step(c);
        return;
    }
    for (int k = 0; k < pairs; ++k) {
        open_step(c);
        int64_t v = ck_add(c, var(s), 100);
        if (c.status) return;
        wb_mult(c, v);
        close_step(c);
    }
}

}  // namespace

void register_batch6() {
    register_hooks("Giraffe", nullptr, giraffe);
    register_hooks("Hanafuda", nullptr, hanafuda);
    register_hooks("Kadomatsu", nullptr, kadomatsu);
    register_hooks("LasVegas", nullptr, las_vegas);
    register_hooks("Peacock", nullptr, peacock);
    register_hooks("Pear", nullptr, pear);
    register_hooks("PeasOfAPod", nullptr, peas);
    register_hooks("Scissors", nullptr, nullptr, nullptr, scissors);
}

}  // namespace cws

// Batch 3: word hooks on curse types / cursed tiles / takes (spec item_hooks.md 2.2, 5):
// JackOLantern, MischievousImp, Postbox, Broom, CreakyChair, CrystalBall, Oden,
// ClapperBoard, SuperEight, Dagger, MovieCamera.  Each function mirrors the items.py body
// cited next to it.
//
// Inputs (Review correction 5): Broom, Oden, CreakyChair and CrystalBall read the
// selection curse mask (curse_mask: base | Wobbly if vl or sel.wobbly); JackOLantern,
// MischievousImp and Postbox read ctx.cursed (cursed()).  The curse-type lists never hold
// duplicates, so set ops on them are bitmask ops and len() is a popcount.
#include "hooks.h"
#include "hooks_common.h"
#include "poker.h"

namespace cws {
namespace {

// model.CHESS_VALUES by piece id (native._PIECES0 order); other piece strings: 0.
inline int64_t chess_value(uint8_t piece) {
    static const int64_t V[7] = {0, 1, 3, 3, 5, 9, 15};  // none pawn knight bishop rook queen king
    return piece < 7 ? V[piece] : 0;
}

inline int n_takes(const Call& c) {
    int k = 0;
    for (int i = 0; i < c.n; ++i)
        if (is_take(c, i)) ++k;
    return k;
}

inline uint32_t curse_union(const Call& c) {
    uint32_t m = 0;
    for (int i = 0; i < c.n; ++i) m |= curse_mask(c, i);
    return m;
}

// items.py:622
void broom(const ItemRec&, ItemState& s, Call& c) {
    if (c.n < 2) return;
    uint16_t first = curse_mask(c, 0), last = curse_mask(c, c.n - 1);
    if (first && last && first != last) wb_mult(c, var(s));
}
// items.py:692
void clapper(const ItemRec&, ItemState& s, Call& c) {
    if (n_takes(c) > 1) wb_mult(c, ck_mul(c, var(s), 100));
}
// items.py:711
void creaky(const ItemRec&, ItemState& s, Call& c) {
    if (popcount32(curse_union(c)) >= 3) wb_mult(c, ck_mul(c, 100, var(s)));
}
// items.py:726  (chosen_curse: curse bitmask from the encoder, 0 = never matches; absent = None)
void crystal_ball(const ItemRec&, ItemState& s, Call& c) {
    if (!has_state(s, ST_chosen_curse)) return;
    int64_t want = s.s[ST_chosen_curse];
    for (int i = 0; i < c.n; ++i)
        if (((int64_t)curse_mask(c, i) & want) != 0) {
            wb_add(c, var(s));
            break;
        }
}
// items.py:737  (method == chess_take only, not en passant)
void dagger(const ItemRec&, ItemState& s, Call& c) {
    int64_t n = 0;
    for (int i = 0; i < c.n; ++i) {
        const Tile& t = *c.t[i];
        if (c.method[i] == M_TAKE && t.glyph == GL_CHESS && t.piece == PC_KING) ++n;
    }
    if (n > 0) wb_add(c, ck_mul(c, var(s), n));
}
// items.py:901
void jack(const ItemRec&, ItemState& s, Call& c) {
    for (int i = 0; i < c.n; ++i)
        if (cursed(c, i)) {
            money_add(c, var(s));
            return;
        }
}
// items.py:995
void imp(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    for (int i = 0; i < c.n; ++i)
        if (!cursed(c, i)) return;
    wb_mult(c, ck_mul(c, 100, var(s)));
}
// items.py:1001  (stateful: bonus accumulates over repeats within one call)
void movie_camera(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    int64_t taken = 0;
    int64_t bonus = state_or(s, ST_bonus, 0);
    const int64_t lim = var(s);
    for (int i = 0; i < c.n; ++i) {
        if (is_take(c, i)) {
            if (taken < lim) bonus = ck_add(c, bonus, chess_value(c.t[i]->piece));
            ++taken;
        }
    }
    if (c.status != S_OK) return;
    set_state(s, ST_bonus, bonus);
    if (bonus != 0) wb_add(c, bonus);
}
// items.py:1038  (k = 0 multiplies by 0)
void oden(const ItemRec&, ItemState&, Call& c) {
    int k = popcount32(curse_union(c));
    if (k != 1) wb_mult(c, (int64_t)100 * k);
}
// items.py:1113
void postbox(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    for (int i = 0; i < c.n; ++i)
        if (cursed(c, i)) return;
    wb_mult(c, ck_mul(c, 100, var(s)));
}
// items.py:1179
void super_eight(const ItemRec&, ItemState& s, Call& c) {
    int64_t n = n_takes(c);
    if (n > 0) wb_add(c, ck_mul(c, var(s, 1), n));
}

}  // namespace

void register_batch3() {
    register_hooks("Broom", nullptr, broom);
    register_hooks("ClapperBoard", nullptr, clapper);
    register_hooks("CreakyChair", nullptr, creaky);
    register_hooks("CrystalBall", nullptr, crystal_ball);
    register_hooks("Dagger", nullptr, dagger);
    register_hooks("JackOLantern", nullptr, jack);
    register_hooks("MischievousImp", nullptr, imp);
    register_hooks("MovieCamera", nullptr, movie_camera);
    register_hooks("Oden", nullptr, oden);
    register_hooks("Postbox", nullptr, postbox);
    register_hooks("SuperEight", nullptr, super_eight);
}

}  // namespace cws

// Batch 2: tile hooks reading the path (spec item_hooks.md 5, B2): Builder, BunchOfGrapes,
// Cocktail, MapleLeaf, MutatingDNA, Telescope, PokerFace, JollyRoger, Kangaroo, Zebra, Sushi,
// Tombstone, ErrorItem (tile + word).  Each function mirrors the items.py body cited next to
// it; encoders are in engine/native_items.py encode_b2.
//
// Identity (`t is ctx.tiles[i]`, Cocktail / MapleLeaf): grid tiles are one object per grid
// index, so identity is equality of c.path entries (a path may repeat an index).
#include "hooks.h"
#include "hooks_common.h"
#include "poker.h"

namespace cws {
namespace {

// items.py:201
void builder(const ItemRec&, ItemState&, Call& c, int i) {
    if (!c.t[i]->was_consumable) return;
    int64_t n = 0;
    for (int j = 0; j < c.n; ++j)
        if (c.t[j]->was_consumable) ++n;
    if (n >= 2) tmul(c, i, n);
}

// items.py:209 (srep equality == srep_id equality)
void bubble_tea(const ItemRec&, ItemState&, Call& c, int i) {
    const int32_t rep = c.t[i]->srep_id;
    int64_t n = 0;
    for (int j = 0; j < c.n; ++j)
        if (c.t[j]->srep_id == rep) ++n;
    if (n >= 2) tmul(c, i, n);
}

// items.py:223: first path tile of the same raw tile_type is tiles[i] (identity)
void cocktail(const ItemRec&, ItemState& s, Call& c, int i) {
    if (var(s) < 1) return;
    const uint8_t colour = c.t[i]->tile_type;
    int first = 0;
    while (c.t[first]->tile_type != colour) ++first;  // terminates at j == i at the latest
    if (c.path[first] == c.path[i]) tmul(c, i, var(s));
}

// items.py:315 / _maple_fast items.py:1356: the first `limit` path positions of colour.
void maple(const ItemRec& r, ItemState& s, Call& c, int i) {
    const int64_t limit = var(s);
    if (limit < 1) return;
    const uint8_t colour = colour0(r, TT_RED);
    int64_t count = 0;
    bool hit = false;
    for (int j = 0; j < c.n; ++j) {
        if (!is_type(*c.t[j], colour)) continue;
        if (c.path[j] == c.path[i]) hit = true;
        ++count;
        if (count >= limit) break;
    }
    if (hit) tmul(c, i, 3);
}

// items.py:343.  dyn layout (encode_b2): per srep id k, dyn[2k] = key present, dyn[2k+1] = count.
void dna(const ItemRec& r, ItemState& s, Call& c, int i) {
    const int64_t k = c.t[i]->srep_id;
    if (k < 0 || 2 * k + 1 >= r.dyn_len) {
        c.fail(S_HOOK);
        return;
    }
    int64_t* d = s.dyn + 2 * k;
    if (d[0]) {
        tadd(c, i, d[1]);
        d[1] = ck_add(c, d[1], 1);
    } else {
        d[0] = 1;
        d[1] = 1;
    }
}

// items.py:436.  extra[0] = the prev-words part of `count` for this item's colour (encoder).
void telescope(const ItemRec& r, ItemState& s, Call& c, int i) {
    const uint8_t colour = colour0(r, TT_RED);
    if (!is_type(*c.t[i], colour)) return;
    if (r.extra_len < 1) {
        c.fail(S_HOOK);
        return;
    }
    int64_t count = 0;
    for (int j = 0; j <= i; ++j)
        if (is_type(*c.t[j], colour)) ++count;
    count = ck_add(c, count, c.P->extra(r)[0]);
    tadd(c, i, ck_mul(c, var(s), count));
}

// items.py:372: reads tiles[0] only; rewrites the same wb for every i.
void poker_face(const ItemRec&, ItemState& s, Call& c, int) {
    const Tile& t = *c.t[0];
    if (t.suit == SU_NONE) return;
    if (t.glyph != GL_LETTER && t.glyph != GL_CHESS && t.glyph != GL_CARD) return;
    bool face = t.suit == SU_JOKER || srep_is(t, SF_JQK);
    if (!face && t.glyph == GL_CHESS && (t.piece == PC_QUEEN || t.piece == PC_KING)) face = true;
    if (face) wb_mult(c, ck_mul(c, var(s), 100));
}

// items.py:287: only the first take on the path
void jolly_roger(const ItemRec&, ItemState&, Call& c, int i) {
    for (int j = 0; j < i; ++j)
        if (is_take(c, j)) return;
    if (is_take(c, i)) cons_add(c, 1);
}

// items.py:296 (len(ctx.sels) == n)
void kangaroo(const ItemRec&, ItemState& s, Call& c, int i) {
    const Tile& t = *c.t[i];
    if (i + 1 < c.n && t.glyph == GL_CHESS && (t.piece == PC_BISHOP || t.piece == PC_ROOK))
        tadd(c, i, ck_mul(c, c.move_dist[i + 1], var(s)));
}

// items.py:466
void zebra(const ItemRec&, ItemState& s, Call& c, int i) {
    if (c.n != i + 1 && is_take(c, i + 1)) tmul(c, i, var(s));
}

// items.py:420: >= 2 distinct non-normal raw tile_types among the neighbours
void sushi(const ItemRec&, ItemState& s, Call& c, int i) {
    if (var(s) < 1) return;
    const Tile& t = *c.t[i];
    if (!is_type(t, TT_NORMAL)) return;
    int32_t adj[16];
    const int k = adjacent(*c.P, t, c.wrap, adj);
    uint32_t m = 0;
    for (int j = 0; j < k; ++j) {
        const uint8_t tt = c.P->tiles[(size_t)adj[j]].tile_type;
        if (tt == TT_NORMAL) continue;
        if (tt >= 32) {  // never encoded (unknown tile types fall back at compile)
            c.fail(S_HOOK);
            return;
        }
        m |= 1u << tt;
    }
    if (popcount32(m) >= 2) tmul(c, i, var(s));
}

// items.py:451
void tombstone(const ItemRec& r, ItemState& s, Call& c, int i) {
    const uint8_t colour = colour0(r, TT_VOID);
    int32_t adj[16];
    const int k = adjacent(*c.P, *c.t[i], c.wrap, adj);
    int64_t n = 0;
    for (int j = 0; j < k; ++j)
        if (is_type(c.P->tiles[(size_t)adj[j]], colour)) ++n;
    if (n) tadd(c, i, ck_mul(c, n, var(s)));
}

// items.py:265: colour glitch (string equality) reads was_glitch, else is_type(colour).
void error_tile(const ItemRec& r, ItemState& s, Call& c, int i) {
    const Tile& t = *c.t[i];
    const uint8_t colour = colour0(r, TT_GLITCH);
    const bool hit = colour == TT_GLITCH ? t.was_glitch != 0 : is_type(t, colour);
    if (hit) {
        set_state(s, ST_glitch_used, ck_add(c, state_or(s, ST_glitch_used, 0), 1));
        c.nondet = true;
    }
}
// items.py:783 (ctx.tiles is never empty here)
void error_word(const ItemRec&, ItemState& s, Call& c) {
    const int64_t used = state_or(s, ST_glitch_used, 0);
    if (state_or(s, ST_broken, 0) == 0 && used > 0) wb_mult(c, ck_mul(c, 100, ck_add(c, used, 1)));
}

}  // namespace

void register_batch2() {
    register_hooks("Builder", builder, nullptr);
    register_hooks("BunchOfGrapes", bubble_tea, nullptr);
    register_hooks("Cocktail", cocktail, nullptr);
    register_hooks("MapleLeaf", maple, nullptr);
    register_hooks("MutatingDNA", dna, nullptr);
    register_hooks("Telescope", telescope, nullptr);
    register_hooks("PokerFace", poker_face, nullptr);
    register_hooks("JollyRoger", jolly_roger, nullptr);
    register_hooks("Kangaroo", kangaroo, nullptr);
    register_hooks("Zebra", zebra, nullptr);
    register_hooks("Sushi", sushi, nullptr);
    register_hooks("Tombstone", tombstone, nullptr);
    register_hooks("ErrorItem", error_tile, error_word);
}

}  // namespace cws

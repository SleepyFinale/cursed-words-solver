// The calc._score_fast pipeline (spec scoring_frame.md section 3, F1-F15).
#include "frame.h"

#include <algorithm>
#include <atomic>
#include <cstring>

#include "hooks.h"
#include "hooks_common.h"
#include "poker.h"

namespace cws {

namespace {

inline int64_t pymod(int64_t a, int64_t m) {  // Python a % m for m > 0
    int64_t r = a % m;
    return r < 0 ? r + m : r;
}

struct Scratch {
    std::vector<WB> wbs;
    std::vector<ItemState> states;
    std::vector<ItemState*> ptrs;
    std::vector<int64_t> dyn;
    std::vector<OrderEntry> order;
};
thread_local Scratch g_scratch;
std::atomic<bool> g_state_check{false};

bool same_state(const ItemState& a, const ItemState& b) {
    if (a.nvar != b.nvar || a.nlev != b.nlev || a.has != b.has) return false;
    for (int k = 0; k < MAX_COMP; ++k)
        if (a.var[k] != b.var[k] || a.level[k] != b.level[k]) return false;
    for (int k = 0; k < NSLOT; ++k)
        if (a.s[k] != b.s[k]) return false;
    return true;
}

// _chess_moves_generated(prev, tiles[:i]) with prev = tiles[i-1].
bool moves_generated(const Plan& P, const Call& c, int i) {
    const Tile& prev = *c.t[i - 1];
    if (prev.tile_type == TT_WHITE) return false;
    if (P.flags & PF_FULL_MOON) {
        for (int k = 0; k < prev.fm_len; ++k) {
            int32_t idx = P.fm_pool[(size_t)prev.fm_off + k];
            bool used = false;
            for (int j = 0; j < i; ++j)
                if (c.path[j] == idx) {
                    used = true;
                    break;
                }
            if (!used) return false;
        }
    }
    return true;
}

// EnginePlan._en_passant(pawn, cur) is not None
bool en_passant(const Plan& P, const Tile& pawn, const Tile& cur) {
    if (pawn.piece != PC_PAWN || cur.glyph == GL_CHESS) return false;
    int64_t h = P.height;
    int64_t py = h - 1 - pawn.y;
    bool white = pawn.white != 0;
    bool on_rank = (white && py == h - 4) || (!white && py == 3);
    if (!on_rank) return false;
    int64_t dy = white ? 1 : -1;
    int64_t cy = h - 1 - cur.y;
    int64_t dx = (int64_t)cur.x - pawn.x;
    if (P.flags & PF_HUNGRY_SNAKE) dx = pymod((int64_t)cur.x - pawn.x + 1, P.width) - 1;
    if (cy - py != dy || (dx != -1 && dx != 1)) return false;
    int64_t behind_y = cy - dy;
    int32_t b = P.at(cur.x, h - 1 - behind_y);
    if (b < 0) return false;
    const Tile& bt = P.tiles[b];
    if (bt.glyph != GL_CHESS || bt.piece != PC_PAWN || (bt.white != 0) == white) return false;
    return true;
}

// EnginePlan._slide_distance(piece, cur)
int64_t slide_distance(const Plan& P, const Tile& piece, int32_t cur_idx) {
    static const int D[8][2] = {{0, 1}, {1, 0}, {0, -1}, {-1, 0}, {1, 1}, {1, -1}, {-1, 1}, {-1, -1}};
    int lo = 0, hi = 0;
    if (piece.piece == PC_ROOK) { lo = 0; hi = 4; }
    else if (piece.piece == PC_BISHOP) { lo = 4; hi = 8; }
    else if (piece.piece == PC_QUEEN) { lo = 0; hi = 8; }
    int64_t w = P.width, h = P.height;
    int64_t pgy = h - 1 - piece.y;
    int64_t best = 0;
    for (int d = lo; d < hi; ++d) {
        int64_t x = piece.x, gy = pgy;
        for (int n = 1; n < 100; ++n) {
            x += D[d][0];
            gy += D[d][1];
            if (P.flags & PF_HUNGRY_SNAKE) x = pymod(x, w);
            if (!(0 <= x && x < w && 0 <= gy && gy < h) || (x == piece.x && gy == pgy)) break;
            int32_t t = P.at(x, h - 1 - gy);
            if (t < 0) break;
            if (t == cur_idx && n > best) best = n;
            if (P.tiles[t].glyph == GL_CHESS) break;
        }
    }
    return best;
}

void chess_selection(const Plan& P, Call& c, int i) {
    const Tile& prev = *c.t[i - 1];
    const Tile& cur = *c.t[i];
    bool sicilian = (P.flags & PF_SICILIAN) != 0;
    if (cur.glyph == GL_CHESS && (cur.white != prev.white || (P.flags & PF_KING_OF_BRIDGE)))
        c.method[i] = M_TAKE;
    else if (!sicilian && moves_generated(P, c, i)) {
        if (en_passant(P, prev, cur)) c.method[i] = M_EN_PASSANT;
    }
    if (!sicilian && (prev.piece == PC_ROOK || prev.piece == PC_BISHOP || prev.piece == PC_QUEEN) &&
        moves_generated(P, c, i))
        c.move_dist[i] = slide_distance(P, prev, c.path[i]);
}

void boss_step(const Plan& P, Call& c, const BossMod& b) {
    open_step(c);
    if (b.kind == B_REDUCED_LETTER_VALUE) {
        for (int i = 0; i < c.n; ++i) c.ts[i] = p_sub(c.ts[i], fin(b.mod));
    } else if (b.kind == B_STEALS_MONEY) {
        if (c.money > 0) {
            int64_t m = ck_sub(c, c.money, b.mod);
            c.money = m > 0 ? m : 0;
        }
    } else if (b.kind == B_NEGATIVE_MONEY) {
        if (P.money > 0) wb_add(c, ck_mul(c, ck_neg(c, b.mod), c.money));  // gate: plan money
    }
    close_step(c);
}

// One order entry / container part (_apply_dyn, or the resolved form): `reps` applications
// of the record's own hooks, or of its Snapshot target (IK_REDIRECT).  A container record
// reaching here (a part, or a Snapshot target) has no hooks: no step, as in _apply_dyn.
void apply_one(const Plan& P, Call& c, int32_t rec, int32_t reps) {
    if (P.items[(size_t)rec].kind == IK_REDIRECT) {
        rec = P.items[(size_t)rec].target;  // Snapshot: nested[0]; -1: no-op
        if (rec < 0) return;
    }
    const ItemRec& r = P.items[(size_t)rec];
    if (r.hook < 0) return;
    const HookEntry& h = hook_table()[(size_t)r.hook];
    ItemState& s = *c.st[rec];
    for (int32_t k = 0; k < reps; ++k) {
        if (h.apply) {
            h.apply(r, s, c);
        } else {
            if (h.tile || h.word) {
                open_step(c);
                if (h.tile)
                    for (int i = 0; i < c.n; ++i) h.tile(r, s, c, i);
                if (h.word) h.word(r, s, c);
                close_step(c);
            }
            if (h.sub) {
                open_step(c);
                h.sub(r, s, c);
                close_step(c);
            }
        }
        if (c.status) return;
    }
}

// F11: a container (RandomAccessMemory / Frankenstein entry) applies each part once, in
// order, whatever the entry's repeats; parts are never reversed by Hourglass (spec C8, R1).
void apply_item(const Plan& P, Call& c, int32_t rec, int32_t reps) {
    const ItemRec& r = P.items[(size_t)rec];
    if (r.kind == IK_CONTAINER) {
        const int32_t* parts = P.parts.data() + r.parts_off;
        for (int32_t k = 0; k < r.parts_len; ++k) {
            apply_one(P, c, parts[k], 1);
            if (c.status) return;
        }
        return;
    }
    apply_one(P, c, rec, reps);
}

}  // namespace

int prepare_call(const Plan& P, const int32_t* path, int n, Call& c) {
    c.P = &P;
    // F1: path facts
    if (n <= 0 || n > MAXN) return S_PATH;
    c.n = n;
    uint32_t bits = 0;
    for (int i = 0; i < n; ++i) {
        int32_t idx = path[i];
        if (idx < 0 || idx >= P.n_tiles) return S_PATH;
        c.path[i] = idx;
        const Tile* t = &P.tiles[(size_t)idx];
        c.t[i] = t;
        bits |= t->bits;
    }
    c.path_bits = bits;
    // F2: selections
    bool path_classes = false;
    uint64_t vmask = 0;  // path wobbly keys (Tile::vlk)
    c.wrap = (P.flags & PF_HUNGRY_SNAKE) != 0;
    if (bits & TB_ITEM) {
        for (int i = 0; i < n; ++i) {
            const Tile& t = *c.t[i];
            if (!(t.bits & TB_ITEM)) continue;
            if (t.scat == SC_VL) return S_SCAT_VL;
            if (t.scat == SC_UNSUPPORTED) return S_SCAT_UNSUPPORTED;
            if (t.item_known) path_classes = true;
            if (t.vlk >= 0) vmask |= 1ull << t.vlk;
            if (t.raw_slug & 1) c.wrap = true;
            if (t.raw_slug & 2) c.path_martini = true;
        }
    }
    for (int i = 0; i < n; ++i) {
        c.method[i] = M_NORMAL;
        c.move_dist[i] = 0;
        c.wobbly[i] = c.t[i]->vl;  // path items without VL effect: wobbly == rec.vl (C12)
    }
    // With a known item on the path, wobbly = variable_letter(cur, tiles, tiles, True), which
    // is vl | the rows of the path items' keys (native.py _vl_keys).  vlk >= 0 implies
    // item_known (checked at load), so vmask != 0 implies path_classes.
    if (vmask) {
        const size_t nt = (size_t)P.n_tiles;
        for (int k = 0; k < 64; ++k) {
            if (!((vmask >> k) & 1)) continue;
            const uint8_t* row = P.vl_tab.data() + (size_t)k * nt;
            for (int i = 0; i < n; ++i) c.wobbly[i] |= row[(size_t)c.path[i]];
        }
    }
    if (path_classes || (bits & TB_CHESS)) {
        for (int i = 1; i < n; ++i)
            if (c.t[i - 1]->glyph == GL_CHESS) chess_selection(P, c, i);
    }
    return S_OK;
}

int score_path(const Plan& P, const Order& O, const int32_t* path, int n, uint64_t word_bits,
               Packet* out, bool* nd) {
    Scratch& S = g_scratch;
    Call c;
    c.O = &O;
    c.word_bits = word_bits;
    int st0 = prepare_call(P, path, n, c);
    if (st0 != S_OK) return st0;
    const uint32_t bits = c.path_bits;
    int npink = 0;
    for (int i = 0; i < n; ++i)
        if (c.t[i]->bits & TB_PINK) ++npink;
    // F3: per-call item state (clones)
    size_t nrec = P.items.size();
    if (S.ptrs.size() < nrec) {
        S.ptrs.resize(nrec);
        S.states.resize(nrec);
    }
    if (S.dyn.size() < P.dyn_init.size()) S.dyn.resize(P.dyn_init.size());
    if (!P.dyn_init.empty()) std::memcpy(S.dyn.data(), P.dyn_init.data(), P.dyn_init.size() * sizeof(int64_t));
    const bool check = g_state_check.load(std::memory_order_relaxed);
    for (size_t r = 0; r < nrec; ++r) {
        const ItemRec& rec = P.items[r];
        if (rec.stateful || check) {
            S.states[r] = rec.init;
            S.states[r].dyn = S.dyn.data() + rec.dyn_off;
            S.ptrs[r] = &S.states[r];
        } else {
            S.ptrs[r] = const_cast<ItemState*>(&rec.init);
        }
    }
    c.st = S.ptrs.data();
    // F4 / F5
    c.nondet = (bits & TB_GLITCH) != 0;
    for (int i = 0; i < n; ++i) c.ts[i] = fin(c.t[i]->value);
    c.money = P.money;
    c.cons = P.rack;
    S.wbs.clear();
    c.wbs = &S.wbs;
    bool hourglass = (P.flags & PF_HOURGLASS_ODD) != 0;
    // F6
    if (!hourglass)
        for (const BossMod& b : P.bosses) boss_step(P, c, b);
    // F7: The Bones Round
    if (P.flags & PF_BONES) {
        bool suited = false;
        for (int i = 0; i < n; ++i)
            if (c.t[i]->suit != SU_NONE) suited = true;
        if (suited) {
            open_step(c);
            int kind = poker_hand_kind(c, (P.flags & PF_MARTINI_ALL) ? 3 : 5);
            if (kind != H_NONE) wb_add(c, hand_points(kind));
            close_step(c);
        }
    }
    // F8: currency money
    if (bits & TB_CURRENCY) {
        for (int i = 0; i < n; ++i)
            if (c.t[i]->glyph == GL_CURRENCY) money_add(c, c.t[i]->cur_money);
    }
    // F9: pink money
    if (npink && c.money > 0) c.money = c.money > npink ? c.money - npink : 0;
    if (c.status) return c.status;
    // F10: item order
    S.order.clear();
    if (bits & TB_ITEM) {
        for (int i = 0; i < n; ++i) {
            int32_t sc = c.t[i]->scat;
            if (!(c.t[i]->bits & TB_ITEM) || sc < 0) continue;
            if (P.items[(size_t)sc].stateful)  // Python clones per occurrence; one state here
                for (const OrderEntry& e : S.order)
                    if (e.rec == sc) return S_DUP_SCATTERED;
            S.order.push_back(OrderEntry{sc, 1});
        }
    }
    S.order.insert(S.order.end(), O.entries.begin(), O.entries.end());
    if (hourglass) std::reverse(S.order.begin(), S.order.end());
    // F11
    for (const OrderEntry& e : S.order) {
        apply_item(P, c, e.rec, e.reps);
        if (c.status) return c.status;
    }
    // F12
    if (hourglass)
        for (auto it = P.bosses.rbegin(); it != P.bosses.rend(); ++it) boss_step(P, c, *it);
    if (c.status) return c.status;
    // F13: Lexographer
    if (P.flags & PF_LEXOGRAPHER)
        for (int i = 0; i < n; ++i)
            if (c.wobbly[i] || c.t[i]->cursed) c.ts[i] = fin(0);
    // F14: poison (plan constant)
    for (const Packet& p : P.poison) S.wbs.push_back(WB{p, false});
    // F15: final fold
    Packet total = fin(0);
    for (int i = 0; i < n; ++i) total = p_add(total, c.ts[i]);
    for (const WB& w : S.wbs) {
        if (w.mult) {
            bool zero = false;
            total = p_div(p_mul(total, w.v), fin(100), &zero);
        } else {
            total = p_add(total, w.v);
        }
    }
    if (check)
        for (size_t r = 0; r < nrec; ++r)
            if (!P.items[r].stateful && !same_state(S.states[r], P.items[r].init)) return S_STATE_WRITE;
    *out = total;
    *nd = c.nondet;
    return S_OK;
}

void set_state_check(bool on) { g_state_check.store(on); }
bool state_check() { return g_state_check.load(); }

}  // namespace cws

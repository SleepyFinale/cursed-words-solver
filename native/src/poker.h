// engine/poker.py as kinds / booleans / counts (spec scoring_frame.md section 5 + C2,
// item_hooks.md section 3).  Only the hand kind (not the hand tiles) affects scores,
// and every kind below is independent of the order of equal-rank cards.
#pragma once

#include <cstdint>

#include "hooks.h"
#include "plan.h"

namespace cws {

enum HandKind : int {
    H_NONE = 0, H_HIGH_CARD, H_PAIR, H_TWO_PAIR, H_THREE, H_STRAIGHT, H_FLUSH,
    H_FULL_HOUSE, H_FOUR, H_STRAIGHT_FLUSH,
};
inline int64_t hand_points(int k) {
    switch (k) {
        case H_STRAIGHT_FLUSH: return 800;
        case H_FOUR: return 420;
        case H_FULL_HOUSE: return 160;
        case H_FLUSH: return 140;
        case H_STRAIGHT: return 120;
        case H_THREE: return 90;
        case H_TWO_PAIR: return 40;
        case H_PAIR: return 20;
        case H_HIGH_CARD: return 5;
        default: return 0;
    }
}

struct Cards {
    const Tile* c[MAXN];  // suit not in (none, joker), path order
    int n = 0;
    int jokers = 0;
};
inline Cards split_cards(const Call& call) {
    Cards k;
    for (int i = 0; i < call.n; ++i) {
        const Tile* t = call.t[i];
        if (t->suit == SU_JOKER)
            ++k.jokers;
        else if (t->suit != SU_NONE)
            k.c[k.n++] = t;
    }
    return k;
}

// _rank_value: numbers int(t.number or 0); letters LETTERS.index(srep) or -1 (C2: plain
// equality on rank, negative and zero ranks are real).
inline int64_t rank_of(const Tile* t, bool numbers) { return numbers ? t->number : (int64_t)t->letter_find; }

// _straight_or_flush over the letter (glyph letter) or number (glyph number) cards.
// Returns H_STRAIGHT_FLUSH, H_STRAIGHT or H_NONE.
inline int straight_or_flush(const Cards& all, bool numbers, int req) {
    const Tile* lst[MAXN];
    int n = 0;
    for (int i = 0; i < all.n; ++i) {
        uint8_t g = all.c[i]->glyph;
        if (numbers ? g == GL_NUMBER : g == GL_LETTER) lst[n++] = all.c[i];
    }
    int J = all.jokers;
    if (n + J < req) return H_NONE;
    if (J >= req && n > 0) return H_STRAIGHT_FLUSH;
    bool loose_ok = false;
    for (int s = 0; s < n; ++s) {
        int64_t top = rank_of(lst[s], numbers);
        int suited_missing = 0, loose_missing = 0;
        for (int k = 1; k < req; ++k) {
            int64_t need = top - k;
            bool suited = false, loose = false;
            for (int j = 0; j < n; ++j) {
                if (rank_of(lst[j], numbers) != need) continue;
                loose = true;
                if (lst[j]->suit == lst[s]->suit) {
                    suited = true;
                    break;
                }
            }
            if (!suited) ++suited_missing;
            if (!loose) ++loose_missing;
        }
        if (suited_missing <= J) return H_STRAIGHT_FLUSH;
        if (loose_missing <= J) loose_ok = true;
    }
    return loose_ok ? H_STRAIGHT : H_NONE;
}

inline bool try_flush(const Cards& k, int req) {
    int J = k.jokers;
    if (k.n + J < req) return false;
    if (J >= req) return true;
    for (int i = 0; i < k.n; ++i) {
        int cnt = 0;
        for (int j = 0; j < k.n; ++j)
            if (k.c[j]->suit == k.c[i]->suit) ++cnt;
        if (cnt + J >= req) return true;
    }
    return false;
}

// Largest group of cards sharing one srep.
inline int max_srep_group(const Cards& k) {
    int best = 0;
    for (int i = 0; i < k.n; ++i) {
        int cnt = 0;
        for (int j = 0; j < k.n; ++j)
            if (k.c[j]->srep_id == k.c[i]->srep_id) ++cnt;
        if (cnt > best) best = cnt;
    }
    return best;
}

inline int best_of_a_kind(const Cards& k) {
    int J = k.jokers;
    if (J >= 4) return H_FOUR;
    if (J == 3) return k.n ? H_FOUR : H_THREE;
    if (J == 2 && !k.n) return H_PAIR;
    if (max_srep_group(k) + J >= 4) return H_FOUR;
    int threes = 0, twos = 0;
    for (int i = 0; i < k.n; ++i) {
        bool first = true;  // count each group once, at its first member
        for (int j = 0; j < i; ++j)
            if (k.c[j]->srep_id == k.c[i]->srep_id) {
                first = false;
                break;
            }
        if (!first) continue;
        int cnt = 0;
        for (int j = 0; j < k.n; ++j)
            if (k.c[j]->srep_id == k.c[i]->srep_id) ++cnt;
        if (cnt == 3) ++threes;
        if (cnt == 2) ++twos;
    }
    if (threes) {
        if (J > 0) return H_FOUR;
        return twos ? H_FULL_HOUSE : H_THREE;
    }
    if (twos) {
        if (J == 1) return twos >= 2 ? H_FULL_HOUSE : H_THREE;
        return twos >= 2 ? H_TWO_PAIR : H_PAIR;
    }
    if (J == 2) return H_THREE;
    if (J == 1) return H_PAIR;
    return H_HIGH_CARD;
}

// poker_hand(tiles, req) kind (H_NONE = Python's (None, "none")).
inline int poker_hand_kind(const Call& c, int req) {
    Cards k = split_cards(c);
    int J = k.jokers;
    if (!k.n && !J) return H_NONE;
    if (k.n + J == 1) return H_HIGH_CARD;
    if (J >= req) return H_STRAIGHT_FLUSH;
    int lk = straight_or_flush(k, false, req);
    if (lk == H_STRAIGHT_FLUSH) return H_STRAIGHT_FLUSH;
    int nk = straight_or_flush(k, true, req);
    if (nk == H_STRAIGHT_FLUSH) return H_STRAIGHT_FLUSH;
    int kind = best_of_a_kind(k);
    if (kind == H_FOUR || kind == H_FULL_HOUSE) return kind;
    if (try_flush(k, req)) return H_FLUSH;
    if (lk == H_STRAIGHT || nk == H_STRAIGHT) return H_STRAIGHT;
    return kind;
}

// Hook helpers (items.py): get_flush / get_straight / get_x_of_a_kind are not None.
inline bool get_flush(const Call& c, int req) { return try_flush(split_cards(c), req); }
inline bool get_straight(const Call& c, int req) {
    Cards k = split_cards(c);
    if (k.n + k.jokers <= 1) return false;
    if (k.jokers >= req) return true;
    if (straight_or_flush(k, false, req) != H_NONE) return true;
    return straight_or_flush(k, true, req) != H_NONE;
}
inline bool get_x_of_a_kind(const Call& c, int x) {
    Cards k = split_cards(c);
    if (k.jokers >= x) return true;
    return max_srep_group(k) >= x - k.jokers;
}
// len(max_distinct_pairs(tiles)), groups keyed by (glyph, srep).
inline int max_distinct_pairs(const Call& c) {
    if (c.n < 2) return 0;
    Cards k = split_cards(c);
    int p2 = 0, s1 = 0;
    for (int i = 0; i < k.n; ++i) {
        bool first = true;
        for (int j = 0; j < i; ++j)
            if (k.c[j]->gsrep_id == k.c[i]->gsrep_id) {
                first = false;
                break;
            }
        if (!first) continue;
        int cnt = 0;
        for (int j = 0; j < k.n; ++j)
            if (k.c[j]->gsrep_id == k.c[i]->gsrep_id) ++cnt;
        if (cnt >= 2) ++p2;
        if (cnt == 1) ++s1;
    }
    int J = k.jokers;
    int m = J < s1 ? J : s1;
    return p2 + m + (J - m) / 2;
}

}  // namespace cws

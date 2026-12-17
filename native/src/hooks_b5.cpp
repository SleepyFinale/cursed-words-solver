// Batch 5: word hooks on context (spec item_hooks.md 2.2, 5, 6.1, 6.5, 6.7, 6.8 and Review
// corrections 3, 4, 6, 11): money, consumables, the current ts, inventory and the raw
// scattered catalog, previous words, grid-available plan constants and float32.
//
// Arrivals, Departures, BaseCamp, BentoBox, Chips, Limnophila, Bicycle, BirthdayCake, Brain,
// Cartwheeler, MirrorBall, Ambulance, Dartboard, Burrito, Chick, SillyPuppy, StampAlbum,
// Steak, CreditCard, Sunflower, EmptyJar, HiVisJacket, JigsawPiece, Dove, PocketMoney,
// DustyCoffin, FireExtinguisher, Parrot, MichaelsBook, Neapolitan, LuckyDice.
//
// Each function mirrors the items.py body cited next to it.  Plan constants come from
// native_items.encode_b5 as per-item extras:
//   BaseCamp          extra[0] = var-free _c_int(sum of grid.available t.value)
//   BentoBox/Chips/
//   Limnophila        extra[0] = srep id of "" (prev.first_srep empty -> the hook returns)
//   Steak             extra[0] = rarity id of "rare"
//   DustyCoffin       extra[0] = #available is_type(colour); extra[1 + srep_id] = per-srep count
//   FireExtinguisher  extra[0] = #available is_type(colour); extra[1 + grid idx] = 1 if counted
//   Parrot            extra[0] = #available not is_type(NORMAL)
// BirthdayCake keeps np.float32(state["bonus"]) as its float32 bit pattern in ST_bonus;
// MichaelsBook keeps the word-query bit of state["current_word"] in ST_spare0 (-1: never).
//
// Identity (spec 6.1): `s is inst` is a record-index comparison.  A scattered template is
// its own record (never in a slot), and containers never compile.
#include <cstring>

#include "hooks.h"
#include "hooks_common.h"
#include "poker.h"

namespace cws {
namespace {

inline int32_t self_rec(const Call& c, const ItemRec& r) { return (int32_t)(&r - c.P->items.data()); }

// items._slot_index(ctx.stickers, inst): the FIRST slot holding inst, or -1.
inline int sticker_slot(const Call& c, int32_t me) {
    const std::vector<int32_t>& st = c.O->stickers;
    for (size_t j = 0; j < st.size(); ++j)
        if (st[j] == me) return (int)j;
    return -1;
}

// items._scattered_on_path: path tiles with glyph item and a non-empty slug.
inline bool scattered_tile(const Call& c, int i) { return (c.t[i]->bits & TB_ITEM) != 0; }

inline Packet path_value_sum(const Call& c) {  // sum of t.value with P.add
    Packet total = fin(0);
    for (int i = 0; i < c.n; ++i) total = p_add(total, fin(c.t[i]->value));
    return total;
}

inline float f32_from_bits(int64_t b) {
    uint32_t u = (uint32_t)(uint64_t)b;
    float f;
    std::memcpy(&f, &u, sizeof f);
    return f;
}
inline int64_t f32_bits(float f) {
    uint32_t u;
    std::memcpy(&u, &f, sizeof u);
    return (int64_t)u;
}

// np.float32 of a number tile: fraction -> f32(fraction_float), number -> f32(number or 0).
inline float number_f32(const Tile& t) {
    if (t.glyph == GL_FRACTION) return (float)fraction_double(t);
    return f32_of_int(t.number);
}

// shared prefix of BentoBox / Chips / Limnophila: prev is None, no tiles, or first_srep "".
inline const PrevWord* prev_first(const ItemRec& r, const Call& c) {
    const PrevWord* prev = last_prev_word(*c.P);
    if (prev == nullptr || c.n == 0) return nullptr;
    if ((int64_t)prev->first_srep_id == c.P->extra(r)[0]) return nullptr;
    return prev;
}

// items.py:184
void ambulance(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    Packet total = path_value_sum(c);
    bool ge0 = total.inf ? total.inf > 0 : total.v >= 0;
    if (!ge0) wb_mult(c, ck_mul(c, var(s), 100));
}
// items.py:232
void dartboard(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    Packet total = path_value_sum(c);
    if (has_state(s, ST_target_number) && !total.inf && total.v == s.s[ST_target_number]) wb_add(c, var(s));
}
// items.py:482
// `ctx.stickers[k].cls == "Frankenstein" and inst in ctx.stickers[k].nested`: the record's
// extras list the slot Frankenstein records whose nested items contain it (`in`: identity or
// dataclass ==, computed in Python by native._frankenstein_extras; static within a call, since
// only an equal-slug part can be ==, and Arrivals / Departures are not stateful).
inline bool in_frankenstein_at(const ItemRec& r, const Call& c, size_t k) {
    const std::vector<int32_t>& st = c.O->stickers;
    if (st.size() <= k || st[k] < 0) return false;
    const int64_t* x = c.P->extra(r);
    for (int32_t j = 0; j < r.extra_len; ++j)
        if (x[j] == st[k]) return true;
    return false;
}
void arrivals(const ItemRec& r, ItemState& s, Call& c) {
    if (c.n == 0) return;
    if (sticker_slot(c, self_rec(c, r)) == 0 || in_frankenstein_at(r, c, 0)) wb_mult(c, var(s));
}
// items.py:492
void departures(const ItemRec& r, ItemState& s, Call& c) {
    if (c.n == 0) return;
    if (sticker_slot(c, self_rec(c, r)) == 4 || in_frankenstein_at(r, c, 4)) wb_add(c, var(s));
}
// items.py:525
void base_camp(const ItemRec& r, ItemState& s, Call& c) {
    if (c.n == 0) return;
    wb_add(c, ck_mul(c, var(s), c.P->extra(r)[0]));
}
// items.py:543
void bento_box(const ItemRec& r, ItemState&, Call& c) {
    const PrevWord* prev = prev_first(r, c);
    if (prev == nullptr) return;
    if (c.t[0]->srep_id == prev->first_srep_id) wb_mult(c, 150);
}
// items.py:674
void chips(const ItemRec& r, ItemState& s, Call& c) {
    const PrevWord* prev = prev_first(r, c);
    if (prev == nullptr) return;
    const Tile& t = *c.t[0];
    if (t.glyph == GL_LETTER && prev->first_is_letter && t.letter_find >= 0 && prev->first_letter_find >= 0)
        if (t.letter_find > prev->first_letter_find) wb_mult(c, var(s));
}
// items.py:932
void limnophila(const ItemRec& r, ItemState&, Call& c) {
    const PrevWord* prev = prev_first(r, c);
    if (prev == nullptr) return;
    const Tile& t = *c.t[0];
    if (t.glyph == GL_LETTER && prev->first_is_letter && t.letter_find >= 0 && prev->first_letter_find >= 0)
        if (t.letter_find - prev->first_letter_find == 1) wb_mult(c, 150);
}
// items.py:552  (stateful)
void bicycle(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    int64_t n = 0;
    const int64_t v1 = var(s, 1);
    for (int i = 0; i < c.n; ++i)
        if (c.t[i]->suit != SU_NONE) n = ck_add(c, n, v1);
    int64_t bonus = ck_add(c, state_or(s, ST_bonus, 0), n);
    if (c.status != S_OK) return;
    set_state(s, ST_bonus, bonus);
    if (bonus > 0) wb_add(c, bonus);
}
// items.py:562  (stateful; ST_bonus = float32 bits of np.float32(state["bonus"]))
void birthday_cake(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    float best = -1000.0f;
    for (int i = 0; i < c.n; ++i) {
        const Tile& t = *c.t[i];
        if (!is_number(t)) continue;
        float val = number_f32(t);
        if (val > best) best = val;
    }
    float bonus = f32_from_bits(state_or(s, ST_bonus, 0));
    if (best != -1000.0f) {
        float m = best * f32_of_int(var(s));
        bonus = bonus + m;
    }
    set_state(s, ST_bonus, f32_bits(bonus));
    if (bonus != 0.0f) {
        bool ok = true;
        int64_t v = round_to_int_f32(bonus, &ok);
        if (!ok) {
            c.fail(S_FLOAT);
            return;
        }
        wb_add(c, v);
    }
}
// items.py:609
void brain(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    float total = 0.0f;
    for (int i = 0; i < c.n; ++i) {
        const Tile& t = *c.t[i];
        if (!is_number(t)) continue;
        total = total + number_f32(t);
    }
    if (total >= 7.0f) wb_mult(c, var(s));
}
// items.py:632
void burrito(const ItemRec& r, ItemState& s, Call& c) {
    const int32_t me = self_rec(c, r);
    int64_t total = 0;
    for (int32_t rec : c.O->stickers) {
        if (rec < 0 || rec == me) continue;
        const ItemState& o = c.state_of(rec);
        if (o.nlev > 0) total = ck_add(c, total, o.level[0]);
    }
    for (int i = 0; i < c.n; ++i) {
        const Tile& t = *c.t[i];
        if (!scattered_tile(c, i)) continue;
        if (t.raw_nlevels > 0 && (int64_t)c.path[i] != (int64_t)r.scatter_idx) total = ck_add(c, total, t.raw_level0);
    }
    if (total > 0) wb_mult(c, ck_add(c, 100, ck_mul(c, var(s), total)));
}
// items.py:643
void cartwheeler(const ItemRec&, ItemState&, Call& c) {
    const float k = (float)-1.1;
    float num = 1.0f;
    for (int i = 0; i < c.n; ++i) num = num * k;
    bool ok = true;
    int64_t v = round_to_int_f32(num * 100.0f, &ok);
    if (!ok) {
        c.fail(S_FLOAT);
        return;
    }
    wb_mult(c, v);
}
// items.py:664  (self included)
void chick(const ItemRec&, ItemState&, Call& c) {
    int64_t n = 0;
    for (int32_t rec : c.O->stickers) {
        if (rec < 0) continue;
        const ItemState& o = c.state_of(rec);
        if (o.nlev > 0 && o.level[0] == 1) ++n;
    }
    for (int i = 0; i < c.n; ++i) {
        const Tile& t = *c.t[i];
        if (scattered_tile(c, i) && t.raw_nlevels == 1 && t.raw_level0 == 1) ++n;
    }
    if (n > 0) wb_mult(c, 100 + n * 20);
}
// items.py:720
void credit_card(const ItemRec&, ItemState& s, Call& c) {
    if (c.money > 0) wb_add(c, ck_mul(c, c.money, var(s)));
}
// items.py:755
void dove(const ItemRec&, ItemState&, Call& c) {
    int64_t chess = 0, white = 0;
    for (int i = 0; i < c.n; ++i) {
        const Tile& t = *c.t[i];
        if (t.glyph != GL_CHESS) continue;
        ++chess;
        if (t.white) ++white;
    }
    if (chess > 0 && white == chess - white) money_add(c, chess);
}
// items.py:762 (fast :1316): total - sum over distinct path sreps of the per-srep count
void dusty_coffin(const ItemRec& r, ItemState& s, Call& c) {
    const int64_t* ex = c.P->extra(r);
    const int32_t size = r.extra_len - 1;
    int64_t n = ex[0];
    int32_t seen[MAXN];
    int k = 0;
    for (int i = 0; i < c.n; ++i) {
        int32_t id = c.t[i]->srep_id;
        bool dup = false;
        for (int j = 0; j < k; ++j)
            if (seen[j] == id) {
                dup = true;
                break;
            }
        if (dup) continue;
        seen[k++] = id;
        if (id >= 0 && id < size) n -= ex[1 + id];
    }
    if (n > 0) wb_add(c, ck_mul(c, var(s), n));
}
// items.py:777
void empty_jar(const ItemRec&, ItemState&, Call& c) {
    if (c.money <= 0) wb_mult(c, 200);
}
// items.py:799 (fast :1331): total - |distinct path tiles in the counted set|
void fire_ext(const ItemRec& r, ItemState& s, Call& c) {
    const int64_t* ex = c.P->extra(r);
    const int32_t size = r.extra_len - 1;
    int64_t n = ex[0];
    for (int i = 0; i < c.n; ++i) {
        int32_t g = c.path[i];
        bool dup = false;
        for (int j = 0; j < i; ++j)
            if (c.path[j] == g) {
                dup = true;
                break;
            }
        if (dup) continue;
        if (g >= 0 && g < size && ex[1 + g]) --n;
    }
    if (n > 0) wb_add(c, ck_mul(c, n, var(s)));
}
// items.py:889
void hi_vis(const ItemRec&, ItemState& s, Call& c) {
    if (c.cons > 0) {
        wb_mult(c, ck_add(c, 100, ck_mul(c, var(s), c.cons)));
        c.cons -= 1;
    }
}
// items.py:907  (the current step's ts)
void jigsaw(const ItemRec&, ItemState& s, Call& c) {
    Packet total = fin(0);
    for (int i = 0; i < c.n; ++i) total = p_add(total, c.ts[i]);
    if (!total.inf && total.v == 0) wb_add(c, var(s));
}
// items.py:950  (dice tiles are DLC glyphs: such plans never compile)
void lucky_dice(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0 || !has_state(s, ST_dice_number)) return;
    const int64_t target = s.s[ST_dice_number];
    for (int i = 0; i < c.n; ++i) {
        const Tile& t = *c.t[i];
        if (t.glyph == GL_NUMBER && t.has_number && t.number == target) {
            wb_add(c, var(s));
            return;
        }
    }
}
// items.py:972  (stateful; ST_spare0 = word-query bit of current_word, -1 never)
void michaels_book(const ItemRec&, ItemState& s, Call& c) {
    int64_t bit = state_or(s, ST_spare0, -1);
    if (bit >= 0 && bit < 64 && ((c.word_bits >> bit) & 1u)) {
        int64_t cnt = ck_add(c, state_or(s, ST_count, 0), 1);
        if (c.status != S_OK) return;
        set_state(s, ST_count, cnt);
    }
    int64_t count = state_or(s, ST_count, 0);
    if (count != 0) wb_add(c, ck_mul(c, count, 30));
}
// items.py:982  (groups in first-appearance order)
void mirror_ball(const ItemRec&, ItemState&, Call& c) {
    int32_t ids[MAXN];
    int64_t cnt[MAXN];
    int k = 0;
    for (int i = 0; i < c.n; ++i) {
        int32_t id = c.t[i]->srep_id;
        int j = 0;
        while (j < k && ids[j] != id) ++j;
        if (j == k) {
            ids[k] = id;
            cnt[k] = 0;
            ++k;
        }
        ++cnt[j];
    }
    float num = 1.0f;
    for (int j = 0; j < k; ++j)
        if (cnt[j] >= 3) num = num * (f32_of_int(cnt[j]) / 2.0f);
    if (num > 1.0f) {
        bool ok = true;
        int64_t v = round_to_int_f32(num * 100.0f, &ok);
        if (!ok) {
            c.fail(S_FLOAT);
            return;
        }
        wb_mult(c, v);
    }
}
// items.py:1017  (stateful)
void neapolitan(const ItemRec&, ItemState& s, Call& c) {
    if (popcount32(distinct_colours_mask(c)) >= 3) {
        int64_t cnt = ck_add(c, state_or(s, ST_count, 0), 1);
        if (c.status != S_OK) return;
        set_state(s, ST_count, cnt);
    }
    int64_t count = state_or(s, ST_count, 0);
    if (count != 0) wb_mult(c, ck_add(c, 100, ck_mul(c, count, 5)));
}
// items.py:1068
void parrot(const ItemRec& r, ItemState& s, Call& c) {
    for (int i = 0; i < c.n; ++i)
        if (!is_type(*c.t[i], TT_NORMAL)) return;
    int64_t n = c.P->extra(r)[0];
    if (n > 0) wb_add(c, ck_mul(c, var(s), n));
}
// items.py:1103
void pocket_money(const ItemRec&, ItemState&, Call& c) {
    if (c.P->grid_number != 1 || c.n == 0) return;
    for (int i = 0; i < c.n; ++i) {
        const Tile& t = *c.t[i];
        if (!is_number(t)) continue;
        if (t.glyph == GL_NUMBER)
            money_add(c, t.number);
        else
            money_add(c, t.has_frac ? t.frac_a : 0);
        return;
    }
}
// items.py:1143
void silly_puppy(const ItemRec& r, ItemState&, Call& c) {
    const int32_t me = self_rec(c, r);
    int64_t n = 0;
    for (int32_t rec : c.O->all_items) {
        if (rec < 0 || rec == me) continue;
        const ItemRec& o = c.P->items[(size_t)rec];
        if (o.has_info && o.animal) ++n;
    }
    for (int i = 0; i < c.n; ++i) {
        const Tile& t = *c.t[i];
        if (scattered_tile(c, i) && t.raw_has_info && t.raw_animal && (int64_t)c.path[i] != (int64_t)r.scatter_idx)
            ++n;
    }
    if (n >= 1) wb_mult(c, 100 + n * 25);
}
// items.py:1153  (ctx.stamps only, self included)
void stamp_album(const ItemRec&, ItemState& s, Call& c) {
    int64_t total = 0;
    for (int32_t rec : c.O->stamps) {
        if (rec < 0) continue;
        const ItemRec& o = c.P->items[(size_t)rec];
        if (o.has_info) total = ck_add(c, total, o.cost);
    }
    for (int i = 0; i < c.n; ++i) {
        const Tile& t = *c.t[i];
        if (scattered_tile(c, i) && t.raw_has_info && t.raw_ncomp == 0) total = ck_add(c, total, t.raw_cost);
    }
    if (total > 0) wb_add(c, ck_mul(c, var(s), total));
}
// items.py:1163  (self included)
void steak(const ItemRec& r, ItemState&, Call& c) {
    const int64_t rare = c.P->extra(r)[0];
    int64_t n = 0;
    for (int32_t rec : c.O->all_items) {
        if (rec < 0) continue;
        if ((int64_t)c.P->items[(size_t)rec].rarity == rare) ++n;
    }
    for (int i = 0; i < c.n; ++i)
        if (scattered_tile(c, i) && (int64_t)c.t[i]->raw_rarity == rare) ++n;
    if (n > 0) wb_mult(c, 100 + n * 25);
}
// items.py:1173
void sunflower(const ItemRec&, ItemState& s, Call& c) {
    if (c.money > 0) wb_mult(c, ck_add(c, 100, ck_mul(c, var(s), c.money)));
}

}  // namespace

void register_batch5() {
    register_hooks("Ambulance", nullptr, ambulance);
    register_hooks("Arrivals", nullptr, arrivals);
    register_hooks("BaseCamp", nullptr, base_camp);
    register_hooks("BentoBox", nullptr, bento_box);
    register_hooks("Bicycle", nullptr, bicycle);
    register_hooks("BirthdayCake", nullptr, birthday_cake);
    register_hooks("Brain", nullptr, brain);
    register_hooks("Burrito", nullptr, burrito);
    register_hooks("Cartwheeler", nullptr, cartwheeler);
    register_hooks("Chick", nullptr, chick);
    register_hooks("Chips", nullptr, chips);
    register_hooks("CreditCard", nullptr, credit_card);
    register_hooks("Dartboard", nullptr, dartboard);
    register_hooks("Departures", nullptr, departures);
    register_hooks("Dove", nullptr, dove);
    register_hooks("DustyCoffin", nullptr, dusty_coffin);
    register_hooks("EmptyJar", nullptr, empty_jar);
    register_hooks("FireExtinguisher", nullptr, fire_ext);
    register_hooks("HiVisJacket", nullptr, hi_vis);
    register_hooks("JigsawPiece", nullptr, jigsaw);
    register_hooks("Limnophila", nullptr, limnophila);
    register_hooks("LuckyDice", nullptr, lucky_dice);
    register_hooks("MichaelsBook", nullptr, michaels_book);
    register_hooks("MirrorBall", nullptr, mirror_ball);
    register_hooks("Neapolitan", nullptr, neapolitan);
    register_hooks("Parrot", nullptr, parrot);
    register_hooks("PocketMoney", nullptr, pocket_money);
    register_hooks("SillyPuppy", nullptr, silly_puppy);
    register_hooks("StampAlbum", nullptr, stamp_album);
    register_hooks("Steak", nullptr, steak);
    register_hooks("Sunflower", nullptr, sunflower);
}

}  // namespace cws

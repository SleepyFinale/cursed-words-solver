// Batch 4: word hooks on path shape / colour / letters (spec item_hooks.md 2.2, 5 B4):
// Axe .. Lollipop (word) and GoldenRecord (submission).  Each function mirrors the
// items.py body cited next to it.  Raw-int products / sums go through ck_* (FALLBACK on
// int64 overflow, never saturate).
#include "hooks.h"
#include "hooks_common.h"
#include "poker.h"

namespace cws {
namespace {

// jumps = sum(1 for i in 1..n-1 if not are_adjacent(tiles[i-1], tiles[i]))
int64_t jumps(const Call& c) {
    int64_t j = 0;
    for (int i = 1; i < c.n; ++i)
        if (!are_adjacent(*c.t[i - 1], *c.t[i])) ++j;
    return j;
}
int count_type(const Call& c, uint8_t tt) {
    int k = 0;
    for (int i = 0; i < c.n; ++i)
        if (is_type(*c.t[i], tt)) ++k;
    return k;
}
bool any_type(const Call& c, uint8_t tt) {
    for (int i = 0; i < c.n; ++i)
        if (is_type(*c.t[i], tt)) return true;
    return false;
}
bool all_type(const Call& c, uint8_t tt) {
    for (int i = 0; i < c.n; ++i)
        if (!is_type(*c.t[i], tt)) return false;
    return true;
}
int n_distinct_colours(const Call& c) { return popcount32(distinct_colours_mask(c)); }

// items.py:502
void avocado(const ItemRec&, ItemState& s, Call& c) {
    wb_mult(c, state_or(s, ST_mushy, 0) != 0 ? -200 : 200);
}
// items.py:507
void axe(const ItemRec&, ItemState& s, Call& c) {
    if (c.n > 0 && c.n <= 3) wb_mult(c, var(s));
}
// items.py:513
void baby_bottle(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    int k = 0;
    for (int i = 0; i < c.n; ++i)
        if (is_blank(*c.t[i])) ++k;
    if (k == 2) wb_mult(c, var(s));
}
// items.py:519
void bar_of_soap(const ItemRec&, ItemState&, Call& c) {
    if (c.n > 0) cons_add(c, n_distinct_colours(c));
}
// items.py:581
void fairies(const ItemRec&, ItemState&, Call& c) {
    int64_t v = ck_add(c, 100, ck_mul(c, 50, c.P->cursed_bosses_defeated));
    wb_mult(c, v);
}
// items.py:586
void blueberries(const ItemRec& r, ItemState& s, Call& c) {
    if (c.n > 0 && is_type(*c.t[c.n - 1], colour0(r, TT_BLUE))) wb_mult(c, ck_mul(c, 100, var(s)));
}
// items.py:592
void bone(const ItemRec&, ItemState& s, Call& c) {
    if (c.n > 0) wb_mult(c, var(s));
}
// items.py:598
void boomerang(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    if (c.n == 1 && is_number(*c.t[0]))
        wb_mult(c, ck_mul(c, 100, var(s)));
    else if (c.n > 1 && is_number(*c.t[0]) && is_number(*c.t[c.n - 1]))
        wb_mult(c, ck_mul(c, 100, var(s)));
}
// items.py:651
void chequered(const ItemRec&, ItemState& s, Call& c) {
    if (c.P->grid_number == 1) wb_mult(c, ck_mul(c, var(s), 100));
}
// items.py:657
void cherry_pie(const ItemRec& r, ItemState& s, Call& c) {
    if (count_type(c, colour0(r, TT_RED)) >= 3) wb_mult(c, ck_mul(c, 100, var(s)));
}
// items.py:685: cols = inst.colours or [blue, red, normal]; cols[:3] (spec R7)
void circus(const ItemRec& r, ItemState& s, Call& c) {
    if (c.n == 0) return;
    static const uint8_t dflt[3] = {TT_BLUE, TT_RED, TT_NORMAL};
    const uint8_t* cols = r.ncol > 0 ? r.col : dflt;
    int k = r.ncol > 0 ? (r.ncol < 3 ? r.ncol : 3) : 3;
    for (int j = 0; j < k; ++j)
        if (!any_type(c, cols[j])) return;
    wb_mult(c, var(s));
}
// items.py:698 (Piggy Bank)
void piggy(const ItemRec&, ItemState& s, Call& c) {
    int64_t count = state_or(s, ST_count, 0);
    if (c.n > 0 && count != 0) wb_mult(c, ck_add(c, 100, ck_mul(c, count, 3)));
}
// items.py:705
void confetti(const ItemRec&, ItemState& s, Call& c) {
    if (n_distinct_colours(c) >= 5) wb_mult(c, ck_mul(c, 100, var(s)));
}
// items.py:748
void dango(const ItemRec&, ItemState&, Call& c) {
    int k = n_distinct_colours(c);
    if (k != 1) wb_mult(c, 100 * (int64_t)k);
}
// items.py:771
void egg(const ItemRec&, ItemState& s, Call& c) {
    if (c.n > 0 && srep_is(*c.t[0], SF_VOWEL)) wb_mult(c, var(s));
}
// items.py:790 (raw tile_type inequality)
void ferris(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    const Tile& a = *c.t[0];
    const Tile& b = *c.t[c.n - 1];
    if (!is_type(a, TT_NORMAL) && !is_type(b, TT_NORMAL) && a.tile_type != b.tile_type) wb_mult(c, var(s));
}
// items.py:808
void footprints(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    if (jumps(c) >= 3) wb_mult(c, ck_mul(c, var(s), 100));
}
// items.py:818
void full_battery(const ItemRec&, ItemState&, Call& c) {
    if (c.n == 0) return;
    for (int i = 0; i < c.n; ++i)
        if (!is_number(*c.t[i])) return;
    wb_mult(c, 100 * (int64_t)c.n);
}
// items.py:830 (submission hook: its own step)
void golden_record(const ItemRec&, ItemState&, Call& c) {
    if (c.n > 0) cons_add(c, 1);
}
// items.py:836
void grad_cap(const ItemRec&, ItemState& s, Call& c) {
    if (c.n > 0) wb_add(c, ck_mul(c, var(s), c.n));
}
// items.py:842
void ham(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    if (c.n == 1 || c.t[0]->srep_id == c.t[c.n - 1]->srep_id) wb_add(c, var(s));
}
// items.py:863
void head_clouds(const ItemRec&, ItemState&, Call& c) {
    if (c.n == 0) return;
    for (int i = 1; i < c.n; ++i)
        if (are_adjacent(*c.t[i - 1], *c.t[i])) return;
    wb_mult(c, 150);
}
// items.py:874
void heart_on_fire(const ItemRec& r, ItemState&, Call& c) {
    uint8_t col = colour0(r, TT_RED);
    int64_t best = 0, run = 0;
    for (int i = 0; i < c.n; ++i) {
        if (is_type(*c.t[i], col)) {
            ++run;
            continue;
        }
        if (run > best) best = run;
        run = 0;
    }
    if (run > best) best = run;
    if (best != 1) wb_mult(c, 100 * best);
}
// items.py:896
void hippo(const ItemRec&, ItemState& s, Call& c) { wb_add(c, var(s)); }
// items.py:943
void lollipop(const ItemRec&, ItemState& s, Call& c) {
    int64_t bonus = state_or(s, ST_bonus, 0);
    if (bonus != 0) wb_add(c, bonus);
}
// items.py:965
void lucky_scarf(const ItemRec& r, ItemState& s, Call& c) {
    uint8_t col = colour0(r, TT_RED);
    if (c.n > 0 && is_type(*c.t[0], col) && is_type(*c.t[c.n - 1], col)) wb_mult(c, ck_mul(c, 100, var(s)));
}
// items.py:1026 (Erupting Volcano)
void volcano(const ItemRec&, ItemState&, Call& c) {
    if (c.n > 0) wb_mult(c, 150);
}
// items.py:1032 (n == 0 passes)
void newspaper(const ItemRec&, ItemState& s, Call& c) {
    if (all_type(c, TT_NORMAL)) wb_mult(c, var(s));
}
// items.py:1049
void onigiri(const ItemRec&, ItemState& s, Call& c) {
    if (c.n > 0 && all_type(c, TT_NORMAL)) wb_add(c, var(s));
}
// items.py:1055 (n == 0 passes)
void ornate_key(const ItemRec&, ItemState& s, Call& c) {
    if (!any_type(c, TT_NORMAL)) wb_mult(c, var(s));
}
// items.py:1061
void socks(const ItemRec& r, ItemState& s, Call& c) {
    if (c.n > 0 && count_type(c, colour0(r, TT_BLUE)) == 2) wb_mult(c, var(s));
}
// items.py:1096: distinct sreps of letter-glyph tiles with srep in VOWELS
void pneumonia(const ItemRec&, ItemState& s, Call& c) {
    int32_t seen[MAXN];
    int k = 0;
    for (int i = 0; i < c.n; ++i) {
        const Tile& t = *c.t[i];
        if (t.glyph != GL_LETTER || !srep_is(t, SF_VOWEL)) continue;
        bool dup = false;
        for (int j = 0; j < k; ++j)
            if (seen[j] == t.srep_id) {
                dup = true;
                break;
            }
        if (!dup) seen[k++] = t.srep_id;
    }
    if (k > 0) wb_add(c, ck_mul(c, k, var(s)));
}
// items.py:1119
void rainbow(const ItemRec&, ItemState& s, Call& c) {
    int k = n_distinct_colours(c);
    if (k) wb_add(c, ck_mul(c, var(s, 1), k));
}
// items.py:1126 (stateful: distance accumulates over repeats within a call)
void ruler(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    int64_t d = ck_add(c, state_or(s, ST_distance, 0), jumps(c));
    if (c.status != S_OK) return;
    set_state(s, ST_distance, d);
    if (d > 0) wb_mult(c, ck_add(c, 100, ck_mul(c, d, 2)));
}
// items.py:1137
void shaved_ice(const ItemRec&, ItemState& s, Call& c) {
    if (c.n > 0) wb_mult(c, ck_add(c, 100, ck_mul(c, state_or(s, ST_freezes, 0), 20)));
}
// items.py:1186
void tile_ninja(const ItemRec&, ItemState& s, Call& c) {
    wb_mult(c, ck_add(c, 100, ck_mul(c, state_or(s, ST_used, 0), 5)));
}
// items.py:1191
void under_construction(const ItemRec&, ItemState& s, Call& c) {
    if (c.n > 0 && c.t[0]->was_consumable && c.t[c.n - 1]->was_consumable) wb_mult(c, ck_mul(c, var(s), 100));
}
// items.py:1197
void vixen(const ItemRec&, ItemState& s, Call& c) {
    if (c.n > 0 && srep_is(*c.t[0], SF_VTOZ)) wb_mult(c, ck_mul(c, var(s), 100));
}
// items.py:1203
void wind_chime(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    int k = 0;
    for (int i = 0; i < c.n; ++i)
        if (c.t[i]->suit != SU_NONE) ++k;
    if (k == 5) wb_mult(c, ck_mul(c, var(s), 100));
}
// items.py:1209
void wrestlers(const ItemRec&, ItemState& s, Call& c) {
    if (c.n == 0) return;
    uint8_t a = c.t[0]->suit, b = c.t[c.n - 1]->suit;
    if (a != SU_NONE && b != SU_NONE && (a != b || a == SU_JOKER)) wb_mult(c, var(s));
}
// items.py:1218
void worm(const ItemRec&, ItemState& s, Call& c) {
    if (c.n >= 10) wb_mult(c, var(s));
}
// items.py:1224 (fast :1342): any consecutive pair with equal srep
void yellow_glasses(const ItemRec&, ItemState& s, Call& c) {
    for (int i = 1; i < c.n; ++i)
        if (c.t[i]->srep_id == c.t[i - 1]->srep_id) {
            wb_mult(c, var(s));
            return;
        }
}

}  // namespace

void register_batch4() {
    register_hooks("Avocado", nullptr, avocado);
    register_hooks("Axe", nullptr, axe);
    register_hooks("BabyBottle", nullptr, baby_bottle);
    register_hooks("BarOfSoap", nullptr, bar_of_soap);
    register_hooks("BlessingOfTheFairies", nullptr, fairies);
    register_hooks("Blueberries", nullptr, blueberries);
    register_hooks("Bone", nullptr, bone);
    register_hooks("Boomerang", nullptr, boomerang);
    register_hooks("ChequeredFlag", nullptr, chequered);
    register_hooks("CherryPie", nullptr, cherry_pie);
    register_hooks("CircusTent", nullptr, circus);
    register_hooks("CoinPurse", nullptr, piggy);
    register_hooks("ConfettiItem", nullptr, confetti);
    register_hooks("Dango", nullptr, dango);
    register_hooks("Egg", nullptr, egg);
    register_hooks("FerrisWheel", nullptr, ferris);
    register_hooks("Footprints", nullptr, footprints);
    register_hooks("FullBattery", nullptr, full_battery);
    register_hooks("GoldenRecord", nullptr, nullptr, golden_record);
    register_hooks("GraduationCap", nullptr, grad_cap);
    register_hooks("HamSandwich", nullptr, ham);
    register_hooks("HeadInTheClouds", nullptr, head_clouds);
    register_hooks("HeartOnFire", nullptr, heart_on_fire);
    register_hooks("HungryHippo", nullptr, hippo);
    register_hooks("Lollipop", nullptr, lollipop);
    register_hooks("LuckyScarf", nullptr, lucky_scarf);
    register_hooks("NewEruptingVolcano", nullptr, volcano);
    register_hooks("Newspaper", nullptr, newspaper);
    register_hooks("Onigiri", nullptr, onigiri);
    register_hooks("OrnateKey", nullptr, ornate_key);
    register_hooks("PairOfSocks", nullptr, socks);
    register_hooks("Pneumonia", nullptr, pneumonia);
    register_hooks("Rainbow", nullptr, rainbow);
    register_hooks("Ruler", nullptr, ruler);
    register_hooks("ShavedIce", nullptr, shaved_ice);
    register_hooks("TileNinja", nullptr, tile_ninja);
    register_hooks("UnderConstruction", nullptr, under_construction);
    register_hooks("WheezyVixen", nullptr, vixen);
    register_hooks("WindChime", nullptr, wind_chime);
    register_hooks("Wrestlers", nullptr, wrestlers);
    register_hooks("WrigglyWorm", nullptr, worm);
    register_hooks("YellowGlasses", nullptr, yellow_glasses);
}

}  // namespace cws

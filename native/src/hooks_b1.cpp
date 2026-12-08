// Batch 1: local tile hooks (items.LOCAL_TILE_HOOKS) plus NumbersGiraffe, AlembicFlask,
// Stiletto and the score no-ops MushroomUpgrade / NestEgg (spec item_hooks.md 2.1, 5).
// Each function mirrors the items.py body cited next to it.
#include "hooks.h"
#include "hooks_common.h"

namespace cws {
namespace {

// items.py:168
void abacus(const ItemRec&, ItemState& s, Call& c, int i) {
    const Tile& t = *c.t[i];
    if (is_number(t) && !is_type(t, TT_NORMAL)) tadd(c, i, var(s, 1));
}
// items.py:175
void alembic(const ItemRec&, ItemState& s, Call& c, int i) {
    if (i >= 1 && is_number(*c.t[i]) && is_number(*c.t[i - 1]))
        tadd(c, i, var(s));
    else if (i < c.n - 1 && is_number(*c.t[i]) && is_number(*c.t[i + 1]))
        tadd(c, i, var(s));
}
// items.py:195
void palette(const ItemRec&, ItemState& s, Call& c, int i) {
    if (!is_type(*c.t[i], TT_NORMAL)) tadd(c, i, var(s));
}
// items.py:217
void celestial(const ItemRec&, ItemState& s, Call& c, int i) {
    if (c.t[i]->suit != SU_NONE) tadd(c, i, var(s));
}
// items.py:244
void deep_sea(const ItemRec& r, ItemState& s, Call& c, int i) {
    if (is_type(*c.t[i], colour0(r, TT_VOID))) tadd(c, i, var(s));
}
// items.py:250  (selected_piece: interned piece id, absent = None)
void eight_ball(const ItemRec&, ItemState& s, Call& c, int i) {
    const Tile& t = *c.t[i];
    if (is_chess(t) && has_state(s, ST_selected_piece) && (int64_t)t.piece == s.s[ST_selected_piece])
        tadd(c, i, var(s));
}
// items.py:258
void guitar(const ItemRec& r, ItemState& s, Call& c, int i) {
    const Tile& t = *c.t[i];
    if (is_type(t, colour0(r, TT_RED)) && srep_is(t, SF_ATOG)) tadd(c, i, var(s));
}
// items.py:275
void fish_cake(const ItemRec& r, ItemState& s, Call& c, int i) {
    if (var(s) >= 1 && is_type(*c.t[i], colour0(r, TT_SHINY))) tmul(c, i, var(s));
}
// items.py:281
void milk(const ItemRec&, ItemState& s, Call& c, int i) {
    if (is_blank(*c.t[i])) tadd(c, i, var(s));
}
// items.py:303
void lab_coat(const ItemRec&, ItemState& s, Call& c, int i) {
    if (is_number(*c.t[i])) tmul(c, i, var(s));
}
// items.py:309
void mahjong(const ItemRec&, ItemState& s, Call& c, int i) {
    if (c.t[i]->was_consumable) tmul(c, i, var(s, 1));
}
// items.py:331
void moai(const ItemRec&, ItemState& s, Call& c, int i) {
    if (cursed(c, i) && is_type(*c.t[i], TT_NORMAL)) tadd(c, i, var(s));
}
// items.py:337 (stateful counter, no score effect)
void mushroom(const ItemRec& r, ItemState& s, Call& c, int i) {
    if (is_type(*c.t[i], colour0(r, TT_RED))) set_state(s, ST_red_count, ck_add(c, state_or(s, ST_red_count, 0), 1));
}
// items.py:354
void amulet(const ItemRec&, ItemState& s, Call& c, int i) {
    if (cursed(c, i)) tadd(c, i, var(s));
}
// items.py:360 (stateful counter, no score effect)
void nest_egg(const ItemRec& r, ItemState& s, Call& c, int i) {
    if (is_type(*c.t[i], colour0(r, TT_BLUE))) set_state(s, ST_blue_used, ck_add(c, state_or(s, ST_blue_used, 0), 1));
}
// items.py:366
void numbers_giraffe(const ItemRec&, ItemState&, Call& c, int i) {
    if (is_number(*c.t[i])) tmul(c, i, (int64_t)i + 1);
}
// items.py:383
void queenie(const ItemRec&, ItemState&, Call& c, int i) {
    if (srep_is(*c.t[i], SF_Q)) tmul(c, i, 5);
}
// items.py:389
void down_under(const ItemRec&, ItemState& s, Call& c, int i) {
    if (var(s) != 1) tmul(c, i, var(s));
}
// items.py:395
void sequoia(const ItemRec&, ItemState& s, Call& c, int i) {
    if (srep_is(*c.t[i], SF_VOWEL)) tadd(c, i, var(s));
}
// items.py:401
void sly_spy(const ItemRec&, ItemState& s, Call& c, int i) {
    if (srep_is(*c.t[i], SF_CONSONANT)) tmul(c, i, var(s));
}
// items.py:407: scale(ts, float(f32(gdn) / f32(2)))
void stiletto(const ItemRec& r, ItemState&, Call& c, int i) {
    if (is_type(*c.t[i], colour0(r, TT_RED))) {
        float f = f32_of_int(c.P->gdn) / 2.0f;
        tscale(c, i, f);
    }
}
// items.py:414
void stilton(const ItemRec& r, ItemState& s, Call& c, int i) {
    if (is_type(*c.t[i], colour0(r, TT_BLUE))) tadd(c, i, var(s));
}
// items.py:460
void wad(const ItemRec&, ItemState& s, Call& c, int i) {
    if (c.t[i]->glyph == GL_CURRENCY && var(s, 1) > 0) tadd(c, i, var(s, 1));
}

}  // namespace

void register_batch1() {
    register_hooks("Abacus", abacus, nullptr);
    register_hooks("AlembicFlask", alembic, nullptr);
    register_hooks("ArtistsPalette", palette, nullptr);
    register_hooks("CelestialBody", celestial, nullptr);
    register_hooks("DeepSeaHorror", deep_sea, nullptr);
    register_hooks("EightBall", eight_ball, nullptr);
    register_hooks("ElectricGuitar", guitar, nullptr);
    register_hooks("FishCake", fish_cake, nullptr);
    register_hooks("GlassOfMilk", milk, nullptr);
    register_hooks("LabCoat", lab_coat, nullptr);
    register_hooks("MahjongRedDragon", mahjong, nullptr);
    register_hooks("Moai", moai, nullptr);
    register_hooks("MushroomUpgrade", mushroom, nullptr);
    register_hooks("MysteriousAmulet", amulet, nullptr);
    register_hooks("NestEgg", nest_egg, nullptr);
    register_hooks("NumbersGiraffe", numbers_giraffe, nullptr);
    register_hooks("Queen", queenie, nullptr);
    register_hooks("QueenOfSpades", down_under, nullptr);
    register_hooks("SequoiaSapling", sequoia, nullptr);
    register_hooks("SlySpy", sly_spy, nullptr);
    register_hooks("Stiletto", stiletto, nullptr);
    register_hooks("Stilton", stilton, nullptr);
    register_hooks("WadOfCash", wad, nullptr);
}

}  // namespace cws

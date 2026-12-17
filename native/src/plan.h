// Compiled plan layout (spec scoring_frame.md section 8) and the per-call frame state.
//
// Everything a plan holds is computed in Python (cursed_words_solver/engine/native.py)
// and copied in once: tile facts, item records, orders, plan constants.  The field
// lists below are exported to Python (tile_fields() / item_fields() / state_slots()),
// which encodes by name, so the two sides cannot drift silently.
#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "packet.h"

namespace cws {

// ---- enums (values fixed; Python maps strings -> these) --------------------------
enum TileType : uint8_t {
    TT_NORMAL = 0, TT_RED, TT_BLUE, TT_PURPLE, TT_GOLD, TT_SHINY, TT_VOID, TT_WHITE,
    TT_PINK, TT_GREEN, TT_CACTUS, TT_GLITCH,
    TT_UNKNOWN = 255,  // a colour string that is no tile type: never matches is_type
};
enum Glyph : uint8_t {
    GL_BLANK = 0, GL_LETTER, GL_NUMBER, GL_FRACTION, GL_CHESS, GL_CARD, GL_CURRENCY,
    GL_ARROW, GL_ITEM, GL_NONE,
};
// Suits: 0 none, 1..4 clubs/diamonds/hearts/spades, 5 joker, 6+ other export strings.
enum Suit : uint8_t { SU_NONE = 0, SU_CLUBS, SU_DIAMONDS, SU_HEARTS, SU_SPADES, SU_JOKER };
// Pieces: 0 none .. 6 king, 7+ other strings (never equal to a real piece).
enum Piece : uint8_t { PC_NONE = 0, PC_PAWN, PC_KNIGHT, PC_BISHOP, PC_ROOK, PC_QUEEN, PC_KING };
enum Method : uint8_t { M_NORMAL = 0, M_TAKE, M_EN_PASSANT };
enum BossKind : uint8_t { B_REDUCED_LETTER_VALUE = 0, B_STEALS_MONEY = 1, B_NEGATIVE_MONEY = 2 };

// Curse-type bitmask (model.ETile.curse_types / items._selection_curse_types).
enum CurseBit : uint16_t {
    CU_CARD = 1, CU_CHESS = 2, CU_CURRENCY = 4, CU_ARROW = 8, CU_NUMBER = 16,
    CU_BLANK = 32, CU_ITEM = 64, CU_WOBBLY = 128,
};

// _TileRec.bits (calc.py:1478)
enum TileBits : uint8_t { TB_GLITCH = 1, TB_PINK = 2, TB_ITEM = 4, TB_CHESS = 8, TB_CURRENCY = 16 };

// srep flags (precomputed in Python with the exact Python membership tests)
enum SrepFlag : uint32_t {
    SF_VOWEL = 1,      // srep in VOWELS
    SF_CONSONANT = 2,  // srep in CONSONANTS
    SF_ATOG = 4,       // srep in ("a".."g")
    SF_VTOZ = 8,       // srep in ("v","w","x","y","z")
    SF_Q = 16,         // srep == "q"
    SF_JQK = 32,       // srep in ("j","q","k")
    SF_IN_LETTERS = 64,  // srep in LETTERS (substring test, "" included)
};

// Scattered-item slot of a grid tile (Tile::scat): >= 0 item record, else one of:
enum ScatCode : int32_t {
    SC_NONE = -1,         // not a scattered item tile (or empty slug)
    SC_NO_HOOK = -2,      // scattered item without any scoring hook: no step
    SC_UNSUPPORTED = -3,  // container / unported class: per-call FALLBACK
    SC_VL = -4,           // path wobbly not exact as a table (Tile::vlk): per-call FALLBACK
};

// Plan flags
enum PlanFlag : uint32_t {
    PF_HOURGLASS_ODD = 1, PF_BONES = 2, PF_LEXOGRAPHER = 4, PF_PLAYING_FAV = 8,
    PF_SICILIAN = 16, PF_MARTINI_ALL = 32, PF_KOKESHI = 64, PF_KING_OF_BRIDGE = 128,
    PF_FULL_MOON = 256, PF_HUNGRY_SNAKE = 512,
};

// ---- per grid tile ------------------------------------------------------------------
// X-macro: (type, name). Order = the flat encoding order Python uses.
#define CWS_TILE_FIELDS(X)                                                              \
    X(int64_t, value)        /* t.value (GetValue at export) */                          \
    X(uint8_t, tile_type)    /* raw tile_type enum */                                    \
    X(uint8_t, glyph)                                                                    \
    X(uint8_t, suit)                                                                     \
    X(uint8_t, piece)                                                                    \
    X(uint8_t, white)                                                                    \
    X(int64_t, number)       /* int(t.number or 0) */                                    \
    X(uint8_t, has_number)   /* t.number is not None */                                  \
    X(int64_t, frac_a)                                                                   \
    X(int64_t, frac_b)                                                                   \
    X(uint8_t, has_frac)     /* t.fraction is not None */                                \
    X(int32_t, srep_id)      /* interned t.srep */                                       \
    X(int32_t, gsrep_id)     /* interned (glyph, srep) */                                \
    X(int32_t, srep_rank)    /* rank of srep in sorted(all sreps) (string order) */      \
    X(int32_t, letter_find)  /* LETTERS.index(srep) if srep in LETTERS else -1 */        \
    X(uint32_t, srep_flags)                                                              \
    X(int32_t, letter_value) /* LETTER_VALUES.get(t.letter, 1) */                        \
    X(uint8_t, was_consumable)                                                           \
    X(uint8_t, was_glitch)                                                               \
    X(uint8_t, in_void)                                                                  \
    X(int32_t, x)                                                                        \
    X(int32_t, y)            /* engine y (top-first) */                                  \
    X(uint16_t, curse_base)  /* curse_types(False) bitmask */                            \
    X(uint8_t, vl)           /* _TileRec.vl */                                           \
    X(uint8_t, cursed)       /* _TileRec.cursed */                                       \
    X(uint8_t, bits)         /* _TileRec.bits */                                         \
    X(int64_t, cur_money)    /* F8 increment of a currency tile */                       \
    X(int32_t, scat)         /* ScatCode or item record index */                         \
    X(uint8_t, item_known)   /* glyph item and t.item in ITEMS */                        \
    X(uint8_t, raw_has_info) /* raw make_item(t.item, t.item_level) facts: */           \
    X(int32_t, raw_level0)                                                               \
    X(int32_t, raw_nlevels)                                                              \
    X(int32_t, raw_ncomp)                                                                \
    X(int64_t, raw_cost)                                                                 \
    X(uint8_t, raw_animal)                                                               \
    X(int32_t, raw_rarity)   /* interned rarity string */                                \
    X(uint32_t, raw_slug)    /* 1 = "hungry_snake", 2 = "martini" */                     \
    X(int32_t, fm_off)       /* Full Moon: same (glyph, srep) available tiles */         \
    X(int32_t, fm_len)                                                                   \
    X(int32_t, vlk)          /* path wobbly key (Plan::vl_tab row) of this item, or -1 */

struct Tile {
#define CWS_DECL(T, N) T N;
    CWS_TILE_FIELDS(CWS_DECL)
#undef CWS_DECL
};

// ---- item records ------------------------------------------------------------------
static constexpr int MAX_COMP = 4;
static constexpr int MAX_COL = 4;
static constexpr int NSLOT = 16;  // generic state slots (see STATE_SLOTS)

// Generic state slot ids (Python native.STATE_SLOTS has the same order).
#define CWS_STATE_SLOTS(X)                                                              \
    X(count) X(bonus) X(distance) X(used) X(freezes) X(glitch_used) X(red_count)         \
    X(blue_used) X(target_number) X(dice_number) X(selected_piece) X(chosen_curse)       \
    X(mushy) X(broken) X(spare0) X(spare1)
enum StateSlot : int {
#define CWS_SLOT(N) ST_##N,
    CWS_STATE_SLOTS(CWS_SLOT)
#undef CWS_SLOT
    ST__COUNT
};
static_assert(ST__COUNT == NSLOT, "state slot table size");

#define CWS_ITEM_FIELDS(X)                                                              \
    X(int32_t, hook)         /* registry id, -1 = no native hook (hookless class) */     \
    X(int32_t, nlev)                                                                     \
    X(int32_t, lev0) X(int32_t, lev1) X(int32_t, lev2) X(int32_t, lev3)                  \
    X(int32_t, nvar)                                                                     \
    X(int64_t, var0) X(int64_t, var1) X(int64_t, var2) X(int64_t, var3)                  \
    X(int32_t, ncol)                                                                     \
    X(uint8_t, col0) X(uint8_t, col1) X(uint8_t, col2) X(uint8_t, col3)                  \
    X(uint8_t, has_info)                                                                 \
    X(int64_t, cost)                                                                     \
    X(uint8_t, animal)                                                                   \
    X(int32_t, rarity)       /* interned rarity string */                                \
    X(int32_t, ncomp)        /* len(info.components) */                                  \
    X(uint8_t, is_sticker)                                                               \
    X(uint8_t, is_scattered)                                                             \
    X(int32_t, scatter_idx)                                                              \
    X(uint8_t, stateful)     /* cloned per call in Python: state reset per call here */  \
    X(uint32_t, st_has)      /* bit k: state slot k present */                           \
    X(int64_t, st0) X(int64_t, st1) X(int64_t, st2) X(int64_t, st3)                      \
    X(int64_t, st4) X(int64_t, st5) X(int64_t, st6) X(int64_t, st7)                      \
    X(int64_t, st8) X(int64_t, st9) X(int64_t, st10) X(int64_t, st11)                    \
    X(int64_t, st12) X(int64_t, st13) X(int64_t, st14) X(int64_t, st15)                  \
    X(int32_t, extra_off)    /* int64 extras pool slice (per-class encoder) */           \
    X(int32_t, extra_len)                                                                \
    X(int32_t, dyn_off)      /* mutable int64 pool slice, reset per call */              \
    X(int32_t, dyn_len)                                                                  \
    X(uint8_t, kind)         /* ItemKind: how the frame applies this record */           \
    X(int32_t, parts_off)    /* IK_CONTAINER: Plan::parts slice (records, in order) */   \
    X(int32_t, parts_len)                                                                \
    X(int32_t, target)       /* IK_REDIRECT: record applied instead, or -1 (no-op) */

// Mutable per-call view of an item (ItemInst.clone resets levels, variables, state).
struct ItemState {
    int64_t var[MAX_COMP];
    int32_t level[MAX_COMP];
    int32_t nvar, nlev;
    int64_t s[NSLOT];
    uint32_t has;  // bit k: s[k] present (Python: key in state and not None)
    int64_t* dyn;  // dyn pool slice (dyn_len entries)
};

// How the frame applies a record (calc._score_fast F11 / _apply_dyn).  Containers are
// compiled in Python (native.py _container): every part / Snapshot target is its OWN record
// (Python clones it with the container, so it is never the same object as a slot item).
enum ItemKind : uint8_t {
    IK_NORMAL = 0,     // its own hooks (hook < 0: no step)
    IK_CONTAINER = 1,  // RandomAccessMemory / Frankenstein: each part once, in order; the
                       // entry's repeats are ignored.  A part is applied like a container
                       // part in Python (_apply_dyn): never expanded again (spec C8).
    IK_REDIRECT = 2,   // Snapshot: the target record (nested[0]) is applied, `reps` times
};

struct ItemRec {
    int32_t hook;
    uint8_t kind;
    int32_t parts_off, parts_len, target;
    int32_t ncol;
    uint8_t col[MAX_COL];
    uint8_t has_info, animal, is_sticker, is_scattered, stateful;
    int32_t rarity, ncomp, scatter_idx;
    int64_t cost;
    int32_t extra_off, extra_len, dyn_off, dyn_len;
    ItemState init;  // compiled initial values (init.dyn unused)
};

struct OrderEntry {
    int32_t rec;
    int32_t reps;  // <= 0: never applied (spec C6)
};

struct Order {
    int32_t pin = -1;
    std::vector<int32_t> stickers;   // record per slot, -1 = empty
    std::vector<int32_t> stamps;
    std::vector<int32_t> all_items;  // ctx.all_items() (Playing Favourites aware)
    std::vector<OrderEntry> entries; // slot entries in apply order (before Hourglass)
    // Identity of the Python objects this order was compiled for (strong refs kept by
    // module.cpp): character_item, then sticker items, then stamp items.
    std::vector<void*> ident;
    size_t n_st = 0, n_sp = 0;
};

struct BossMod {
    uint8_t kind;
    int64_t mod;
};

// ---- previous words (plan.prev_words, state.HistWord) -------------------------------
// X-macro (type, name); Python encodes one row per HistWord, in order.  tcK counts the
// tile_types strings exactly equal to TileType K (raw string equality, no purple rule).
#define CWS_PREV_FIELDS(X)                                                              \
    X(int64_t, score)                   /* HistWord.score (0 unless score_ok) */        \
    X(uint8_t, score_ok)                /* score is an int inside int64 */              \
    X(uint8_t, skipped)                                                                 \
    X(int32_t, first_srep_id)           /* interned first_srep (Tile::srep_id table) */ \
    X(uint8_t, first_is_letter)                                                         \
    X(int32_t, first_letter_find)       /* LETTERS.index(first_srep) or -1 */           \
    X(uint32_t, first_srep_flags)       /* SrepFlag bits of first_srep */               \
    X(int64_t, red_count)                                                               \
    X(int64_t, green_count)                                                             \
    X(int32_t, n_types)                 /* len(tile_types) (0: legacy export) */        \
    X(int32_t, tc0) X(int32_t, tc1) X(int32_t, tc2) X(int32_t, tc3)                     \
    X(int32_t, tc4) X(int32_t, tc5) X(int32_t, tc6) X(int32_t, tc7)                     \
    X(int32_t, tc8) X(int32_t, tc9) X(int32_t, tc10) X(int32_t, tc11)                   \
    X(int32_t, tc_unknown)              /* strings equal to no TileType name */

struct PrevWord {
#define CWS_DECL(T, N) T N;
    CWS_PREV_FIELDS(CWS_DECL)
#undef CWS_DECL
    // tile_types entries exactly equal to TileType tt (raw string equality, no purple rule)
    int32_t type_count(uint8_t tt) const {
        const int32_t c[12] = {tc0, tc1, tc2, tc3, tc4, tc5, tc6, tc7, tc8, tc9, tc10, tc11};
        return tt < 12 ? c[tt] : 0;
    }
};

struct Plan {
    int32_t n_tiles = 0, width = 0, height = 0;
    int64_t money = 0;
    int32_t rack = 0;
    int64_t grid_number = 1, gdn = 1;
    uint32_t flags = 0;
    int64_t cursed_bosses_defeated = 0;
    int32_t n_word_queries = 0;
    std::vector<Tile> tiles;
    // grid._by_xy over the bounding box of every tile's (x, y), void and off-window
    // tiles included (spec C5): at_xy[(y - by0) * bw + (x - bx0)] = grid idx or -1.
    int32_t bx0 = 0, by0 = 0, bw = 0, bh = 0;
    std::vector<int32_t> at_xy;
    std::vector<int32_t> fm_pool;
    std::vector<BossMod> bosses;
    std::vector<Packet> poison;  // F14 (precomputed clamped packets), additive
    std::vector<ItemRec> items;
    std::vector<int64_t> extras;
    std::vector<int64_t> dyn_init;
    // Records of plan.unpacked: the ORIGINAL, uncloned instances (calc.py:1509-1510).  A
    // stateful slot item that is also unpacked gets a separate non-stateful copy record
    // here, so its compiled initial values are what a hook reads (never this call's clone)
    // and identity tests against slot records are false, as in Python.
    std::vector<int32_t> unpacked;
    std::vector<int32_t> parts;        // IK_CONTAINER part records (ItemRec::parts_off/len)
    std::vector<int64_t> plan_extras;  // reserved (always empty): use per-item extras
    std::vector<PrevWord> prev_words;  // plan.prev_words, in order (skipped ones included)
    int32_t last_prev = -1;            // ctx.last_prev_word(): last non-skipped, or -1
    // Path-dependent wobbly (calc._score_fast F2 memo, native.py _vl_keys): with a known
    // item on the path, wobbly[i] = vl | OR over the path's item keys k of
    // vl_tab[k * n_tiles + path[i]].  n_vlk <= 64 keys.
    int32_t n_vlk = 0;
    std::vector<uint8_t> vl_tab;
    std::vector<std::unique_ptr<Order>> orders;  // reserved, pointers stable

    const int64_t* extra(const ItemRec& r) const { return extras.data() + r.extra_off; }
    // grid.at(x, y): grid idx or -1 (None).
    int32_t at(int64_t x, int64_t y) const {
        int64_t dx = x - bx0, dy = y - by0;
        if (dx < 0 || dy < 0 || dx >= bw || dy >= bh) return -1;
        return at_xy[(size_t)dy * bw + (size_t)dx];
    }
};

// ---- status codes (returned to Python on FALLBACK) ---------------------------------
// X-macro (enum name, Python name): cws_native.status_names() is generated from it.
#define CWS_STATUS(X)                                                                   \
    X(S_OK, "ok")                                                                       \
    X(S_ORDER_MISS, "order_miss")       /* slot identities differ from every order */   \
    X(S_SCAT_UNSUPPORTED, "scattered_unsupported")                                      \
    X(S_SCAT_VL, "scattered_vl")                                                        \
    X(S_OVERFLOW, "overflow")           /* raw int / money / wb overflow */             \
    X(S_SCALE_RANGE, "scale_range")     /* P.scale left int64 */                        \
    X(S_FLOAT, "float")                 /* non-finite float32 rounding */               \
    X(S_PATH, "path")                   /* bad index / too long / empty */              \
    X(S_DUP_SCATTERED, "dup_scattered") /* stateful scattered tile twice */             \
    X(S_DIV_ZERO, "div_zero")                                                           \
    X(S_HOOK, "hook")                   /* a hook asked for FALLBACK */                 \
    X(S_WORDS, "words")                 /* multi-word (Python wrapper) */               \
    X(S_STATE_WRITE, "state_write")     /* check mode: non-stateful state changed */
enum Status : int {
#define CWS_ENUM(N, S) N,
    CWS_STATUS(CWS_ENUM)
#undef CWS_ENUM
    S__COUNT
};

}  // namespace cws

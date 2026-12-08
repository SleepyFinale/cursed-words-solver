// Hook ABI and registry (spec item_hooks.md section 5, scoring_frame.md section 6).
//
// One registry entry per item class name.  Ids are assigned in registration order at
// module import; Python reads them with cws_native.hook_classes() and stores the id in
// each item record.  A plan whose hooked classes are not all registered is never
// compiled (it stays on calc._score_fast).
//
// Batch engineers: add your classes in register_batchN() in hooks_bN.cpp only.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "plan.h"

namespace cws {

static constexpr int MAXN = 64;  // longest path scored natively (longer: FALLBACK)

struct WB {
    Packet v;   // raw int64 for hook/boss bonuses; poison may be +-inf (spec C3)
    bool mult;  // percent multiplier (mult) or additive
};

// Per-call frame.  There is no step list: ts/money/cons carry forward in place and the
// open step's word bonus is pushed to wbs when the step closes (spec section 0).
struct Call {
    const Plan* P = nullptr;
    const Order* O = nullptr;
    int n = 0;
    int32_t path[MAXN];
    const Tile* t[MAXN];          // grid tiles at path[i]
    uint8_t method[MAXN];         // Selection.method
    int64_t move_dist[MAXN];      // Selection.move_distance
    uint8_t wobbly[MAXN];         // Selection.wobbly
    // open step
    Packet ts[MAXN];
    int64_t money = 0;
    int64_t cons = 0;
    bool has_wb = false, wb_mult = false;
    int64_t wb_val = 0;
    std::vector<WB>* wbs = nullptr;
    // call
    bool nondet = false;
    int status = S_OK;
    uint64_t word_bits = 0;       // bit k: plan word query k is in ctx.words
    // Per item record: this call's clone (stateful records) or the compiled values.  A
    // hook writes only its OWN state (the ItemState& argument), and only when its class
    // is in calc._STATEFUL; read other records through state_of() (const).
    ItemState** st = nullptr;
    uint32_t path_bits = 0;       // OR of Tile::bits
    bool wrap = false;            // hungry_snake or a "hungry_snake" scattered tile on path
    bool path_martini = false;    // a "martini" scattered tile on the path

    void fail(int s) {
        if (status == S_OK) status = s;
    }
    // Per-call state of any record (read-only).  P->unpacked holds records of the
    // ORIGINAL instances (Python ctx.unpacked is never cloned): a stateful slot item that
    // is also unpacked has a separate unpacked record, which no hook ever applies, so its
    // state_of() always equals its compiled initial values.
    const ItemState& state_of(int32_t rec) const { return *st[rec]; }
};

using TileHook = void (*)(const ItemRec&, ItemState&, Call&, int i);
using WordHook = void (*)(const ItemRec&, ItemState&, Call&);
// Replaces the whole Item.ApplyItemToScore (Scissors): it opens / closes its own steps
// with open_step / close_step (hooks_common.h).
using ApplyHook = void (*)(const ItemRec&, ItemState&, Call&);

struct HookEntry {
    std::string cls;
    TileHook tile = nullptr;
    WordHook word = nullptr;
    WordHook sub = nullptr;   // ApplySubmissionBonus: its own step after tile+word
    ApplyHook apply = nullptr;
};

// Registers a class; throws std::runtime_error on a duplicate class name.
int register_hooks(const char* cls, TileHook tile, WordHook word, WordHook sub = nullptr,
                   ApplyHook apply = nullptr);
const std::vector<HookEntry>& hook_table();
void register_all_batches();  // called once at module import

void register_batch1();
void register_batch2();
void register_batch3();
void register_batch4();
void register_batch5();
void register_batch6();

}  // namespace cws

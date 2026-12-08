#include <stdexcept>

#include "hooks.h"

namespace cws {

namespace {
std::vector<HookEntry>& table() {
    static std::vector<HookEntry> t;
    return t;
}
}  // namespace

int register_hooks(const char* cls, TileHook tile, WordHook word, WordHook sub, ApplyHook apply) {
    auto& t = table();
    for (const HookEntry& e : t)
        if (e.cls == cls) throw std::runtime_error(std::string("cws_native: duplicate hook class ") + cls);
    if (!tile && !word && !sub && !apply)
        throw std::runtime_error(std::string("cws_native: empty hook registration ") + cls);
    HookEntry e;
    e.cls = cls;
    e.tile = tile;
    e.word = word;
    e.sub = sub;
    e.apply = apply;
    t.push_back(e);
    return (int)t.size() - 1;
}

const std::vector<HookEntry>& hook_table() { return table(); }

void register_all_batches() {
    static bool done = false;
    if (done) return;
    done = true;
    register_batch1();
    register_batch2();
    register_batch3();
    register_batch4();
    register_batch5();
    register_batch6();
}

}  // namespace cws

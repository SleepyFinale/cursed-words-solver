// Native exact search (spec native/spec/search.md, its "Review corrections" applied).
//
// One call per deterministic ExactSearch.run (no deadline, no cancel): letter DFS,
// node-set DFS, tiers, the two passes, the accumulator pass, needs_check validation,
// shortlist, beam, scoring through the compiled plan (frame.h), rank, stable sort,
// _distinct and the limit.  Python (engine/native_search.py) builds every static table
// (movement, matchers, masks) exactly as engine/_jit.py does and gates every case this
// file does not reproduce; the GIL is released for the whole search and only taken back
// for a score call the native frame does not finish (the Python scorer then runs it).
#include "search.h"

#include <nanobind/nanobind.h>
#include <nanobind/stl/string.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>
#include <limits>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

#if defined(_MSC_VER) && !defined(__clang__)
#include <intrin.h>
#endif

#include "frame.h"
#include "plan.h"

// PyErr_GetRaisedException / PyErr_SetRaisedException are Python 3.12+; the project
// still supports 3.11, so fall back to the fetch / restore triple there.
static PyObject* cws_take_raised() {
#if PY_VERSION_HEX >= 0x030C0000
    return PyErr_GetRaisedException();
#else
    PyObject *t = nullptr, *v = nullptr, *tb = nullptr;
    PyErr_Fetch(&t, &v, &tb);
    PyErr_NormalizeException(&t, &v, &tb);
    if (v && tb) PyException_SetTraceback(v, tb);
    Py_XDECREF(t);
    Py_XDECREF(tb);
    return v;
#endif
}

static void cws_restore_raised(PyObject* v) {  // steals the reference
#if PY_VERSION_HEX >= 0x030C0000
    PyErr_SetRaisedException(v);
#else
    PyObject* t = (PyObject*)Py_TYPE(v);
    Py_INCREF(t);
    PyErr_Restore(t, v, PyException_GetTraceback(v));
#endif
}

namespace nb = nanobind;

namespace cws {
namespace {

constexpr int SMAX = 64;  // tiles per grid (paths are uint64 masks)

// ---- Python -> C++ helpers ---------------------------------------------------------
nb::object dget(const nb::dict& d, const char* k) {
    nb::str key(k);
    if (!d.contains(key)) throw std::invalid_argument(std::string("search: missing key ") + k);
    return nb::borrow(d[key]);
}
int64_t iget(const nb::dict& d, const char* k) { return nb::cast<int64_t>(dget(d, k)); }
uint64_t uget(const nb::dict& d, const char* k) { return nb::cast<uint64_t>(dget(d, k)); }
double fget(const nb::dict& d, const char* k) { return nb::cast<double>(dget(d, k)); }
bool bget(const nb::dict& d, const char* k) { return nb::cast<bool>(dget(d, k)); }

template <typename T>
std::vector<T> vec_of(nb::handle o, const char* what) {
    char* buf = nullptr;
    Py_ssize_t n = 0;
    if (!PyBytes_Check(o.ptr()) || PyBytes_AsStringAndSize(o.ptr(), &buf, &n) != 0)
        throw std::invalid_argument(std::string("search: not bytes: ") + what);
    if (n % (Py_ssize_t)sizeof(T)) throw std::invalid_argument(std::string("search: bad byte length: ") + what);
    std::vector<T> v((size_t)n / sizeof(T));
    if (n) std::memcpy(v.data(), buf, (size_t)n);
    return v;
}
template <typename T>
std::vector<T> vget(const nb::dict& d, const char* k) { return vec_of<T>(dget(d, k), k); }

inline uint64_t bit(int i) { return (uint64_t)1 << (unsigned)i; }
inline int clz32(uint32_t m) {
#if defined(_MSC_VER) && !defined(__clang__)
    unsigned long r;
    _BitScanReverse(&r, m);
    return 31 - (int)r;
#else
    return __builtin_clz(m);
#endif
}
inline int ctz32(uint32_t m) {
#if defined(_MSC_VER) && !defined(__clang__)
    unsigned long r;
    _BitScanForward(&r, m);
    return (int)r;
#else
    return __builtin_ctz(m);
#endif
}

// ---- trie (engine/trie.py CsrTrie; node ids BFS, children sorted by letter) ---------
struct SearchTrie {
    std::vector<int32_t> starts, counts, childs, parent;
    std::vector<uint8_t> code, is_word, letter;  // code = chars - 97 (0..25)
    int32_t N = 0, E = 0;

    SearchTrie(nb::bytes s, nb::bytes c, nb::bytes ch, nb::bytes cl, nb::bytes w) {
        starts = vec_of<int32_t>(s, "starts");
        counts = vec_of<int32_t>(c, "counts");
        std::vector<uint8_t> chars = vec_of<uint8_t>(ch, "chars");
        childs = vec_of<int32_t>(cl, "childs");
        is_word = vec_of<uint8_t>(w, "is_word");
        N = (int32_t)starts.size();
        E = (int32_t)chars.size();
        if (N < 1 || counts.size() != (size_t)N || is_word.size() != (size_t)N || childs.size() != (size_t)E)
            throw std::invalid_argument("SearchTrie: inconsistent array lengths");
        code.resize((size_t)E);
        parent.assign((size_t)N, -1);
        letter.assign((size_t)N, 0);
        for (int32_t n = 0; n < N; ++n) {
            int64_t a = starts[(size_t)n], k = counts[(size_t)n];
            if (a < 0 || k < 0 || a + k > E) throw std::invalid_argument("SearchTrie: bad edge slice");
            int prev = -1;
            for (int64_t e = a; e < a + k; ++e) {
                int cc = (int)chars[(size_t)e] - 97;
                if (cc < 0 || cc > 25 || cc <= prev) throw std::invalid_argument("SearchTrie: edge letters not a..z ascending");
                prev = cc;
                code[(size_t)e] = (uint8_t)cc;
                int32_t x = childs[(size_t)e];
                if (x <= n || x >= N || parent[(size_t)x] >= 0) throw std::invalid_argument("SearchTrie: not a BFS tree");
                parent[(size_t)x] = n;
                letter[(size_t)x] = (uint8_t)(cc + 97);
            }
        }
    }
    int32_t child(int32_t node, int cc) const {
        int32_t a = starts[(size_t)node], e = a + counts[(size_t)node];
        for (int32_t k = a; k < e; ++k) {
            int x = code[(size_t)k];
            if (x == cc) return childs[(size_t)k];
            if (x > cc) break;
        }
        return -1;
    }
    std::string spell(int32_t node) const {
        std::string out;
        while (node > 0) {
            out.push_back((char)letter[(size_t)node]);
            node = parent[(size_t)node];
        }
        std::reverse(out.begin(), out.end());
        return out;
    }
};

// ---- static tables ---------------------------------------------------------------------
struct Matcher {
    std::vector<uint8_t> wild;
    std::vector<uint32_t> mask;
    bool ngu = false;
};

struct Key {
    double d = 0;
    int64_t i = 0;
    int8_t inf = 0;
};

enum RankKind { RK_FLOAT = 0, RK_NEG = 1, RK_BULLSEYE = 2, RK_INT = 3, RK_RAW = 4 };

struct Cand {
    std::string p;
    int32_t w;
    Packet s;
    bool nd;
    Key k;
};

struct FEntry {
    std::string p;
    int32_t w;  // word id, -1 = "" (accumulator pass: validated later)
    uint8_t needs, alive;
};

// Insertion-ordered path -> word map with Python dict semantics.
struct FoundMap {
    std::vector<FEntry> v;
    std::unordered_map<std::string, int32_t> ix;
    size_t live = 0;
    int32_t find(const std::string& p) const {
        auto it = ix.find(p);
        return it == ix.end() ? -1 : it->second;
    }
    // setdefault: true when inserted
    bool add_new(const std::string& p, int32_t w, uint8_t needs = 0) {
        auto r = ix.try_emplace(p, (int32_t)v.size());
        if (!r.second) return false;
        v.push_back(FEntry{p, w, needs, 1});
        ++live;
        return true;
    }
    int32_t set(const std::string& p, int32_t w) {
        auto r = ix.try_emplace(p, (int32_t)v.size());
        if (!r.second) {
            v[(size_t)r.first->second].w = w;
            return r.first->second;
        }
        v.push_back(FEntry{p, w, 0, 1});
        ++live;
        return (int32_t)v.size() - 1;
    }
    void erase(int32_t i) {
        ix.erase(v[(size_t)i].p);
        v[(size_t)i].alive = 0;
        --live;
    }
};

struct Abort {
    const char* why;
};

// Interned trie-node sets with memoised transitions (engine/search.py NodeSets): a set
// depends only on its parent set and the tile matcher, so wildcard chains share sets.
// Sets are stored sorted (member order is irrelevant: only emptiness and the min word node
// are ever read, spec 6).
struct SetPool {
    const SearchTrie* t = nullptr;
    std::vector<int32_t> data;
    std::vector<size_t> off;
    std::vector<uint32_t> len;
    std::vector<int32_t> minw;
    std::unordered_map<uint64_t, std::vector<int32_t>> by_hash;
    std::unordered_map<uint64_t, int32_t> trans;
    std::vector<int32_t> scratch;
    int64_t adv_in = 0;

    void init(const SearchTrie* tr_) {
        t = tr_;
        int32_t z = 0;
        intern(&z, 1);  // id 0 = root set {0}
    }
    int32_t intern(const int32_t* v, size_t n) {
        uint64_t h = 1469598103934665603ull ^ (uint64_t)n;
        for (size_t i = 0; i < n; ++i) h = (h ^ (uint32_t)v[i]) * 1099511628211ull;
        auto& b = by_hash[h];
        for (int32_t id : b)
            if (len[(size_t)id] == n && std::memcmp(data.data() + off[(size_t)id], v, n * sizeof(int32_t)) == 0) return id;
        int32_t id = (int32_t)off.size();
        off.push_back(data.size());
        len.push_back((uint32_t)n);
        data.insert(data.end(), v, v + n);
        int32_t best = -1;
        for (size_t i = 0; i < n; ++i)
            if (t->is_word[(size_t)v[i]]) {
                best = v[i];
                break;  // sorted: the first word node is the smallest
            }
        minw.push_back(best);
        b.push_back(id);
        return id;
    }
    // set reachable from `id` through a tile with (wild, mask), or -1 (empty)
    int32_t step(int32_t id, bool wild, uint32_t mask) {
        const uint64_t key = ((uint64_t)(uint32_t)id << 27) | ((uint64_t)(wild ? 1 : 0) << 26) | (uint64_t)(mask & 0x3ffffffu);
        auto it = trans.find(key);
        if (it != trans.end()) return it->second;
        int32_t r = -1;
        if (t->E > 0 && (wild || mask)) {
            const size_t n = len[(size_t)id];
            adv_in += (int64_t)n;
            scratch.clear();
            const int32_t* in = data.data() + off[(size_t)id];
            if (wild) {
                for (size_t q = 0; q < n; ++q) {
                    int32_t a = t->starts[(size_t)in[q]], e = a + t->counts[(size_t)in[q]];
                    for (int32_t k = a; k < e; ++k) scratch.push_back(t->childs[(size_t)k]);
                }
            } else {
                const int hi = 31 - clz32(mask);
                for (size_t q = 0; q < n; ++q) {
                    int32_t a = t->starts[(size_t)in[q]], e = a + t->counts[(size_t)in[q]];
                    for (int32_t k = a; k < e; ++k) {
                        int c = t->code[(size_t)k];
                        if (c > hi) break;
                        if ((mask >> c) & 1u) scratch.push_back(t->childs[(size_t)k]);
                    }
                }
            }
            if (!scratch.empty()) {
                std::sort(scratch.begin(), scratch.end());
                r = intern(scratch.data(), scratch.size());
            }
        }
        trans.emplace(key, r);
        return r;
    }
};

struct Search {
    // inputs
    const SearchTrie* tr = nullptr;
    const SearchTrie* acc = nullptr;
    const Plan* P = nullptr;
    const Order* O = nullptr;
    int T = 0, D = 1;
    int64_t min_len = 1, max_len = 1;
    int kmax = 1;  // max(1, max_len): the kernels' clamp
    std::vector<int32_t> all_allowed;
    int NT = 1;
    std::vector<uint8_t> portal;
    std::vector<int64_t> moon_off, prim_off;
    std::vector<int32_t> moon_dat, prim_dat;
    std::vector<int64_t> inv_bit, vw_bit;
    Matcher m_base, m_super;
    std::vector<Matcher> m_vw;
    std::vector<uint8_t> is_num;
    std::vector<double> num_val;
    std::vector<int64_t> value;
    uint64_t pickup_mask = 0, path_bad_mask = 0;
    bool up_active = false;
    int64_t up_center = -1;
    bool two_pass = false, ngu_super = false, word_scored = false, two_wrongs = false;
    // params
    int64_t exhaustive_node_budget = 0, min_start_node_budget = 0, subset_path_budget = 0;
    int64_t max_exact_paths = 0, beam_fixed_width = 0;
    int rank_kind = RK_FLOAT;
    double rank_target = 0, rank_trunc = 0;
    bool distinct = true;
    uint64_t required_mask = 0;
    int64_t limit = 0;
    std::vector<std::string> queries;
    PyObject* cb = nullptr;  // plan.score_fast_value (borrowed; kept alive by the caller)
    // A BaseException that is no Exception (KeyboardInterrupt, SystemExit) raised by the
    // callback: re-raised by search_run instead of falling back (owned refs, or null).
    PyObject* pend_exc = nullptr;

    // words
    std::vector<std::string> words;
    std::unordered_map<std::string, int32_t> word_ids;
    std::unordered_map<int32_t, int32_t> node_word[2];
    std::vector<int64_t> wbits;  // per word id: word bits, -1 unknown

    // scratch
    uint8_t path[SMAX + 1];
    std::vector<int32_t> mvbuf;  // (SMAX + 1) * (T + 1)
    SetPool pool_main, pool_acc;

    // stats
    int64_t nodes = 0, n_scored = 0, n_native = 0, n_cb = 0, sub_nodes = 0, emits = 0, t_enum = 0, t_beam = 0, t_score = 0;
    bool exhaustive = true, beam_ran = false;
    size_t n_found = 0;

    // ---- words
    int32_t intern(std::string s) {
        auto r = word_ids.try_emplace(s, (int32_t)words.size());
        if (r.second) {
            words.push_back(std::move(s));
            wbits.push_back(-1);
        }
        return r.first->second;
    }
    int32_t word_of(int ti, int32_t node) {
        auto& m = node_word[ti];
        auto it = m.find(node);
        if (it != m.end()) return it->second;
        const SearchTrie* t = ti ? acc : tr;
        int32_t id = intern(t->spell(node));
        m.emplace(node, id);
        return id;
    }
    uint64_t word_bits(int32_t w) {
        if (w < 0 || queries.empty()) return 0;
        int64_t& b = wbits[(size_t)w];
        if (b < 0) {
            uint64_t x = 0;
            const std::string& s = words[(size_t)w];
            // native.word_bits: q in word.lower().split() == [word] (lowercase a..z, no spaces)
            for (size_t k = 0; k < queries.size(); ++k)
                if (!s.empty() && queries[k] == s) x |= bit((int)k);
            b = (int64_t)x;
        }
        return (uint64_t)b;
    }

    // ---- movement (search.md 3.1)
    int moves(int idx, uint64_t vis, int64_t tix, int32_t* out) const {
        int n = 0;
        const size_t tb = (size_t)tix;
        uint64_t got = 0;
        if (portal[tb * (size_t)T + (size_t)idx]) {
            for (int32_t j : all_allowed)
                if (!(vis & bit(j))) {
                    out[n++] = j;
                    got |= bit(j);
                }
        }
        const int64_t* mo = moon_off.data() + tb * (size_t)(T + 1);
        for (int64_t a = mo[idx]; a < mo[idx + 1]; ++a) {
            int32_t j = moon_dat[(size_t)a];
            if (!(vis & bit(j)) && !(got & bit(j))) {
                out[n++] = j;
                got |= bit(j);
            }
        }
        const int64_t* po = prim_off.data() + tb * (size_t)(T + 1);
        if (n) {
            for (int64_t a = po[idx]; a < po[idx + 1]; ++a) {
                int32_t j = prim_dat[(size_t)a];
                if (!(vis & bit(j)) && !(got & bit(j))) {
                    out[n++] = j;
                    got |= bit(j);
                }
            }
            return n;
        }
        for (int64_t a = po[idx]; a < po[idx + 1]; ++a) {
            int32_t j = prim_dat[(size_t)a];
            if (!(vis & bit(j))) out[n++] = j;
        }
        return n;
    }

    static size_t midx(int D_, int i, int d, int a) { return ((size_t)i * (size_t)D_ + (size_t)d) * 2 + (size_t)a; }

    uint64_t path_bits(const std::string& p) const {
        uint64_t b = 0;
        for (unsigned char c : p) b |= bit(c);
        return b;
    }
    int64_t path_tix(const std::string& p, const std::vector<int64_t>& bits) const {
        int64_t x = 0;
        for (unsigned char c : p) x |= bits[c];
        return x;
    }
    bool path_allowed(const std::string& p) const {
        uint64_t b = path_bits(p);
        if (up_active) {
            if (up_center < 0 || up_center >= T || !(b & bit((int)up_center))) return false;
        }
        return (b & path_bad_mask) == 0;
    }

    // ---- part_word / valid_word (search.md 6, C1)
    int32_t part_word(SetPool& pool, const Matcher& M, const std::string& p) {
        int64_t n = (int64_t)p.size();
        if (n < min_len || n > max_len) return -1;
        bool asc = true, hasl = false;
        double last = 0;
        for (unsigned char c : p)
            if (is_num[c]) {
                if (hasl && !(num_val[c] > last)) asc = false;
                last = num_val[c];
                hasl = true;
            }
        const int a = asc ? 1 : 0;
        int32_t sid = 0;
        for (int64_t i = 0; i < n; ++i) {
            size_t k = midx(D, (unsigned char)p[(size_t)i], (int)i, a);
            sid = pool.step(sid, M.wild[k] != 0, M.mask[k]);
            if (sid < 0) return -1;
        }
        return pool.minw[(size_t)sid];
    }
    int32_t valid_word(const std::string& p) {
        const Matcher& M = m_vw[(size_t)path_tix(p, vw_bit)];
        if (acc) {
            int32_t nd = part_word(pool_acc, M, p);
            if (nd >= 0) return word_of(1, nd);
        }
        int32_t nd = part_word(pool_main, M, p);
        return nd >= 0 ? word_of(0, nd) : -1;
    }

    // ---- letter DFS (search.md 9.1)
    struct LCtx {
        const SearchTrie* t;
        int ti;
        const Matcher* M;
        uint64_t pickup;
        int64_t budget;
        FoundMap* out;
    };
    void ldfs(LCtx& c, int idx, int32_t node, int depth, uint64_t vis, int64_t tix, double last, bool hasl, bool asc) {
        ++nodes;
        if (--c.budget < 0) return;
        const int len = depth + 1;
        const SearchTrie& t = *c.t;
        if (t.is_word[(size_t)node] && len >= min_len && (c.pickup == 0 || (vis & c.pickup))) {
            ++emits;
            std::string key((const char*)path, (size_t)len);
            if (c.out->find(key) < 0) c.out->add_new(key, word_of(c.ti, node));
        }
        if (len >= kmax) return;
        int32_t* mv = mvbuf.data() + (size_t)depth * (size_t)(T + 1);
        const int nm = moves(idx, vis, tix, mv);
        const Matcher& M = *c.M;
        for (int q = 0; q < nm; ++q) {
            const int nxt = mv[q];
            double nl = last;
            bool nh = hasl, na = asc;
            if (is_num[(size_t)nxt]) {
                na = asc && (!hasl || num_val[(size_t)nxt] > last);
                nl = num_val[(size_t)nxt];
                nh = true;
            }
            const size_t k = midx(D, nxt, len, (na || !M.ngu) ? 1 : 0);
            path[len] = (uint8_t)nxt;
            const uint64_t v2 = vis | bit(nxt);
            const int64_t t2 = tix | inv_bit[(size_t)nxt];
            if (M.wild[k]) {
                int32_t a = t.starts[(size_t)node], e = a + t.counts[(size_t)node];
                for (int32_t x = a; x < e; ++x) ldfs(c, nxt, t.childs[(size_t)x], len, v2, t2, nl, nh, na);
            } else {
                for (uint32_t m = M.mask[k]; m; m &= m - 1) {
                    int32_t ch = t.child(node, ctz32(m));
                    if (ch >= 0) ldfs(c, nxt, ch, len, v2, t2, nl, nh, na);
                }
            }
            if (c.budget < 0) return;
        }
    }
    // returns the final budget (exhaustive = >= 0)
    int64_t letter_dfs(const SearchTrie& t, int ti, const Matcher& M, const int32_t* starts, size_t ns, uint64_t pickup,
                       int64_t budget0, FoundMap& out) {
        LCtx c{&t, ti, &M, pickup, budget0, &out};
        for (size_t si = 0; si < ns; ++si) {
            const int i = starts[si];
            const size_t k = midx(D, i, 0, 1);
            path[0] = (uint8_t)i;
            const uint64_t v0 = bit(i);
            const int64_t t0 = inv_bit[(size_t)i];
            const double l0 = num_val[(size_t)i];
            const bool h0 = is_num[(size_t)i] != 0;
            if (M.wild[k]) {
                int32_t a = t.starts[0], e = a + t.counts[0];
                for (int32_t x = a; x < e; ++x) ldfs(c, i, t.childs[(size_t)x], 0, v0, t0, l0, h0, true);
            } else {
                for (uint32_t m = M.mask[k]; m; m &= m - 1) {
                    int32_t ch = t.child(0, ctz32(m));
                    if (ch >= 0) ldfs(c, i, ch, 0, v0, t0, l0, h0, true);
                }
            }
            if (c.budget < 0) break;
        }
        return c.budget;
    }

    // ---- subset DFS (search.md 9.2)
    struct SCtx {
        const Matcher* M;
        uint64_t pickup;
        int64_t budget;
        FoundMap* out;
    };
    void sdfs(SCtx& c, int idx, int32_t sid, int depth, uint64_t vis, int64_t tix, double last, bool hasl, bool asc) {
        ++sub_nodes;
        if (--c.budget < 0) return;
        const int len = depth + 1;
        if (len >= min_len && (c.pickup == 0 || (vis & c.pickup))) {
            int32_t best = pool_main.minw[(size_t)sid];
            if (best >= 0) {
                std::string key((const char*)path, (size_t)len);
                if (c.out->find(key) < 0) c.out->add_new(key, word_of(0, best));
            }
        }
        if (len >= kmax) return;
        int32_t* mv = mvbuf.data() + (size_t)depth * (size_t)(T + 1);
        const int nm = moves(idx, vis, tix, mv);
        const Matcher& M = *c.M;
        for (int q = 0; q < nm; ++q) {
            const int nxt = mv[q];
            double nl = last;
            bool nh = hasl, na = asc;
            if (is_num[(size_t)nxt]) {
                na = asc && (!hasl || num_val[(size_t)nxt] > last);
                nl = num_val[(size_t)nxt];
                nh = true;
            }
            const size_t k = midx(D, nxt, len, (na || !M.ngu) ? 1 : 0);
            int32_t s2 = pool_main.step(sid, M.wild[k] != 0, M.mask[k]);
            if (s2 < 0) continue;  // no budget charged (S:1153-1155)
            path[len] = (uint8_t)nxt;
            sdfs(c, nxt, s2, len, vis | bit(nxt), tix | inv_bit[(size_t)nxt], nl, nh, na);
            if (c.budget < 0) return;
        }
    }
    // returns complete
    bool subset_dfs(const Matcher& M, int start, uint64_t pickup, int64_t budget0, FoundMap& out) {
        SCtx c{&M, pickup, budget0, &out};
        const size_t k = midx(D, start, 0, 1);
        int32_t s0 = pool_main.step(0, M.wild[k] != 0, M.mask[k]);
        if (s0 >= 0) {
            path[0] = (uint8_t)start;
            sdfs(c, start, s0, 0, bit(start), inv_bit[(size_t)start], num_val[(size_t)start], is_num[(size_t)start] != 0,
                 true);
        }
        return c.budget >= 0;
    }

    // ---- tiers + passes (search.md 5.2, 5.3)
    bool tiers(const Matcher& M, uint64_t pickup, FoundMap& found) {
        const size_t n = all_allowed.size();
        const int64_t nn = (int64_t)std::max<size_t>(1, n);
        const int64_t per_start_nodes = std::max(min_start_node_budget, exhaustive_node_budget / nn);
        const int64_t fixed_paths = std::max(min_start_node_budget, subset_path_budget / nn);
        bool ex = true;
        for (size_t si = 0; si < n; ++si) {
            FoundMap part;
            int64_t b = letter_dfs(*tr, 0, M, &all_allowed[si], 1, pickup, per_start_nodes, part);
            if (b < 0) {
                FoundMap sub;
                bool complete = subset_dfs(M, all_allowed[si], pickup, fixed_paths, sub);
                for (FEntry& e : sub.v)
                    if (part.find(e.p) < 0) part.add_new(e.p, e.w);
                ex = ex && complete;
            }
            for (FEntry& e : part.v)
                if (found.find(e.p) < 0) found.add_new(e.p, e.w);
        }
        return ex;
    }

    // ---- scoring
    Key key_of(const Packet& s, int kind) const {
        Key k;
        int64_t ti = s.inf > 0 ? I64_MAX : (s.inf < 0 ? I64_MIN : s.v);
        k.i = ti;
        k.inf = s.inf;
        double x = (double)ti;
        switch (kind) {
            case RK_FLOAT: k.d = x; break;
            case RK_NEG: k.d = -x; break;
            case RK_BULLSEYE: k.d = (x == rank_trunc) ? 1e15 + x : -std::fabs(x - rank_target); break;
            default: break;
        }
        return k;
    }
    // a > b under kind
    static bool greater(const Key& a, const Key& b, int kind) {
        switch (kind) {
            case RK_INT: return a.i > b.i;
            case RK_RAW:
                if (a.inf != b.inf) return a.inf > b.inf;
                return a.inf == 0 && a.i > b.i;
            default: return a.d > b.d;
        }
    }
    int beam_kind() const { return rank_kind == RK_RAW ? RK_INT : rank_kind; }

    void score(const std::string& p, int32_t w, Packet* out, bool* nd) {
        int32_t buf[SMAX];
        const int n = (int)p.size();
        for (int i = 0; i < n; ++i) buf[i] = (unsigned char)p[(size_t)i];
        ++n_scored;
        int st = score_path(*P, *O, buf, n, word_bits(w), out, nd);
        if (st == S_OK) {
            ++n_native;
            return;
        }
        ++n_cb;
        // The frame cannot finish this call: the Python scorer runs it (search.md C7).
        nb::gil_scoped_acquire gil;
        PyObject* tup = PyTuple_New(n);
        if (!tup) throw Abort{"callback"};
        for (int i = 0; i < n; ++i) PyTuple_SET_ITEM(tup, i, PyLong_FromLong(buf[i]));
        const std::string ws = w >= 0 ? words[(size_t)w] : std::string();
        PyObject* wo = PyUnicode_FromStringAndSize(ws.data(), (Py_ssize_t)ws.size());
        PyObject* r = wo ? PyObject_CallFunctionObjArgs(cb, tup, wo, nullptr) : nullptr;
        Py_DECREF(tup);
        Py_XDECREF(wo);
        bool ok = false;
        if (r && PyTuple_Check(r) && PyTuple_GET_SIZE(r) == 2) {
            PyObject* s = PyTuple_GET_ITEM(r, 0);
            int t = PyObject_IsTrue(PyTuple_GET_ITEM(r, 1));
            if (t >= 0) {
                *nd = t != 0;
                if (PyLong_CheckExact(s)) {
                    int ovf = 0;
                    long long v = PyLong_AsLongLongAndOverflow(s, &ovf);
                    if (!ovf && !(v == -1 && PyErr_Occurred())) {
                        *out = Packet{(int64_t)v, 0};
                        ok = true;
                    }
                } else if (PyFloat_CheckExact(s)) {
                    double v = PyFloat_AS_DOUBLE(s);
                    if (std::isinf(v)) {
                        *out = Packet{0, (int8_t)(v > 0 ? 1 : -1)};
                        ok = true;
                    }
                }
            }
        }
        Py_XDECREF(r);
        if (!ok) {
            if (PyErr_Occurred() && !PyErr_ExceptionMatches(PyExc_Exception)) {
                pend_exc = cws_take_raised();  // Ctrl-C etc.: never swallowed
                throw Abort{"interrupt"};
            }
            PyErr_Clear();
            throw Abort{"callback"};
        }
    }

    // ---- beam (search.md 7, C8)
    struct BEnt {
        Key k;
        std::string p;
        int32_t sid;
    };
    void record(FoundMap& fb, std::vector<Cand>& bc, const std::string& p, int32_t sid, Packet s, bool nd) {
        if (fb.find(p) >= 0 || (int64_t)p.size() < min_len) return;
        int32_t mw = pool_main.minw[(size_t)sid];
        if (mw < 0) return;
        int32_t w;
        if (ngu_super || (path_bits(p) & pickup_mask))
            w = valid_word(p);
        else
            w = word_of(0, mw);
        if (w < 0 || words[(size_t)w].empty() || !path_allowed(p)) return;
        if (word_scored) score(p, w, &s, &nd);  // Michael's Book reads the word
        fb.add_new(p, w);
        bc.push_back(Cand{p, w, s, nd, Key{}});
    }
    void beam(FoundMap& fb, std::vector<Cand>& bc) {
        const int bk = beam_kind();
        const Matcher& M = m_super;
        std::vector<BEnt> cur, nxt;
        for (int32_t s : all_allowed) {
            const size_t k = midx(D, s, 0, 1);
            int32_t s0 = pool_main.step(0, M.wild[k] != 0, M.mask[k]);
            if (s0 < 0) continue;
            std::string p(1, (char)(uint8_t)s);
            Packet r;
            bool nd = false;
            score(p, -1, &r, &nd);
            record(fb, bc, p, s0, r, nd);
            cur.push_back(BEnt{key_of(r, bk), std::move(p), s0});
        }
        std::vector<int32_t> mv((size_t)T + 1);
        for (int64_t depth = 1; depth < max_len; ++depth) {
            nxt.clear();
            for (const BEnt& e : cur) {
                const uint64_t vis = path_bits(e.p);
                const int64_t tix = path_tix(e.p, inv_bit);
                const int nm = moves((unsigned char)e.p.back(), vis, tix, mv.data());
                for (int q = 0; q < nm; ++q) {
                    const int j = mv[q];
                    const size_t k = midx(D, j, (int)depth, 1);
                    int32_t s2 = pool_main.step(e.sid, M.wild[k] != 0, M.mask[k]);
                    if (s2 < 0) continue;
                    std::string qp = e.p;
                    qp.push_back((char)(uint8_t)j);
                    Packet r;
                    bool nd = false;
                    score(qp, -1, &r, &nd);
                    record(fb, bc, qp, s2, r, nd);
                    nxt.push_back(BEnt{key_of(r, bk), std::move(qp), s2});
                }
            }
            if (nxt.empty()) break;
            std::stable_sort(nxt.begin(), nxt.end(),
                             [bk](const BEnt& a, const BEnt& b) { return greater(a.k, b.k, bk); });
            if ((int64_t)nxt.size() > beam_fixed_width) nxt.resize((size_t)beam_fixed_width);
            std::swap(cur, nxt);
        }
    }

    // ---- shortlist (search.md 5.6)
    void shortlist(std::vector<std::pair<std::string, int32_t>>& items) {
        const size_t n = items.size();
        std::vector<std::pair<int64_t, int64_t>> proxy(n);
        for (size_t i = 0; i < n; ++i) {
            int64_t s = 0;
            for (unsigned char c : items[i].first) s += value[c];
            proxy[i] = {s, (int64_t)items[i].first.size()};
        }
        std::vector<int32_t> ranked(n);
        for (size_t i = 0; i < n; ++i) ranked[i] = (int32_t)i;
        std::stable_sort(ranked.begin(), ranked.end(), [&](int32_t a, int32_t b) { return proxy[(size_t)a] > proxy[(size_t)b]; });
        auto per_word_of = [&](bool rev) {
            std::unordered_set<int32_t> seen;
            std::vector<int32_t> out;
            for (size_t q = 0; q < n; ++q) {
                int32_t i = ranked[rev ? n - 1 - q : q];
                if (seen.insert(items[(size_t)i].second).second) out.push_back(i);
            }
            return out;
        };
        std::vector<std::vector<int32_t>> groups;
        const int64_t mep = max_exact_paths;
        auto head = [&](bool rev, int64_t cnt) {
            std::vector<int32_t> g;
            for (int64_t q = 0; q < cnt && q < (int64_t)n; ++q) g.push_back(ranked[rev ? n - 1 - (size_t)q : (size_t)q]);
            return g;
        };
        if (!two_wrongs) {
            groups.push_back(head(false, mep / 2));
            groups.push_back(per_word_of(false));
        } else {
            const int64_t q4 = mep / 4;
            groups.push_back(head(false, q4));
            groups.push_back(head(true, q4));
            groups.push_back(per_word_of(false));
            groups.push_back(per_word_of(true));
        }
        size_t mx = 0;
        for (auto& g : groups) mx = std::max(mx, g.size());
        FoundMap keep;
        for (size_t i = 0; i < mx; ++i)
            for (auto& g : groups)
                if (i < g.size() && (int64_t)keep.v.size() < mep) keep.add_new(items[(size_t)g[i]].first, items[(size_t)g[i]].second);
        std::vector<std::pair<std::string, int32_t>> out;
        out.reserve(keep.v.size());
        for (FEntry& e : keep.v) out.emplace_back(std::move(e.p), e.w);
        items.swap(out);
    }

    // ---- run (search.md 5)
    std::vector<Cand> run() {
        mvbuf.assign((size_t)(SMAX + 1) * (size_t)(T + 1), 0);
        pool_main.init(tr);
        if (acc) pool_acc.init(acc);
        auto clk = [] { return std::chrono::steady_clock::now(); };
        auto ns = [](std::chrono::steady_clock::time_point a, std::chrono::steady_clock::time_point b) {
            return (int64_t)std::chrono::duration_cast<std::chrono::nanoseconds>(b - a).count();
        };
        auto c0 = clk();
        FoundMap found;
        bool ex = tiers(m_base, 0, found);
        if (two_pass) {
            FoundMap extra;
            bool exb = tiers(m_super, pickup_mask, extra);
            for (FEntry& e : extra.v)
                if (found.find(e.p) < 0) found.add_new(e.p, e.w, 1);
            ex = ex && exb;
        }
        if (acc) {
            FoundMap a;
            letter_dfs(*acc, 1, m_super, all_allowed.data(), all_allowed.size(), 0, exhaustive_node_budget, a);
            for (FEntry& e : a.v) {
                int32_t i = found.set(e.p, -1);
                found.v[(size_t)i].needs = 1;
            }
        }
        if (ngu_super) {
            for (FEntry& e : found.v) {
                bool hasl = false;
                double last = 0;
                for (unsigned char c : e.p)
                    if (is_num[c]) {
                        if (hasl && num_val[c] <= last) e.needs = 1;
                        last = num_val[c];
                        hasl = true;
                    }
            }
        }
        exhaustive = ex;
        auto c1 = clk();
        t_enum = ns(c0, c1);
        n_found = found.live;
        FoundMap fb;
        std::vector<Cand> beam_c;
        if (!ex) {
            beam_ran = true;
            beam(fb, beam_c);
        }
        for (size_t i = 0; i < found.v.size(); ++i) {
            FEntry& e = found.v[i];
            if (!e.alive || !e.needs) continue;
            int32_t w = valid_word(e.p);
            if (w < 0)
                found.erase((int32_t)i);
            else
                e.w = w;
        }
        auto c2 = clk();
        t_beam = ns(c1, c2);
        std::vector<std::pair<std::string, int32_t>> items;
        items.reserve(found.live);
        for (FEntry& e : found.v)
            if (e.alive) items.emplace_back(std::move(e.p), e.w);
        found = FoundMap();
        if ((int64_t)items.size() > max_exact_paths) shortlist(items);
        std::vector<Cand> scored;
        scored.reserve(items.size() + beam_c.size());
        for (auto& it : items) {
            int32_t w = it.second;
            if (w < 0 || words[(size_t)w].empty()) {
                w = valid_word(it.first);
                if (w < 0 || words[(size_t)w].empty()) continue;
            }
            if (!path_allowed(it.first)) continue;
            Packet r;
            bool nd = false;
            score(it.first, w, &r, &nd);  // C5: always with the word
            scored.push_back(Cand{std::move(it.first), w, r, nd, Key{}});
        }
        if (!beam_c.empty()) {
            std::unordered_set<std::string> have;
            for (const Cand& c : scored) have.insert(c.p);
            for (Cand& c : beam_c)
                if (!have.count(c.p)) scored.push_back(std::move(c));
        }
        t_score = ns(c2, clk());
        const int fk = rank_kind;
        for (Cand& c : scored) c.k = key_of(c.s, fk);
        std::stable_sort(scored.begin(), scored.end(), [fk](const Cand& a, const Cand& b) { return greater(a.k, b.k, fk); });
        if (!distinct) {
            if (limit > 0 && (int64_t)scored.size() > limit) scored.resize((size_t)limit);
            return scored;
        }
        std::vector<Cand> out;
        std::unordered_set<int32_t> seen;
        for (Cand& c : scored) {
            if (seen.count(c.w)) continue;
            if (required_mask && (path_bits(c.p) & required_mask) != required_mask) continue;
            seen.insert(c.w);
            out.push_back(std::move(c));
            if (limit > 0 && (int64_t)out.size() >= limit) break;
        }
        return out;
    }
};

// ---- table loading --------------------------------------------------------------------
Matcher load_matcher(const nb::dict& d, const char* wk, const char* mk, const char* nk, size_t want) {
    Matcher m;
    m.wild = vec_of<uint8_t>(dget(d, wk), wk);
    std::vector<int64_t> mask = vec_of<int64_t>(dget(d, mk), mk);
    m.ngu = bget(d, nk);
    if (m.wild.size() != want || mask.size() != want) throw std::invalid_argument("search: matcher size");
    m.mask.resize(want);
    for (size_t i = 0; i < want; ++i) {
        if (mask[i] < 0 || mask[i] >= ((int64_t)1 << 26)) throw std::invalid_argument("search: matcher mask");
        m.mask[i] = (uint32_t)mask[i];
    }
    return m;
}
Matcher load_matcher_obj(nb::handle w, nb::handle mk, bool ngu, size_t want) {
    Matcher m;
    m.wild = vec_of<uint8_t>(w, "vw_wild");
    std::vector<int64_t> mask = vec_of<int64_t>(mk, "vw_mask");
    m.ngu = ngu;
    if (m.wild.size() != want || mask.size() != want) throw std::invalid_argument("search: vw matcher size");
    m.mask.resize(want);
    for (size_t i = 0; i < want; ++i) {
        if (mask[i] < 0 || mask[i] >= ((int64_t)1 << 26)) throw std::invalid_argument("search: matcher mask");
        m.mask[i] = (uint32_t)mask[i];
    }
    return m;
}

bool pow2(int64_t x) { return x >= 1 && (x & (x - 1)) == 0; }

void load(Search& S, const nb::dict& d) {
    S.T = (int)iget(d, "T");
    S.D = (int)iget(d, "D");
    S.min_len = iget(d, "min_len");
    S.max_len = iget(d, "max_len");
    const int T = S.T;
    if (T < 0 || T > SMAX || S.D < 1 || S.D > 4096) throw std::invalid_argument("search: T/D");
    if (S.max_len < 1 || S.D != (int)std::max<int64_t>(1, S.max_len)) throw std::invalid_argument("search: D != max_len");
    S.kmax = S.D;
    S.all_allowed = vget<int32_t>(d, "all_allowed");
    for (int32_t j : S.all_allowed)
        if (j < 0 || j >= T) throw std::invalid_argument("search: all_allowed");
    S.NT = (int)iget(d, "NT");
    if (!pow2(S.NT) || S.NT > 32) throw std::invalid_argument("search: NT");
    S.portal = vget<uint8_t>(d, "portal");
    S.moon_off = vget<int64_t>(d, "moon_off");
    S.moon_dat = vget<int32_t>(d, "moon_dat");
    S.prim_off = vget<int64_t>(d, "prim_off");
    S.prim_dat = vget<int32_t>(d, "prim_dat");
    const size_t NTs = (size_t)S.NT;
    if (S.portal.size() != NTs * (size_t)T || S.moon_off.size() != NTs * (size_t)(T + 1) ||
        S.prim_off.size() != NTs * (size_t)(T + 1))
        throw std::invalid_argument("search: movement table size");
    auto chk_csr = [&](const std::vector<int64_t>& off, const std::vector<int32_t>& dat) {
        for (size_t tb = 0; tb < NTs; ++tb)
            for (int i = 0; i < T; ++i) {
                int64_t a = off[tb * (size_t)(T + 1) + (size_t)i], b = off[tb * (size_t)(T + 1) + (size_t)i + 1];
                if (a < 0 || b < a || b > (int64_t)dat.size()) throw std::invalid_argument("search: csr offsets");
            }
        for (int32_t j : dat)
            if (j < 0 || j >= T) throw std::invalid_argument("search: csr data");
    };
    chk_csr(S.moon_off, S.moon_dat);
    chk_csr(S.prim_off, S.prim_dat);
    S.inv_bit = vget<int64_t>(d, "inv_bit");
    S.vw_bit = vget<int64_t>(d, "vw_bit");
    if (S.inv_bit.size() != (size_t)T || S.vw_bit.size() != (size_t)T) throw std::invalid_argument("search: bit tables");
    // path tix index: inv_bit / vw_bit pad to 256 entries (index by tile byte)
    const size_t want = (size_t)T * (size_t)S.D * 2;
    S.m_base = load_matcher(d, "base_wild", "base_mask", "base_ngu", want);
    S.m_super = load_matcher(d, "super_wild", "super_mask", "super_ngu", want);
    nb::list vw_w = nb::cast<nb::list>(dget(d, "vw_wild"));
    nb::list vw_m = nb::cast<nb::list>(dget(d, "vw_mask"));
    nb::list vw_n = nb::cast<nb::list>(dget(d, "vw_ngu"));
    const size_t NV = nb::len(vw_w);
    if (!pow2((int64_t)NV) || NV > 32 || nb::len(vw_m) != NV || nb::len(vw_n) != NV)
        throw std::invalid_argument("search: vw tables");
    for (size_t k = 0; k < NV; ++k) S.m_vw.push_back(load_matcher_obj(vw_w[k], vw_m[k], nb::cast<bool>(vw_n[k]), want));
    for (int i = 0; i < T; ++i) {
        if (S.inv_bit[(size_t)i] < 0 || S.inv_bit[(size_t)i] >= S.NT) throw std::invalid_argument("search: inv_bit");
        if (S.vw_bit[(size_t)i] < 0 || S.vw_bit[(size_t)i] >= (int64_t)NV) throw std::invalid_argument("search: vw_bit");
    }
    S.inv_bit.resize(256, 0);
    S.vw_bit.resize(256, 0);
    S.is_num = vget<uint8_t>(d, "is_num");
    S.num_val = vget<double>(d, "num_val");
    S.value = vget<int64_t>(d, "value");
    if (S.is_num.size() != (size_t)T || S.num_val.size() != (size_t)T || S.value.size() != (size_t)T)
        throw std::invalid_argument("search: per-tile arrays");
    for (int64_t v : S.value)
        if (v > ((int64_t)1 << 55) || v < -((int64_t)1 << 55)) throw std::invalid_argument("search: tile value range");
    S.is_num.resize(256, 0);
    S.num_val.resize(256, 0.0);
    S.value.resize(256, 0);
    S.pickup_mask = uget(d, "pickup_mask");
    S.path_bad_mask = uget(d, "path_bad_mask");
    S.up_active = bget(d, "up_active");
    S.up_center = iget(d, "up_center");
    S.two_pass = bget(d, "two_pass");
    S.ngu_super = bget(d, "ngu_super");
    S.word_scored = bget(d, "word_scored");
    S.two_wrongs = bget(d, "two_wrongs");
    S.exhaustive_node_budget = iget(d, "exhaustive_node_budget");
    S.min_start_node_budget = iget(d, "min_start_node_budget");
    S.subset_path_budget = iget(d, "subset_path_budget");
    S.max_exact_paths = iget(d, "max_exact_paths");
    S.beam_fixed_width = iget(d, "beam_fixed_width");
    if (S.exhaustive_node_budget < 0 || S.min_start_node_budget < 0 || S.subset_path_budget < 0 ||
        S.max_exact_paths < 0 || S.beam_fixed_width < 0)
        throw std::invalid_argument("search: negative budget");
    S.rank_kind = (int)iget(d, "rank_kind");
    if (S.rank_kind < RK_FLOAT || S.rank_kind > RK_RAW) throw std::invalid_argument("search: rank kind");
    S.rank_target = fget(d, "rank_target");
    if (!std::isfinite(S.rank_target)) throw std::invalid_argument("search: rank target");
    S.rank_trunc = std::trunc(S.rank_target);
    S.distinct = bget(d, "distinct");
    S.required_mask = uget(d, "required_mask");
    S.limit = iget(d, "limit");
}

PyObject* g_plan_type = nullptr;  // cws_native.Plan (strong ref, never released)

nb::tuple search_run(nb::handle trie, nb::handle acc_trie, nb::dict tables, nb::handle plan, int order,
                     nb::list queries, nb::object cb) {
    Search S;
    if (!nb::isinstance<SearchTrie>(trie)) throw nb::type_error("search_run: trie must be a SearchTrie");
    S.tr = nb::inst_ptr<SearchTrie>(trie);
    if (!acc_trie.is_none()) {
        if (!nb::isinstance<SearchTrie>(acc_trie)) throw nb::type_error("search_run: acc_trie must be a SearchTrie");
        S.acc = nb::inst_ptr<SearchTrie>(acc_trie);
    }
    if (!g_plan_type || (PyObject*)Py_TYPE(plan.ptr()) != g_plan_type) throw nb::type_error("search_run: plan must be a cws_native.Plan");
    // module.cpp's NativePlan holds `Plan P` as its first member (no base, no vtable).
    S.P = reinterpret_cast<const Plan*>(nb::inst_ptr<void>(plan));
    // Layout guard: the Plan read through that pointer must agree with the Plan's own
    // accessors (they go through NativePlan::P); a moved member fails here, not silently.
    if (nb::cast<size_t>(plan.attr("n_orders")) != S.P->orders.size() ||
        nb::cast<size_t>(plan.attr("n_items")) != S.P->items.size() ||
        nb::cast<size_t>(plan.attr("n_prev_words")) != S.P->prev_words.size())
        throw nb::type_error("search_run: cws_native.Plan layout differs (NativePlan::P must be first)");
    if (order < 0 || (size_t)order >= S.P->orders.size()) throw std::invalid_argument("search_run: bad order");
    S.O = S.P->orders[(size_t)order].get();
    for (nb::handle q : queries) S.queries.push_back(nb::cast<std::string>(q));
    if (S.queries.size() > 64) throw std::invalid_argument("search_run: queries");
    S.cb = cb.ptr();
    load(S, tables);
    if (S.T != S.P->n_tiles) throw std::invalid_argument("search_run: tile count differs from the plan");
    std::vector<Cand> out;
    const char* why = nullptr;
    {
        nb::gil_scoped_release rel;
        try {
            out = S.run();
        } catch (const Abort& a) {
            why = a.why;
        } catch (const std::bad_alloc&) {
            why = "bad_alloc";
        }
    }
    nb::dict stats;
    stats["nodes"] = S.nodes;
    stats["paths"] = (int64_t)S.n_found;
    stats["exhaustive"] = S.exhaustive;
    stats["beam"] = S.beam_ran;
    stats["scored"] = S.n_scored;
    stats["native_scored"] = S.n_native;
    stats["python_scored"] = S.n_cb;
    stats["enum_ns"] = S.t_enum;
    stats["sub_nodes"] = S.sub_nodes;
    stats["adv_in"] = S.pool_main.adv_in + S.pool_acc.adv_in;
    stats["sets"] = (int64_t)S.pool_main.off.size();
    stats["emits"] = S.emits;
    stats["beam_ns"] = S.t_beam;
    stats["score_loop_ns"] = S.t_score;
    if (S.pend_exc) {
        cws_restore_raised(S.pend_exc);
        S.pend_exc = nullptr;
        throw nb::python_error();
    }
    if (why) return nb::make_tuple(1, nb::str(why), nb::none(), stats);
    PyObject* lst = PyList_New((Py_ssize_t)out.size());
    if (!lst) throw nb::python_error();
    nb::object keep = nb::steal(lst);
    for (size_t i = 0; i < out.size(); ++i) {
        const Cand& c = out[i];
        PyObject* pt = PyTuple_New((Py_ssize_t)c.p.size());
        for (size_t q = 0; q < c.p.size(); ++q) PyTuple_SET_ITEM(pt, (Py_ssize_t)q, PyLong_FromLong((unsigned char)c.p[q]));
        const std::string& ws = c.w >= 0 ? S.words[(size_t)c.w] : std::string();
        PyObject* w = PyUnicode_FromStringAndSize(ws.data(), (Py_ssize_t)ws.size());
        PyObject* s = c.s.inf ? PyFloat_FromDouble(c.s.inf > 0 ? HUGE_VAL : -HUGE_VAL) : PyLong_FromLongLong(c.s.v);
        PyObject* nd = c.nd ? Py_True : Py_False;
        Py_INCREF(nd);
        PyObject* t = PyTuple_New(4);
        PyTuple_SET_ITEM(t, 0, pt);
        PyTuple_SET_ITEM(t, 1, w);
        PyTuple_SET_ITEM(t, 2, s);
        PyTuple_SET_ITEM(t, 3, nd);
        PyList_SET_ITEM(lst, (Py_ssize_t)i, t);
    }
    return nb::make_tuple(0, nb::str(""), keep, stats);
}

}  // namespace

void bind_search(nb::module_& m) {
    g_plan_type = m.attr("Plan").ptr();
    Py_INCREF(g_plan_type);
    m.attr("SEARCH_VERSION") = 1;
    nb::class_<SearchTrie>(m, "SearchTrie")
        .def(nb::init<nb::bytes, nb::bytes, nb::bytes, nb::bytes, nb::bytes>(), nb::arg("starts"), nb::arg("counts"),
             nb::arg("chars"), nb::arg("childs"), nb::arg("is_word"))
        .def_ro("N", &SearchTrie::N)
        .def_ro("E", &SearchTrie::E);
    m.def("search_run", &search_run, nb::arg("trie"), nb::arg("acc_trie").none(), nb::arg("tables"), nb::arg("plan"),
          nb::arg("order"), nb::arg("queries"), nb::arg("score_cb"),
          "Deterministic ExactSearch.run + _distinct (spec native/spec/search.md). Returns "
          "(status, reason, candidates, stats): status 0 with [(path, word, score, nondet)], else 1 = FALLBACK.");
}

}  // namespace cws

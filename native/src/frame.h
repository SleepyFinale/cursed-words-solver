#pragma once

#include <cstdint>

#include "plan.h"

namespace cws {

// Scores one path (calc._score_fast F1-F15).  Returns S_OK and sets *out / *nd, or a
// Status code meaning "finish this call in Python".  Thread-safe (thread-local scratch)
// as long as the plan is not mutated concurrently.
struct Call;
// F1 + F2 only (path facts, selections) into c; S_OK or a Status.  Exposed for the
// selection parity test (cws_native.Plan.debug_selections).
int prepare_call(const Plan& P, const int32_t* path, int n, Call& c);

int score_path(const Plan& P, const Order& O, const int32_t* path, int n, uint64_t word_bits,
               Packet* out, bool* nd);

// State check mode (tests, cws_native.set_state_check): non-stateful records also get a
// per-call copy, and a call whose hooks changed one returns S_STATE_WRITE.
void set_state_check(bool on);
bool state_check();

}  // namespace cws

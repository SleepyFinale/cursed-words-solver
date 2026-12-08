// Native exact search (spec native/spec/search.md): one call per deterministic
// ExactSearch.run, scoring through the compiled plan (frame.h) in C++.
#pragma once

#include <nanobind/nanobind.h>

namespace cws {

// Registers cws_native.SearchTrie and cws_native.search_run (called from module.cpp
// after cws_native.Plan is bound).
void bind_search(nanobind::module_& m);

}  // namespace cws

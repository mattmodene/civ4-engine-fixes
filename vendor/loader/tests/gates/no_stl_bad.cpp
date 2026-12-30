// tests/gates/no_stl_bad.cpp
//
// Purpose: the planted violation of check-no-stl (docs/coding-standard.md, rule 5): an include of a
//          standard container header and a use of it. Never compiled; make selftest-gates reads it.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <vector>

std::vector<int> g_planted;

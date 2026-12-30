// tests/gates/no_stl_good.cpp
//
// Purpose: the clean control of check-no-stl: only allow-listed headers and std:: names, and the
//          banned words in a comment and a string, which the gate ignores (<vector>, std::string).
//          Never compiled; make selftest-gates reads it.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <stddef.h>
#include <array>
#include <span>
#include <optional>

static const char kNote[] = "std::vector and #include <iostream> in a string";
std::array<uint8_t, 4> g_control = {};

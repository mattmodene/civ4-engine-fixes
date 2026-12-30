// tests/loader-hosted/c2c_test_builds.inc
//
// Purpose: the read builds of the loader-hosted test of the C2C latitude adapter (adapters/c2c/latitude/builds.cpp includes it,
//          inside its anonymous namespace, instead of the shipped values when the test names it). The read build is the fixture's
//          fake mod DLL (loader tests/native/pe_builder.h), so a run of the adapter over it logs `coverage=read`. No shipped build is
//          in it.
// Authors: Matt Modene (@mattmodene)

constexpr CivmlScopeIdentity kReadTable[] = {
    identity::from_text("12345678-9ABC-DEF0-0123-456789ABCDEF", 7),
};

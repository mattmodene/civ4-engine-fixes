// tests/native/testkit.h
//
// Purpose: the smallest test runner the native tests need, in one header: named
//          test functions, TK_CHECK and TK_CHECK_EQ, a failure count and an exit
//          status. Chosen over doctest, Catch2 and GoogleTest because CML-003
//          item 10 prefers no third-party code where an in-house piece is small,
//          and because nothing here needs more than checks and a summary.
//          Deterministic by construction: tests run in the order they are listed
//          in main(), share no state, and use no clock or random source.
//          Replaceable: a test is a plain `void fn()` using TK_CHECK, so moving to
//          another runner is a mechanical change.
// Authors: Matt Modene (@mattmodene)
//
// Use:
//   static void test_something() { TK_CHECK(1 + 1 == 2); TK_CHECK_EQ(a, b); }
//   int main() { TK_RUN(test_something); return tk_finish(); }
//
// Build with the host compiler under ASan and UBSan (mk/native-test.mk); a finding
// aborts the process, which fails the test run.

#ifndef CIVML_TESTS_NATIVE_TESTKIT_H
#define CIVML_TESTS_NATIVE_TESTKIT_H

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct TkState {
    int tests;
    int checks;
    int failed_checks;
    int failed_tests;
    int current_failed;   // failures in the running test
    int expecting;        // > 0: the next failures are expected (a test of a failing check); they are caught, not counted
    int caught;           // failures caught while expecting
};

inline TkState& tk_state() {
    static TkState s = {0, 0, 0, 0, 0, 0, 0};
    return s;
}

inline void tk_fail(const char* file, int line, const char* what) {
    TkState& s = tk_state();
    if (s.expecting > 0) {
        // A test that proves a check fails: the failure is its subject, not a result, so it is not printed as FAIL.
        ++s.caught;
        printf("  caught (expected by the test) %s:%d: %s\n", file, line, what);
        return;
    }
    ++s.failed_checks;
    ++s.current_failed;
    printf("  FAIL %s:%d: %s\n", file, line, what);
}

inline void tk_check(bool ok, const char* file, int line, const char* expr) {
    ++tk_state().checks;
    if (!ok) {
        tk_fail(file, line, expr);
    }
}

// Compared and printed in 128 bits, so a uint64 above 2^63, a pointer or a mixed
// signed/unsigned pair is neither truncated nor reinterpreted.
__extension__ typedef __int128 TkWide;

inline void tk_format_wide(char* out, size_t cap, TkWide v) {
    if (v < 0) {
        snprintf(out, cap, "%lld", static_cast<long long>(v));
    } else {
        snprintf(out, cap, "%llu (0x%llx)", static_cast<unsigned long long>(v), static_cast<unsigned long long>(v));
    }
}

inline void tk_check_eq(TkWide a, TkWide b, const char* file, int line, const char* ea, const char* eb) {
    ++tk_state().checks;
    if (a != b) {
        char got[64];
        char want[64];
        char text[512];   // 2 x 100 (the operand texts, truncated by design) + 2 x 63 + the literals
        tk_format_wide(got, sizeof got, a);
        tk_format_wide(want, sizeof want, b);
        snprintf(text, sizeof text, "%.100s == %.100s  (got %s, want %s)", ea, eb, got, want);
        tk_fail(file, line, text);
    }
}

// CIVML_TEST_FILTER=text runs only the tests whose name contains text;
// CIVML_TEST_LIST=1 prints the names and runs nothing.
inline void tk_run(const char* name, void (*fn)()) {
    TkState& s = tk_state();
    const char* filter = getenv("CIVML_TEST_FILTER");
    if (getenv("CIVML_TEST_LIST") != nullptr) {
        printf("%s\n", name);
        return;
    }
    if (filter != nullptr && strstr(name, filter) == nullptr) {
        return;
    }
    // Printed first and flushed, so a sanitizer abort still names the test it died in.
    printf("run   %s\n", name);
    fflush(stdout);
    s.current_failed = 0;
    ++s.tests;
    fn();
    if (s.current_failed != 0) {
        ++s.failed_tests;
        printf("FAIL  %s\n", name);
    } else {
        printf("ok    %s\n", name);
    }
}

inline int tk_finish() {
    const TkState& s = tk_state();
    printf("%d test(s), %d check(s), %d failed check(s) in %d failed test(s)\n", s.tests, s.checks,
           s.failed_checks, s.failed_tests);
    if (getenv("CIVML_TEST_LIST") != nullptr) {
        return 0;
    }
    return (s.failed_tests == 0 && s.tests > 0) ? 0 : 1;
}

#define TK_CHECK(cond) tk_check((cond), __FILE__, __LINE__, #cond)
#define TK_CHECK_EQ(a, b) \
    tk_check_eq(static_cast<TkWide>(a), static_cast<TkWide>(b), __FILE__, __LINE__, #a, #b)
#define TK_RUN(fn) tk_run(#fn, fn)

#endif  // CIVML_TESTS_NATIVE_TESTKIT_H

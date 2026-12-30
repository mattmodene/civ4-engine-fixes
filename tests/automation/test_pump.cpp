// tests/automation/test_pump.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of the automation module's menu pump (modules/automation/core/pump.h)
//          against a fake port: what one tick does (the session gate first, then `python_call` with the console's two names
//          and the import flag, and only those), what each refusal leads to (one log line per reason until an answer, a
//          first retry at the next tick and then a doubling delay up to the ceiling, the wrap of the 32-bit clock), that a
//          disabled module is left alone for good.
// Authors: Matt Modene (@mattmodene)

#include <stdio.h>
#include <string.h>

#include "modules/automation/core/pump.h"
#include "vendor/loader/tests/native/testkit.h"

using namespace civ4cef::automation;

namespace {

struct Fake {
    CivmlStatus gate_status = CIVML_OK;
    uint32_t    gate_verdict = CIVML_GATE_ACTIVE;
    uint32_t    gate_kind = CIVML_SESSION_SINGLE;
    CivmlStatus call_status = CIVML_OK;
    uint32_t    gate_calls = 0;
    uint32_t    call_calls = 0;
    char        last_module[80] = {};
    char        last_function[80] = {};
    uint32_t    last_flags = 0xFFFFFFFFu;
    uint32_t    log_count = 0;
    uint32_t    last_level = 0;
    char        lines[8][128] = {};

    static CivmlStatus gate(void* c, uint32_t* verdict, uint32_t* kind) {
        Fake* f = static_cast<Fake*>(c);
        ++f->gate_calls;
        *verdict = f->gate_verdict;
        *kind = f->gate_kind;
        return f->gate_status;
    }
    static CivmlStatus call(void* c, const char* m, const char* fn, uint32_t flags, int32_t* result) {
        Fake* f = static_cast<Fake*>(c);
        ++f->call_calls;
        strncpy(f->last_module, m, sizeof f->last_module - 1);
        strncpy(f->last_function, fn, sizeof f->last_function - 1);
        f->last_flags = flags;
        *result = 0;
        return f->call_status;
    }
    static void log(void* c, uint32_t level, const char* text) {
        Fake* f = static_cast<Fake*>(c);
        if (f->log_count < 8) {
            strncpy(f->lines[f->log_count], text, sizeof f->lines[0] - 1);
        }
        ++f->log_count;
        f->last_level = level;
    }
    PumpPort port() { return PumpPort{this, &Fake::gate, &Fake::call, &Fake::log}; }
};

bool has_line(const Fake& f, const char* needle) {
    for (uint32_t i = 0; i < f.log_count && i < 8; ++i) {
        if (strstr(f.lines[i], needle) != nullptr) {
            return true;
        }
    }
    return false;
}

void test_a_tick_asks_the_gate_then_calls_the_console_by_name() {
    Fake f;
    MenuPump p;
    p.attach(f.port());
    p.tick(1000);
    TK_CHECK_EQ(f.gate_calls, 1u);
    TK_CHECK_EQ(f.call_calls, 1u);
    TK_CHECK(strcmp(f.last_module, "AgentRepl") == 0);
    TK_CHECK(strcmp(f.last_function, "onMenuTick") == 0);
    TK_CHECK_EQ(f.last_flags, static_cast<uint32_t>(CIVML_PYCALL_IMPORT));   // the import flag and no other bit
    TK_CHECK_EQ(p.answers(), 1u);
    TK_CHECK(has_line(f, "menu-pump answered calls=1"));
}

void test_the_gate_is_read_on_every_tick_before_every_call_and_the_answer_is_logged_once() {
    Fake f;
    MenuPump p;
    p.attach(f.port());
    for (uint32_t i = 0; i < 20; ++i) {
        p.tick(1000 + i * 250);
    }
    TK_CHECK_EQ(f.gate_calls, 20u);   // never kept: the loader's verdict changes only when the module asks
    TK_CHECK_EQ(p.gate_reads(), 20u);
    TK_CHECK_EQ(f.call_calls, 20u);
    TK_CHECK_EQ(f.log_count, 1u);
}

void test_a_network_or_pbem_game_never_reaches_python_and_is_logged_once_with_its_kind() {
    const uint32_t kinds[] = {CIVML_SESSION_MULTI, CIVML_SESSION_PBEM};
    for (uint32_t k : kinds) {
        Fake f;
        f.gate_verdict = CIVML_GATE_INERT;
        f.gate_kind = k;
        MenuPump p;
        p.attach(f.port());
        for (uint32_t i = 0; i < 6; ++i) {
            p.tick(1000 + i * 100000);   // far apart: every tick is due
        }
        TK_CHECK_EQ(f.call_calls, 0u);
        TK_CHECK_EQ(f.gate_calls, 6u);
        TK_CHECK_EQ(f.log_count, 1u);
        char needle[48];
        snprintf(needle, sizeof needle, "reason=gate-inert kind=%u", k);
        TK_CHECK(has_line(f, needle));
    }
}

// The menu's open question, answered in the log: a game that could not answer is its own word, with the kind.
void test_an_unknown_game_is_its_own_reason_and_never_reaches_python() {
    Fake f;
    f.gate_verdict = CIVML_GATE_INERT;
    f.gate_kind = CIVML_SESSION_UNKNOWN;
    MenuPump p;
    p.attach(f.port());
    for (uint32_t i = 0; i < 4; ++i) {
        p.tick(1000 + i * 100000);
    }
    TK_CHECK_EQ(f.call_calls, 0u);
    TK_CHECK_EQ(f.log_count, 1u);
    TK_CHECK(has_line(f, "menu-pump refused reason=gate-unknown kind=0 status=0"));
    TK_CHECK_EQ(f.last_level, static_cast<uint32_t>(CIVML_LOG_WARN));
}

// AUT-001: the loader answers `active` for a network, PBEM or unknown session whenever the user sets `multiplayer=on`, so the
// module refuses on the kind itself, whatever the verdict says. Single and hotseat are the only kinds that go on.
void test_an_active_verdict_for_a_network_pbem_or_unknown_kind_is_still_refused_by_kind() {
    const uint32_t kinds[] = {CIVML_SESSION_MULTI, CIVML_SESSION_PBEM, CIVML_SESSION_UNKNOWN};
    for (uint32_t k : kinds) {
        Fake f;
        f.gate_verdict = CIVML_GATE_ACTIVE;
        f.gate_kind = k;
        MenuPump p;
        p.attach(f.port());
        for (uint32_t i = 0; i < 6; ++i) {
            p.tick(1000 + i * 100000);
        }
        TK_CHECK_EQ(f.call_calls, 0u);
        TK_CHECK_EQ(p.calls(), 0u);
        TK_CHECK_EQ(f.gate_calls, 6u);
        TK_CHECK_EQ(f.log_count, 1u);
        char needle[64];
        snprintf(needle, sizeof needle, "reason=gate-kind kind=%u", k);
        TK_CHECK(has_line(f, needle));
        TK_CHECK_EQ(f.last_level, static_cast<uint32_t>(CIVML_LOG_WARN));
    }
}

void test_an_active_verdict_for_a_single_or_hotseat_kind_calls() {
    const uint32_t kinds[] = {CIVML_SESSION_SINGLE, CIVML_SESSION_HOTSEAT};
    for (uint32_t k : kinds) {
        Fake f;
        f.gate_verdict = CIVML_GATE_ACTIVE;
        f.gate_kind = k;
        MenuPump p;
        p.attach(f.port());
        p.tick(1000);
        TK_CHECK_EQ(f.call_calls, 1u);
        TK_CHECK_EQ(p.answers(), 1u);
        TK_CHECK(!has_line(f, "gate-kind"));
    }
}

void test_a_failed_gate_read_is_a_refusal_and_not_an_end() {
    Fake f;
    f.gate_status = CIVML_ERR_PHASE;
    MenuPump p;
    p.attach(f.port());
    p.tick(1000);
    TK_CHECK_EQ(f.call_calls, 0u);
    TK_CHECK(has_line(f, "reason=gate-refused status=3"));
    TK_CHECK(!p.stopped());
    f.gate_status = CIVML_OK;
    p.tick(1001);   // the first refusal is retried at the next tick
    TK_CHECK_EQ(p.answers(), 1u);
}

void test_each_refusal_status_has_its_word_and_one_line() {
    struct Row { CivmlStatus st; const char* word; uint32_t level; } rows[] = {
        {CIVML_ERR_PHASE, "bridge-not-ready", CIVML_LOG_INFO},
        {CIVML_ERR_LOADER_LOCK, "loader-lock", CIVML_LOG_INFO},
        {CIVML_ERR_UNSUPPORTED, "bridge-unsupported", CIVML_LOG_WARN},
        {CIVML_ERR_NOT_FOUND, "console-not-found", CIVML_LOG_WARN},
        {CIVML_ERR_PYTHON, "console-raised", CIVML_LOG_WARN},
        {CIVML_ERR_ARGUMENT, "refused", CIVML_LOG_WARN},
    };
    for (const Row& r : rows) {
        Fake f;
        f.call_status = r.st;
        MenuPump p;
        p.attach(f.port());
        p.tick(1000);
        p.tick(1001);
        p.tick(1002 + 100000);
        TK_CHECK_EQ(f.log_count, 1u);   // the same reason three times: one line
        char needle[64];
        snprintf(needle, sizeof needle, "reason=%s ", r.word);
        TK_CHECK(has_line(f, needle));
        TK_CHECK_EQ(f.last_level, r.level);
        TK_CHECK(!p.stopped());
    }
}

void test_a_new_reason_is_a_new_line_and_an_answer_clears_the_memory() {
    Fake f;
    MenuPump p;
    p.attach(f.port());
    f.call_status = CIVML_ERR_PHASE;
    p.tick(1000);
    f.call_status = CIVML_ERR_NOT_FOUND;
    p.tick(1001);
    TK_CHECK_EQ(f.log_count, 2u);
    f.call_status = CIVML_OK;
    p.tick(100000);
    TK_CHECK_EQ(f.log_count, 3u);   // the answer
    f.call_status = CIVML_ERR_NOT_FOUND;
    p.tick(200000);                 // the same reason as before the answer is news again
    TK_CHECK_EQ(f.log_count, 4u);
}

void test_the_retry_is_next_tick_then_doubles_to_the_ceiling() {
    Fake f;
    f.call_status = CIVML_ERR_PYTHON;
    MenuPump p;
    p.attach(f.port());
    uint32_t now = 1000;
    p.tick(now);                          // refusal 1: retried at the next tick
    p.tick(now + 1);                      // refusal 2: wait 250
    TK_CHECK_EQ(f.call_calls, 2u);
    p.tick(now + 1 + 249);
    TK_CHECK_EQ(f.call_calls, 2u);        // not yet due
    p.tick(now + 1 + 250);                // refusal 3: wait 500
    TK_CHECK_EQ(f.call_calls, 3u);
    p.tick(now + 1 + 250 + 499);
    TK_CHECK_EQ(f.call_calls, 3u);
    now = now + 1 + 250 + 500;
    for (uint32_t i = 0; i < 20; ++i) {   // enough refusals to reach the ceiling
        p.tick(now);
        now += kRetryCeilingMs;
    }
    const uint32_t before = f.call_calls;
    p.tick(now - 1);                      // the last attempt was at now - ceiling: the delay is the ceiling, not more
    TK_CHECK_EQ(f.call_calls, before);
    p.tick(now);
    TK_CHECK_EQ(f.call_calls, before + 1);
    TK_CHECK_EQ(f.log_count, 1u);         // all of it one line
}

void test_the_delay_survives_the_wrap_of_the_clock() {
    Fake f;
    f.call_status = CIVML_ERR_PYTHON;
    MenuPump p;
    p.attach(f.port());
    p.tick(0xFFFFFFF0u);      // refusal 1
    p.tick(0xFFFFFFF1u);      // refusal 2: due 250 ms later, which wraps past zero: 0xFFFFFFF1 + 250 = 0xEB
    TK_CHECK_EQ(f.call_calls, 2u);
    p.tick(0xFFFFFFFFu);      // before the wrapped due time
    TK_CHECK_EQ(f.call_calls, 2u);
    p.tick(100u);             // past the wrap, still before the due time
    TK_CHECK_EQ(f.call_calls, 2u);
    p.tick(0xEBu);            // the due time itself
    TK_CHECK_EQ(f.call_calls, 3u);
}

// H1 of the review: the menu answers active, then a network game starts. The next tick must not call.
void test_a_game_that_turns_into_a_network_game_gets_no_further_call() {
    Fake f;
    MenuPump p;
    p.attach(f.port());
    p.tick(1000);
    p.tick(1250);
    TK_CHECK_EQ(f.call_calls, 2u);
    f.gate_verdict = CIVML_GATE_INERT;   // what the loader's gate says once a network game is in progress
    f.gate_kind = CIVML_SESSION_MULTI;
    for (uint32_t i = 0; i < 5; ++i) {
        p.tick(2000 + i * 100000);
    }
    TK_CHECK_EQ(f.call_calls, 2u);       // not one more
    TK_CHECK(has_line(f, "reason=gate-inert kind=2"));
    f.gate_verdict = CIVML_GATE_ACTIVE;  // back at the menu, single player: it goes on
    f.gate_kind = CIVML_SESSION_SINGLE;
    p.tick(900000);
    TK_CHECK_EQ(f.call_calls, 3u);
}

void test_a_refused_call_for_the_gate_reason_is_one_refusal_and_the_next_tick_reads_the_gate_again() {
    Fake f;
    MenuPump p;
    p.attach(f.port());
    p.tick(1000);
    f.call_status = CIVML_ERR_NOT_PERMITTED;   // the loader's verdict went inert between our read and the call
    p.tick(2000);
    TK_CHECK(has_line(f, "reason=not-permitted"));
    f.call_status = CIVML_OK;
    p.tick(3000);
    TK_CHECK_EQ(f.gate_calls, 3u);
    TK_CHECK_EQ(p.answers(), 2u);
}

void test_a_disabled_module_is_left_alone_for_good() {
    Fake f;
    f.call_status = CIVML_ERR_DISABLED;
    MenuPump p;
    p.attach(f.port());
    p.tick(1000);
    TK_CHECK(p.stopped());
    f.call_status = CIVML_OK;
    p.tick(100000);
    p.tick(200000);
    TK_CHECK_EQ(f.call_calls, 1u);   // nothing after the loader said disabled
    TK_CHECK_EQ(f.log_count, 0u);
    Fake g;
    g.gate_status = CIVML_ERR_DISABLED;
    MenuPump q;
    q.attach(g.port());
    q.tick(1000);
    TK_CHECK(q.stopped());
    TK_CHECK_EQ(g.call_calls, 0u);
}

void test_an_unattached_pump_does_nothing() {
    MenuPump p;
    p.tick(1000);
    TK_CHECK_EQ(p.calls(), 0u);
}

// The command channel runs after the pump on the same tick (core/command.h) and needs to know whether the pump's call reached
// the console on THIS tick and which kind the gate gave on it.
void test_the_tick_reports_whether_it_reached_the_console_and_the_kind_it_read() {
    Fake f;
    MenuPump p;
    p.attach(f.port());
    TK_CHECK(!p.reached_console());
    p.tick(1000);
    TK_CHECK(p.reached_console());
    TK_CHECK_EQ(p.kind(), static_cast<uint32_t>(CIVML_SESSION_SINGLE));
    f.gate_kind = CIVML_SESSION_HOTSEAT;
    p.tick(1250);
    TK_CHECK(p.reached_console());
    TK_CHECK_EQ(p.kind(), static_cast<uint32_t>(CIVML_SESSION_HOTSEAT));
    f.call_status = CIVML_ERR_PYTHON;   // the call failed: not reached, the kind still read
    p.tick(1500);
    TK_CHECK(!p.reached_console());
    TK_CHECK_EQ(p.kind(), static_cast<uint32_t>(CIVML_SESSION_HOTSEAT));
    f.call_status = CIVML_OK;
    f.gate_kind = CIVML_SESSION_MULTI;  // refused by kind: not reached
    p.tick(100000);
    TK_CHECK(!p.reached_console());
    f.gate_status = CIVML_ERR_PHASE;    // no gate read: unknown
    p.tick(200000);
    TK_CHECK(!p.reached_console());
    TK_CHECK_EQ(p.kind(), static_cast<uint32_t>(CIVML_SESSION_UNKNOWN));
}

// The two predicates of core/session_kind.h, shared by the pump and the commands (AUT-001 Decision item 2).
void test_the_shared_kind_predicates() {
    TK_CHECK(kind_allows_pump(CIVML_SESSION_SINGLE));
    TK_CHECK(kind_allows_pump(CIVML_SESSION_HOTSEAT));
    TK_CHECK(!kind_allows_pump(CIVML_SESSION_MULTI));
    TK_CHECK(!kind_allows_pump(CIVML_SESSION_PBEM));
    TK_CHECK(!kind_allows_pump(CIVML_SESSION_UNKNOWN));
    TK_CHECK(kind_allows_commands(CIVML_SESSION_SINGLE));
    TK_CHECK(!kind_allows_commands(CIVML_SESSION_HOTSEAT));
    TK_CHECK(!kind_allows_commands(CIVML_SESSION_MULTI));
    TK_CHECK(!kind_allows_commands(CIVML_SESSION_PBEM));
    TK_CHECK(!kind_allows_commands(CIVML_SESSION_UNKNOWN));
    TK_CHECK(strcmp(reason_word(Refusal::GateKind), "gate-kind") == 0);
}

}  // namespace

int main() {
    TK_RUN(test_a_tick_asks_the_gate_then_calls_the_console_by_name);
    TK_RUN(test_the_gate_is_read_on_every_tick_before_every_call_and_the_answer_is_logged_once);
    TK_RUN(test_a_network_or_pbem_game_never_reaches_python_and_is_logged_once_with_its_kind);
    TK_RUN(test_an_unknown_game_is_its_own_reason_and_never_reaches_python);
    TK_RUN(test_an_active_verdict_for_a_network_pbem_or_unknown_kind_is_still_refused_by_kind);
    TK_RUN(test_an_active_verdict_for_a_single_or_hotseat_kind_calls);
    TK_RUN(test_a_failed_gate_read_is_a_refusal_and_not_an_end);
    TK_RUN(test_each_refusal_status_has_its_word_and_one_line);
    TK_RUN(test_a_new_reason_is_a_new_line_and_an_answer_clears_the_memory);
    TK_RUN(test_the_retry_is_next_tick_then_doubles_to_the_ceiling);
    TK_RUN(test_the_delay_survives_the_wrap_of_the_clock);
    TK_RUN(test_a_game_that_turns_into_a_network_game_gets_no_further_call);
    TK_RUN(test_a_refused_call_for_the_gate_reason_is_one_refusal_and_the_next_tick_reads_the_gate_again);
    TK_RUN(test_a_disabled_module_is_left_alone_for_good);
    TK_RUN(test_an_unattached_pump_does_nothing);
    TK_RUN(test_the_tick_reports_whether_it_reached_the_console_and_the_kind_it_read);
    TK_RUN(test_the_shared_kind_predicates);
    return tk_finish();
}

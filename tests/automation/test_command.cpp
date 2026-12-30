// tests/automation/test_command.cpp
//
// Purpose: native test (host compiler, ASan and UBSan) of channel P's module half and the commands
//          (modules/automation/core/command.h; CEF-005 items 9 to 12, AUT-001 Decision item 2) against a fake port and the
//          fake interface of fake_iface.h: the console is polled only on a tick whose pump call reached it, by name and
//          without the import flag; `automationNext` answering 0 does nothing at all; each live code reaches its call (menu,
//          quit = SetDone(true), load-quick) in single player only, and code 3, the retired `load`, is refused with `route-removed`
//          and calls nothing, with one line
//          `automation: command=<name> seq=<n> result=<word>`; hotseat, network, PBEM and unknown are refused with
//          `gate-kind` and call nothing; an uncaptured interface, an unknown `.text` and a vtable outside `.text` are refused
//          and call nothing; an unknown code is refused, at every edge of the known range; a failed poll is one line per
//          reason; an accepted command writes `automation: accepted command=<name> seq=<n>` BEFORE its first call through the
//          interface (review M1b), and only an accepted one; no command reads the game's state (review M1, CEF-005 item 10);
//          codes 5 `fill-light` and 6 `fill-rebuild` call their routine once per command over the fake process of
//          fake_fill.h, after the kind check and the `accepted` line, and a refusal of their guards is the result word.
// Authors: Matt Modene (@mattmodene)

#include <stdint.h>
#include <string.h>

#include "fake_fill.h"
#include "fake_iface.h"
#include "modules/automation/core/command.h"
#include "vendor/loader/tests/native/testkit.h"

namespace {

using namespace civ4cef::automation;
using fakeiface::g;

struct Port {
    int32_t     next_code = 0;            // what automationNext answers
    CivmlStatus status = CIVML_OK;
    uint32_t    calls = 0;
    char        module[80] = {};
    char        function[80] = {};
    uint32_t    flags = 0xFFFFFFFFu;
    uint32_t    log_count = 0;
    char        lines[16][176] = {};
    uint32_t    levels[16] = {};
    uint32_t    exe_calls_at[16] = {};   // fakeiface::g.total() when each line was written: what had been called by then

    // The Python commands' own calls (codes 7 and 8: the console's automationDismissPopups / automationRevealMap), kept apart from
    // the hand-over poll so that `calls`, `module`, `function` and `flags` stay the poll's.
    CivmlStatus py_status = CIVML_OK;
    int32_t     py_result = 0;
    int32_t     py_left = 0;                        // what automationScreensLeft answers (-1: it cannot tell)
    CivmlStatus py_left_status = CIVML_OK;
    uint32_t    left_calls = 0;
    uint32_t    clears_before_dismiss = 0xFFFFFFFFu;
    uint32_t    py_calls = 0;
    char        py_module[80] = {};
    char        py_function[80] = {};
    uint32_t    py_flags = 0xFFFFFFFFu;

    static CivmlStatus call(void* ctx, const char* m, const char* f, uint32_t flags, int32_t* result) {
        Port* p = static_cast<Port*>(ctx);
        if (strcmp(f, "automationNext") != 0) {
            ++p->py_calls;
            strncpy(p->py_module, m, sizeof p->py_module - 1);
            strncpy(p->py_function, f, sizeof p->py_function - 1);
            p->py_flags = flags;
            if (strcmp(f, "automationScreensLeft") == 0) {   // dismiss-popups' last step
                ++p->left_calls;
                *result = p->py_left;
                return p->py_left_status;
            }
            if (strcmp(f, "automationDismissPopups") == 0) {
                p->clears_before_dismiss = fakeiface::g.clear_calls;   // the engine's queue clear comes first
            }
            *result = p->py_status == CIVML_OK ? p->py_result : 0;
            return p->py_status;
        }
        ++p->calls;
        strncpy(p->module, m, sizeof p->module - 1);
        strncpy(p->function, f, sizeof p->function - 1);
        p->flags = flags;
        *result = p->status == CIVML_OK ? p->next_code : 0;
        return p->status;
    }
    static void log(void* ctx, uint32_t level, const char* text) {
        Port* p = static_cast<Port*>(ctx);
        if (p->log_count < 16) {
            strncpy(p->lines[p->log_count], text, sizeof p->lines[0] - 1);
            p->levels[p->log_count] = level;
            p->exe_calls_at[p->log_count] = fakeiface::g.total();
        }
        ++p->log_count;
    }
    int index(const char* needle) const {   // the first line holding `needle`, or -1
        for (uint32_t i = 0; i < log_count && i < 16; ++i) {
            if (strstr(lines[i], needle) != nullptr) {
                return static_cast<int>(i);
            }
        }
        return -1;
    }
    unsigned count(const char* needle) const {
        unsigned n = 0;
        for (uint32_t i = 0; i < log_count && i < 16; ++i) {
            n += strstr(lines[i], needle) != nullptr ? 1u : 0u;
        }
        return n;
    }
    bool has(const char* needle) const { return count(needle) != 0; }
    const char* last() const { return log_count == 0 ? "" : lines[(log_count - 1) % 16]; }
};

struct Rig {
    Port             port;
    ExeInterface     iface;
    CommandChannel   channel;
    fakefill::Fake   fake;        // the direct-fill commands' process (fake_fill.h), with its own exe ranges
    ExeInterface     fill_exe;
    DirectFill       fill;

    explicit Rig(bool captured = true, AddressRange text = fakeiface::text_around()) {
        fakeiface::reset();
        iface.set_exe(fakeiface::image_around(), text);
        if (captured) {
            iface.capture(&fakeiface::g_utility);
        }
        fake.healthy();
        fakefill::exe(&fill_exe);
        fill.attach(fake.port(), &fill_exe);
        fill.locate_all();   // what the module's code-ready phase handler does (modules/automation/module.cpp)
        channel.attach(ChannelPort{&port, &Port::call, &Port::log}, &iface, &fill);
    }
    void tick(int32_t code, uint32_t kind = CIVML_SESSION_SINGLE, bool reached = true) {
        port.next_code = code;
        channel.tick(reached, kind);
    }
};

void test_no_poll_unless_the_pump_reached_the_console_on_this_tick() {
    Rig r;
    r.tick(2, CIVML_SESSION_SINGLE, false);
    TK_CHECK_EQ(r.port.calls, 0u);
    TK_CHECK_EQ(g.total(), 0u);
    TK_CHECK_EQ(r.port.log_count, 0u);
}

void test_the_poll_names_the_console_and_its_hand_over_entry_without_the_import_flag() {
    Rig r;
    r.tick(0);
    TK_CHECK_EQ(r.port.calls, 1u);
    TK_CHECK(strcmp(r.port.module, "AgentRepl") == 0);
    TK_CHECK(strcmp(r.port.function, "automationNext") == 0);
    TK_CHECK_EQ(r.port.flags, 0u);
}

// CEF-005 item 12 acceptance: automationNext returning 0 is no action at all.
void test_code_zero_is_no_action_no_call_and_no_line() {
    Rig r;
    for (int i = 0; i < 5; ++i) {
        r.tick(0);
    }
    TK_CHECK_EQ(r.port.calls, 5u);
    TK_CHECK_EQ(g.total(), 0u);   // not even the state getters
    TK_CHECK_EQ(r.port.log_count, 0u);
    TK_CHECK_EQ(r.channel.handed(), 0u);
}

void test_quit_is_set_done_true_with_one_line() {
    Rig r;
    r.tick(2);
    TK_CHECK_EQ(g.done_calls, 1u);
    TK_CHECK(g.done_value);
    TK_CHECK(g.last_self == &fakeiface::g_utility);
    TK_CHECK(r.port.has("automation: command=quit seq=1 result=called"));
    TK_CHECK_EQ(r.port.count("automation: command="), 1u);
    TK_CHECK_EQ(r.channel.done(), 1u);
}

// Review M1b: an accepted command names itself and its seq BEFORE the first call through the interface, so a fault inside
// the exe's function (or a wrong slot) still leaves a line naming the command; the result line follows the call.
void test_an_accepted_command_is_logged_before_its_call_and_its_result_after() {
    for (int32_t code = 1; code <= 4; ++code) {
        if (code == 3) {
            continue;   // retired: refused with `route-removed` (test_code_three_is_refused_as_route_removed)
        }
        Rig r;
        r.tick(code);
        char accepted[80] = "automation: accepted command=";
        strncat(accepted, command_name(code), 20);
        strncat(accepted, " seq=1", 10);
        const int a = r.port.index(accepted);
        const int d = r.port.index("result=called");
        TK_CHECK(a >= 0);
        TK_CHECK(d > a);
        TK_CHECK_EQ(r.port.exe_calls_at[a], 0u);   // nothing had been called through the interface yet
        TK_CHECK(r.port.exe_calls_at[d] > 0u);     // the result line follows the call
        TK_CHECK_EQ(r.port.levels[a], static_cast<uint32_t>(CIVML_LOG_INFO));
        TK_CHECK_EQ(r.port.count("automation: accepted"), 1u);
    }
}

// Only a command that passed the code and kind checks is accepted: a refused one has its one result line and no other
// (review L5: in hotseat the command is answered with a refusal, never confirmed as received).
void test_a_refused_command_writes_no_accepted_line() {
    Rig hot;
    hot.tick(2, CIVML_SESSION_HOTSEAT);
    TK_CHECK(!hot.port.has("automation: accepted"));
    TK_CHECK_EQ(hot.port.log_count, 1u);
    Rig unknown;
    unknown.tick(9);
    TK_CHECK(!unknown.port.has("automation: accepted"));
    TK_CHECK_EQ(unknown.port.log_count, 1u);
}

void test_menu_is_exiting_to_main_menu_with_no_path() {
    Rig r;
    r.tick(1);
    TK_CHECK_EQ(g.exit_calls, 1u);
    TK_CHECK(g.exit_path == nullptr);
    TK_CHECK(r.port.has("automation: command=menu seq=1 result=called"));
    TK_CHECK(!r.port.has("result=done"));   // no alias for the old word
}

// CEF-005 item 12, AUT-002 Decision 4: code 3 was `load`; it is retired and reserved. The module consumes it and refuses it with
// `route-removed`: no call through the interface (no getter, no exitingToMainMenu, no path), no `accepted` line, one WARN
// result line, counted as refused. The refusal does not depend on the session kind, the interface or the `.text`.
void test_code_three_is_refused_as_route_removed_and_calls_nothing() {
    Rig r;
    r.tick(3);
    TK_CHECK_EQ(g.total(), 0u);
    TK_CHECK_EQ(g.exit_calls, 0u);
    TK_CHECK(g.exit_path == reinterpret_cast<const char*>(1));   // exitingToMainMenu was never handed anything
    TK_CHECK(r.port.has("automation: command=load seq=1 result=route-removed"));
    TK_CHECK(!r.port.has("automation: accepted"));
    TK_CHECK_EQ(r.port.log_count, 1u);
    TK_CHECK_EQ(r.port.levels[0], static_cast<uint32_t>(CIVML_LOG_WARN));
    TK_CHECK_EQ(r.channel.handed(), 1u);
    TK_CHECK_EQ(r.channel.done(), 0u);
    TK_CHECK_EQ(r.channel.refused(), 1u);
    const uint32_t kinds[4] = {CIVML_SESSION_HOTSEAT, CIVML_SESSION_MULTI, CIVML_SESSION_PBEM, CIVML_SESSION_UNKNOWN};
    for (uint32_t kind : kinds) {
        Rig k;
        k.tick(3, kind);
        TK_CHECK_EQ(g.total(), 0u);
        TK_CHECK(k.port.has("automation: command=load seq=1 result=route-removed"));
        TK_CHECK(!k.port.has(" kind="));
    }
    Rig uncaptured(false);
    uncaptured.tick(3);
    TK_CHECK(uncaptured.port.has("result=route-removed"));
    TK_CHECK_EQ(g.total(), 0u);
}

void test_load_quick_is_quick_load() {
    Rig r;
    r.tick(4);
    TK_CHECK_EQ(g.quick_load_calls, 1u);
    TK_CHECK_EQ(g.exit_calls + g.done_calls, 0u);
    TK_CHECK(r.port.has("automation: command=load-quick seq=1 result=called"));
}

void test_seq_counts_the_commands_handed_over() {
    Rig r;
    r.tick(4);
    r.tick(0);
    r.tick(4);
    TK_CHECK(r.port.has("command=load-quick seq=2 result=called"));
    TK_CHECK_EQ(r.channel.handed(), 2u);
}

// CEF-005 item 9, AUT-001: a command acts only in single player read on that tick; hotseat is refused too.
void test_every_kind_but_single_player_refuses_every_command_and_calls_nothing() {
    const uint32_t kinds[4] = {CIVML_SESSION_HOTSEAT, CIVML_SESSION_MULTI, CIVML_SESSION_PBEM, CIVML_SESSION_UNKNOWN};
    for (uint32_t kind : kinds) {
        for (int32_t code = 1; code <= 4; ++code) {
        if (code == 3) {
            continue;   // retired: refused with `route-removed` (test_code_three_is_refused_as_route_removed)
        }
            Rig r;
            r.tick(code, kind);
            TK_CHECK_EQ(g.total(), 0u);
            TK_CHECK(r.port.has("result=gate-kind kind="));
            TK_CHECK_EQ(r.channel.done(), 0u);
            TK_CHECK_EQ(r.channel.refused(), 1u);
            TK_CHECK_EQ(r.port.levels[0], static_cast<uint32_t>(CIVML_LOG_WARN));
        }
    }
    Rig h;
    h.tick(2, CIVML_SESSION_HOTSEAT);
    TK_CHECK(h.port.has("automation: command=quit seq=1 result=gate-kind kind=3"));
}

void test_an_uncaptured_interface_refuses_with_its_word() {
    Rig r(false);
    r.tick(2);
    TK_CHECK_EQ(g.total(), 0u);
    TK_CHECK(r.port.has("automation: command=quit seq=1 result=interface-not-captured"));
}

void test_an_unknown_text_refuses_with_its_word() {
    Rig r(true, AddressRange{0, 0});
    r.tick(1);
    TK_CHECK_EQ(g.total(), 0u);
    TK_CHECK(r.port.has("automation: command=menu seq=1 result=text-unknown"));
}

// CEF-005 item 10 acceptance: a fake interface whose vtable lies outside `.text` is refused, and nothing is called.
void test_a_vtable_outside_the_text_refuses_every_command_and_calls_nothing() {
    for (int32_t code = 1; code <= 4; ++code) {
        if (code == 3) {
            continue;   // retired: refused with `route-removed` (test_code_three_is_refused_as_route_removed)
        }
        Rig r(true, fakeiface::text_elsewhere());
        r.tick(code);
        TK_CHECK_EQ(g.total(), 0u);
        TK_CHECK(r.port.has("result=vtable-outside-text"));
        TK_CHECK_EQ(r.channel.done(), 0u);
    }
}

void test_an_unknown_code_is_refused_and_named() {
    Rig r;
    r.tick(9);
    r.tick(-3);
    TK_CHECK_EQ(g.total(), 0u);
    TK_CHECK(r.port.has("automation: command=unknown seq=1 result=unknown-code code=9"));
    TK_CHECK(r.port.has("automation: command=unknown seq=2 result=unknown-code code=-3"));
    TK_CHECK(!r.port.has(" kind="));   // the kind is named on a kind refusal only (review L6)
}

// Review M4: the known range is exactly 1..8. Each edge value on both sides, so that moving either bound by one fails here.
void test_the_known_range_is_exactly_one_to_eight_at_every_edge() {
    TK_CHECK(command_known(7));
    TK_CHECK(command_known(8));
    TK_CHECK(!command_known(9));
    TK_CHECK(!command_known(INT32_MIN));
    TK_CHECK(!command_known(-1));
    TK_CHECK(!command_known(0));
    TK_CHECK(command_known(1));
    TK_CHECK(command_known(2));
    TK_CHECK(command_known(3));
    TK_CHECK(command_known(4));
    TK_CHECK(command_known(5));
    TK_CHECK(command_known(6));
    TK_CHECK(!command_known(INT32_MAX));
}

// The same edges through the channel: each unknown code is refused with its value, calls nothing and is not done.
void test_every_edge_code_outside_the_range_is_refused_through_the_channel() {
    struct Edge {
        int32_t     code;
        const char* line;
    };
    const Edge edges[4] = {
        {9, "automation: command=unknown seq=1 result=unknown-code code=9"},
        {-1, "automation: command=unknown seq=1 result=unknown-code code=-1"},
        {INT32_MAX, "automation: command=unknown seq=1 result=unknown-code code=2147483647"},
        {INT32_MIN, "automation: command=unknown seq=1 result=unknown-code code=-2147483648"},
    };
    for (const Edge& e : edges) {
        Rig r;
        r.tick(e.code);
        TK_CHECK(r.port.has(e.line));
        TK_CHECK_EQ(g.total(), 0u);
        TK_CHECK_EQ(r.channel.done(), 0u);
        TK_CHECK_EQ(r.channel.refused(), 1u);
        TK_CHECK_EQ(r.port.levels[0], static_cast<uint32_t>(CIVML_LOG_WARN));
    }
    // And the in-range edges act.
    Rig one;
    one.tick(1);
    TK_CHECK_EQ(one.channel.done(), 1u);
    Rig six;
    six.tick(6);
    TK_CHECK_EQ(six.channel.done(), 1u);
    Rig eight;
    eight.tick(8);
    TK_CHECK_EQ(eight.channel.done(), 1u);
}

void test_a_refused_poll_is_one_line_per_reason_and_no_action() {
    Rig r;
    r.port.status = CIVML_ERR_NOT_FOUND;   // a console older than the channel: no automationNext
    for (int i = 0; i < 4; ++i) {
        r.tick(2);
    }
    TK_CHECK_EQ(r.port.calls, 4u);
    TK_CHECK_EQ(g.total(), 0u);
    TK_CHECK_EQ(r.port.count("automation: channel refused reason=console-not-found"), 1u);
    r.port.status = CIVML_ERR_PYTHON;
    r.tick(2);
    TK_CHECK_EQ(r.port.count("automation: channel refused reason=console-raised"), 1u);
    r.port.status = CIVML_OK;
    r.tick(0);
    r.port.status = CIVML_ERR_PYTHON;
    r.tick(0);
    TK_CHECK_EQ(r.port.count("automation: channel refused reason=console-raised"), 2u);   // an answer cleared it
}

// Review M1 and CEF-005 item 10: a command calls only the slots it needs. No command needs the game's state (it was only
// logged), so none reads `isGameActive` or `GetWorldBuilderMode`: each makes exactly its own calls and no others.
void test_no_command_reads_the_game_state_and_each_makes_only_its_own_calls() {
    for (int32_t code = 1; code <= 4; ++code) {
        if (code == 3) {
            continue;   // retired: refused with `route-removed` (test_code_three_is_refused_as_route_removed)
        }
        Rig r;
        r.tick(code);
        TK_CHECK_EQ(g.active_calls + g.world_builder_calls, 0u);
        TK_CHECK(!r.port.has("automation: state"));
        const uint32_t own = code == 2 ? g.done_calls : code == 4 ? g.quick_load_calls : g.getter_calls + g.exit_calls;
        TK_CHECK_EQ(g.total(), own);
    }
    Rig refused;
    refused.tick(4, CIVML_SESSION_MULTI);
    TK_CHECK_EQ(g.total(), 0u);
}

// Codes 5 and 6 (core/direct_fill.h): accepted and logged before the routine's call, the result after it; one call per
// command handed over; the right routine for each code.
void test_the_fill_commands_call_their_routine_once_each_logged_before_and_after() {
    const struct {
        int32_t     code;
        const char* name;
        uintptr_t   entry;
    } cases[2] = {{5, "fill-light", fakefill::kImageBegin + fakefill::kLightRva},
                  {6, "fill-rebuild", fakefill::kImageBegin + fakefill::kRebuildRva}};
    for (const auto& c : cases) {
        Rig r;
        r.tick(c.code);
        TK_CHECK_EQ(r.fake.invoke_count, 1u);
        TK_CHECK_EQ(r.fake.invoked[0], c.entry);
        TK_CHECK_EQ(g.total(), 0u);   // nothing through the utility interface
        char accepted[80] = "automation: accepted command=";
        strncat(accepted, c.name, 20);
        strncat(accepted, " seq=1", 10);
        char result[96] = "automation: command=";
        strncat(result, c.name, 20);
        strncat(result, " seq=1 result=called", 30);
        const int a = r.port.index(accepted);
        const int d = r.port.index(result);
        TK_CHECK(a >= 0);
        TK_CHECK(d > a);
        TK_CHECK_EQ(r.channel.done(), 1u);
        r.tick(c.code);   // a second stage is a second call, never more
        TK_CHECK_EQ(r.fake.invoke_count, 2u);
    }
}

// The fill commands' refusals reach the command's result line, after its `accepted` line; nothing is called.
void test_a_refused_fill_command_names_its_guard_in_the_result() {
    Rig missing;
    missing.fake.no_window = true;
    missing.fill.attach(missing.fake.port(), &missing.fill_exe);   // located again with no window (the rig located with one)
    missing.fill.locate_all();
    missing.tick(5);
    TK_CHECK(missing.port.has("automation: accepted command=fill-light seq=1"));
    TK_CHECK(missing.port.has("automation: command=fill-light seq=1 result=window-missing"));
    TK_CHECK_EQ(missing.fake.invoke_count, 0u);
    TK_CHECK_EQ(missing.channel.refused(), 1u);
    Rig menu;
    menu.fake.set(fakefill::kGlobal, 0u);   // no terrain graphics: at the menu
    menu.tick(6);
    TK_CHECK(menu.port.has("automation: command=fill-rebuild seq=1 result=not-in-game"));
    TK_CHECK_EQ(menu.fake.invoke_count, 0u);
    Rig nocreate;
    nocreate.fake.set(fakefill::kHolder + civ4cef::automation::kHolderTextureField, 0u);
    nocreate.tick(5);
    TK_CHECK(nocreate.port.has("automation: command=fill-light seq=1 result=no-create-fill"));
    TK_CHECK_EQ(nocreate.fake.invoke_count, 0u);
}

// Single player only, as every command: hotseat, network, PBEM and unknown refuse before any guard or call.
void test_the_fill_commands_refuse_every_kind_but_single_player() {
    const uint32_t kinds[4] = {CIVML_SESSION_HOTSEAT, CIVML_SESSION_MULTI, CIVML_SESSION_PBEM, CIVML_SESSION_UNKNOWN};
    for (uint32_t kind : kinds) {
        for (int32_t code = 5; code <= 6; ++code) {
            Rig r;
            r.tick(code, kind);
            TK_CHECK_EQ(r.fake.invoke_count, 0u);
            TK_CHECK_EQ(r.fake.hits_asked, 2u);   // only the rig's locate (code-ready): the refused command asks nothing
            TK_CHECK(r.port.has("result=gate-kind kind="));
            TK_CHECK(!r.port.has("automation: accepted"));
        }
    }
}

// A channel bound with no direct-fill object refuses the fill commands and calls nothing.
void test_a_channel_without_the_fill_commands_refuses_them() {
    Port           port;
    ExeInterface   iface;
    CommandChannel channel;
    fakeiface::reset();
    iface.set_exe(fakeiface::image_around(), fakeiface::text_around());
    iface.capture(&fakeiface::g_utility);
    channel.attach(ChannelPort{&port, &Port::call, &Port::log}, &iface, nullptr);
    port.next_code = 5;
    channel.tick(true, CIVML_SESSION_SINGLE);
    TK_CHECK(port.has("automation: command=fill-light seq=1 result=text-unknown"));
    TK_CHECK_EQ(channel.done(), 0u);
}

// Code 8: one named call into the console (no interface slot, no import flag), accepted before the call, the count on the result line.
void test_reveal_map_makes_one_named_console_call_and_logs_its_count() {
    Rig r;
    r.port.py_result = 52416;
    r.tick(8);
    TK_CHECK_EQ(r.port.py_calls, 1u);
    TK_CHECK(strcmp(r.port.py_module, "AgentRepl") == 0);
    TK_CHECK(strcmp(r.port.py_function, "automationRevealMap") == 0);
    TK_CHECK_EQ(r.port.py_flags, 0u);
    TK_CHECK_EQ(g.total(), 0u);   // no slot of the exe's interface is used
    TK_CHECK_EQ(r.fake.invoke_count, 0u);
    const char* result = "automation: command=reveal-map seq=1 result=called count=52416";
    TK_CHECK(r.port.index("automation: accepted command=reveal-map seq=1") >= 0 &&
             r.port.index("automation: accepted command=reveal-map seq=1") < r.port.index(result));
    TK_CHECK(r.port.has(result));
    TK_CHECK_EQ(r.channel.done(), 1u);
}

// Code 7, `dismiss-popups`: the engine's queue clear first, then the console's screens, then what is left. It never answers a popup.
void test_dismiss_popups_clears_the_queue_then_closes_the_screens_then_says_what_is_left() {
    Rig r;
    g.popup_queued_value = true;   // a popup waits in the queue: the clear drops it
    r.port.py_result = 1;          // the console hid the Dawn of Man screen
    r.port.py_left = 0;
    r.tick(7);
    TK_CHECK_EQ(g.clear_calls, 1u);
    TK_CHECK_EQ(r.port.clears_before_dismiss, 1u);                   // the clear came before the console's call
    TK_CHECK_EQ(r.port.py_calls, 2u);                                // automationDismissPopups, then automationScreensLeft
    TK_CHECK_EQ(r.port.left_calls, 1u);
    TK_CHECK(strcmp(r.port.py_function, "automationScreensLeft") == 0);   // the last of the two
    TK_CHECK_EQ(g.popup_up_calls, 1u);
    TK_CHECK_EQ(g.popup_queued_calls, 1u);
    // only the three popup entries and the interface getter were called: no other slot, no choice made
    TK_CHECK_EQ(g.total(), g.clear_calls + g.popup_up_calls + g.popup_queued_calls + g.getter_calls);
    TK_CHECK_EQ(g.done_calls + g.exit_calls + g.quick_load_calls, 0u);
    TK_CHECK(r.port.has("automation: accepted command=dismiss-popups seq=1"));
    TK_CHECK(r.port.has("automation: command=dismiss-popups seq=1 result=called closed=1 cleared=1 left=0"));
    TK_CHECK(!r.port.has("native="));
    TK_CHECK_EQ(r.channel.done(), 1u);
}

// A modal popup the engine shows (a choice, a confirmation) has no published close call: it stays and is counted as left.
void test_dismiss_popups_leaves_a_modal_popup_and_a_screen_that_stays_and_counts_them() {
    Rig r;
    g.popup_up_value = true;
    r.port.py_result = 0;
    r.port.py_left = 2;   // two known screens are still up (one is a decision screen the console does not hide)
    r.tick(7);
    TK_CHECK_EQ(g.clear_calls, 1u);
    TK_CHECK(r.port.has("automation: command=dismiss-popups seq=1 result=called closed=0 cleared=1 left=3"));
    TK_CHECK_EQ(g.popup_up_calls, 1u);   // read, never answered
    Rig queued;
    g.popup_queued_value = false;
    g.popup_up_value = false;
    queued.port.py_left = 0;
    queued.tick(7);
    TK_CHECK(queued.port.has("closed=0 cleared=1 left=0"));
}

void test_dismiss_popups_says_unknown_when_a_part_cannot_be_read_and_names_the_native_refusal() {
    Rig noscreens;
    noscreens.port.py_left = -1;   // the console cannot tell which screens are up
    noscreens.tick(7);
    TK_CHECK(noscreens.port.has("closed=0 cleared=1 left=unknown"));
    Rig toldold;
    toldold.port.py_left_status = CIVML_ERR_NOT_FOUND;   // a console without automationScreensLeft
    toldold.tick(7);
    TK_CHECK(toldold.port.has("result=called closed=0 cleared=1 left=unknown"));
    Rig uncaptured(false);   // the exe's interface was never handed over: the native steps are refused, the console still acts
    uncaptured.port.py_result = 1;
    uncaptured.tick(7);
    TK_CHECK_EQ(uncaptured.port.py_calls, 2u);
    TK_CHECK(uncaptured.port.has("closed=1 cleared=0 left=unknown native=interface-not-captured"));
    TK_CHECK_EQ(g.total(), 0u);
}

void test_a_python_command_that_fails_is_refused_with_its_word_and_no_count() {
    Rig neg;
    neg.port.py_result = -1;
    neg.tick(7);
    TK_CHECK(neg.port.has("automation: command=dismiss-popups seq=1 result=python-error"));
    TK_CHECK(!neg.port.has("count="));
    TK_CHECK_EQ(neg.channel.refused(), 1u);
    Rig old;
    old.port.py_status = CIVML_ERR_NOT_FOUND;   // a console without the entry
    old.tick(8);
    TK_CHECK(old.port.has("automation: command=reveal-map seq=1 result=console-not-found"));
    Rig raised;
    raised.port.py_status = CIVML_ERR_PYTHON;
    raised.tick(7);
    TK_CHECK(raised.port.has("automation: command=dismiss-popups seq=1 result=console-raised"));
    TK_CHECK_EQ(raised.channel.done(), 0u);
}

void test_the_python_commands_refuse_every_kind_but_single_player_and_call_nothing() {
    const uint32_t kinds[4] = {CIVML_SESSION_HOTSEAT, CIVML_SESSION_MULTI, CIVML_SESSION_UNKNOWN, CIVML_SESSION_PBEM};
    for (uint32_t kind : kinds) {
        for (int32_t code = 7; code <= 8; ++code) {
            Rig r;
            r.tick(code, kind);
            TK_CHECK_EQ(r.port.py_calls, 0u);
            TK_CHECK(!r.port.has("automation: accepted"));
            TK_CHECK(r.port.has("result=gate-kind"));
        }
    }
}

void test_command_names() {
    TK_CHECK(strcmp(command_name(7), "dismiss-popups") == 0);
    TK_CHECK(strcmp(command_name(8), "reveal-map") == 0);
    TK_CHECK(strcmp(command_name(1), "menu") == 0);
    TK_CHECK(strcmp(command_name(2), "quit") == 0);
    TK_CHECK(strcmp(command_name(3), "load") == 0);
    TK_CHECK(strcmp(command_name(4), "load-quick") == 0);
    TK_CHECK(strcmp(command_name(5), "fill-light") == 0);
    TK_CHECK(strcmp(command_name(6), "fill-rebuild") == 0);
    TK_CHECK(strcmp(command_name(0), "unknown") == 0);
    TK_CHECK(strcmp(command_name(9), "unknown") == 0);
}

}  // namespace

int main() {
    TK_RUN(test_no_poll_unless_the_pump_reached_the_console_on_this_tick);
    TK_RUN(test_the_poll_names_the_console_and_its_hand_over_entry_without_the_import_flag);
    TK_RUN(test_code_zero_is_no_action_no_call_and_no_line);
    TK_RUN(test_quit_is_set_done_true_with_one_line);
    TK_RUN(test_an_accepted_command_is_logged_before_its_call_and_its_result_after);
    TK_RUN(test_a_refused_command_writes_no_accepted_line);
    TK_RUN(test_menu_is_exiting_to_main_menu_with_no_path);
    TK_RUN(test_code_three_is_refused_as_route_removed_and_calls_nothing);
    TK_RUN(test_load_quick_is_quick_load);
    TK_RUN(test_seq_counts_the_commands_handed_over);
    TK_RUN(test_every_kind_but_single_player_refuses_every_command_and_calls_nothing);
    TK_RUN(test_an_uncaptured_interface_refuses_with_its_word);
    TK_RUN(test_an_unknown_text_refuses_with_its_word);
    TK_RUN(test_a_vtable_outside_the_text_refuses_every_command_and_calls_nothing);
    TK_RUN(test_an_unknown_code_is_refused_and_named);
    TK_RUN(test_the_known_range_is_exactly_one_to_eight_at_every_edge);
    TK_RUN(test_every_edge_code_outside_the_range_is_refused_through_the_channel);
    TK_RUN(test_a_refused_poll_is_one_line_per_reason_and_no_action);
    TK_RUN(test_no_command_reads_the_game_state_and_each_makes_only_its_own_calls);
    TK_RUN(test_the_fill_commands_call_their_routine_once_each_logged_before_and_after);
    TK_RUN(test_a_refused_fill_command_names_its_guard_in_the_result);
    TK_RUN(test_the_fill_commands_refuse_every_kind_but_single_player);
    TK_RUN(test_a_channel_without_the_fill_commands_refuses_them);
    TK_RUN(test_reveal_map_makes_one_named_console_call_and_logs_its_count);
    TK_RUN(test_dismiss_popups_clears_the_queue_then_closes_the_screens_then_says_what_is_left);
    TK_RUN(test_dismiss_popups_leaves_a_modal_popup_and_a_screen_that_stays_and_counts_them);
    TK_RUN(test_dismiss_popups_says_unknown_when_a_part_cannot_be_read_and_names_the_native_refusal);
    TK_RUN(test_a_python_command_that_fails_is_refused_with_its_word_and_no_count);
    TK_RUN(test_the_python_commands_refuse_every_kind_but_single_player_and_call_nothing);
    TK_RUN(test_command_names);
    return tk_finish();
}

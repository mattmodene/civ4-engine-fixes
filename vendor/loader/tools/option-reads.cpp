// tools/option-reads.cpp
//
// Purpose: a kit file of role `gate` (CML-005 item 8d; mk/sidecars.mk builds it, one command per module, from the same sources as
//          tools/sidecar-describe.cpp). A host command that runs one module's code through the loader's own module host, compiled in
//          place from a civ4-mod-loader checkout (core/modhost.cpp and its portable library, as `sidecar-describe` and a consumer's
//          loader-hosted tests use it), under one configuration, and prints every key the module asked `option_get` for, with the
//          status and the value the host answered. tools/check-option-reads.py runs it once per configuration case and compares the
//          keys with the module's declared options (`[option.<key>]`, SDK-004 item 7).
//          How the reads are seen, with no seam in the host: the host hands every module one CivmlHostApi table, `Host::api`, which
//          host_init fills; this command replaces that table's `option_get` entry with a recorder after host_init and before the
//          module is added, and the recorder forwards every call to the host's own `option_get` (the pointer it replaced), so the
//          module reads through the host's real lookup over the real parsed configuration (the HOST-004 parser, support/ini.cpp).
//          The module's four exports are wrapped the same way, to see that `module_init` ran and which phases were delivered: a run
//          whose `module_init` never ran proves nothing about the module's reads, and the check refuses it.
//          The drive (one process per case, so no module state survives from one case to the next): the synthetic exe and mod DLL of
//          tests/native/host_fixture.h; the descriptor's first identity, when it has an identity set, written into the synthetic mod
//          DLL's CodeView record so the host starts the adapter; the active mod and the exe build label the caller names; then
//          host_add_module, host_start, host_code_ready (forced), the mod DLL mapped and returned (gamedll-mapped, gamedll-ready),
//          python-ready, d3d-ready, a safe point and host_exit (shutdown). A read the module makes only in a tick, a Python service,
//          a map event or a detour body is outside this drive; a module that reads options there needs the drive extended here.
//          Not part of any DLL; hosted code (it uses the C library). Nothing is loaded from a built DLL file.
// Authors: Matt Modene (@mattmodene)
//
// Usage:  option-reads-<stem> [--config FILE] [--mod-folder NAME | --mod-base] [--exe-build LABEL]
//         --config FILE   the civ4ml.ini text the host parses (absent: no configuration at all)
//         --mod-folder    the active mod's folder (SDK-001 11.8 `mod_folder`); --mod-base the unmodded game; neither: unknown
//         --exe-build     the exe build label the host reports (host_info); absent: none
// Output: on standard output, `module=<file>`, `init=<0|1>`, `phases=<words or none>`, then one line per option_get call in call
//         order: `read key=<k> [key-cut=1 ]status=<word> len=<n> value=<v>` (`key-cut=1`: a null key, or one longer than the
//         recorder keeps), where <k> and <v> escape every byte outside 0x21..0x7e, and the
//         backslash, as `\xNN` (an empty value is the empty string; `value=` is the text the host copied out, present only for
//         status ok). Exit 0 after a run; 1 when the host refused the module at add; 2 a usage or file error; 3 the parser rejected
//         the configuration (the text is printed as `config=rejected reason=<word>`).

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "host_fixture.h"

#ifndef OR_DLL_FILE
#error "OR_DLL_FILE (the module's DLL file name, <stem>.dll) is given by mk/sidecars.mk (`sd_module`)"
#endif

CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void);
CIVML_MODULE_EXPORT CivmlStatus module_init(CivmlModule* self, const CivmlHostApi* api);
CIVML_MODULE_EXPORT CivmlStatus module_on_phase(CivmlModule* self, const CivmlPhaseInfo* info);
CIVML_MODULE_EXPORT void module_shutdown(CivmlModule* self);

// The module's signature lookup seam (vendor/loader/lib/sigtable): weak, so a module whose sources link the real lookup keeps it, and one
// that does not finds no window (its init then stands down the way it does on an unknown build, after reading its options).
extern "C" __attribute__((weak)) const CivmlWindow* civml_sig_find(const char*, const char*) {
    return nullptr;
}

namespace {

constexpr unsigned kMaxReads = 1024;
constexpr unsigned kKeyCap = 256;
constexpr unsigned kValueCap = 4096;

struct Read {
    char key[kKeyCap];
    bool key_cut;
    CivmlStatus status;
    uint32_t len;
    char value[kValueCap];
    uint32_t value_len;
};

Read g_reads[kMaxReads];
unsigned g_read_count = 0;
bool g_reads_dropped = false;
CivmlOptionGetFn g_host_option_get = nullptr;
bool g_init_ran = false;
uint32_t g_phases = 0;   // bit n: CIVML_PHASE_* value n was delivered

CivmlStatus CIVML_CDECL record_option_get(CivmlModule* self, const char* key, char* out, uint32_t cap, uint32_t* len) {
    const CivmlStatus st = g_host_option_get(self, key, out, cap, len);
    if (g_read_count == kMaxReads) {
        g_reads_dropped = true;
        return st;
    }
    Read& r = g_reads[g_read_count++];
    memset(&r, 0, sizeof r);
    if (key == nullptr) {
        r.key_cut = true;   // a null key: printed as an empty, cut key (the host refused it: argument)
    } else {
        const size_t n = strnlen(key, kKeyCap);
        r.key_cut = n == kKeyCap;
        memcpy(r.key, key, r.key_cut ? kKeyCap - 1 : n);
    }
    r.status = st;
    r.len = (len != nullptr && (st == CIVML_OK || st == CIVML_ERR_BUFFER)) ? *len : 0;
    if (st == CIVML_OK && out != nullptr) {
        const uint32_t n = r.len < kValueCap ? r.len : kValueCap;
        memcpy(r.value, out, n);
        r.value_len = n;
    }
    return st;
}

CivmlStatus CIVML_CDECL wrap_init(CivmlModule* self, const CivmlHostApi* api) {
    g_init_ran = true;
    return module_init(self, api);
}
CivmlStatus CIVML_CDECL wrap_on_phase(CivmlModule* self, const CivmlPhaseInfo* info) {
    if (info != nullptr && info->phase < 32u) {
        g_phases |= 1u << info->phase;
    }
    return module_on_phase(self, info);
}

const char* status_word(CivmlStatus st) {
    switch (st) {
        case CIVML_OK: return "ok";
        case CIVML_ERR_ARGUMENT: return "argument";
        case CIVML_ERR_PHASE: return "phase";
        case CIVML_ERR_NOT_FOUND: return "not-found";
        case CIVML_ERR_BUFFER: return "buffer";
        case CIVML_ERR_DISABLED: return "disabled";
        case CIVML_ERR_INTERNAL: return "internal";
        default: return "other";
    }
}

void put_escaped(const char* p, size_t n) {
    for (size_t i = 0; i < n; ++i) {
        const unsigned char c = static_cast<unsigned char>(p[i]);
        if (c < 0x21u || c > 0x7Eu || c == '\\') {
            printf("\\x%02x", c);
        } else {
            putchar(c);
        }
    }
}

// The file's bytes, NUL-terminated, in a block that lives to the end of the process (the parsed set points into it).
char* read_file(const char* path, size_t* len) {
    FILE* f = fopen(path, "rb");
    if (f == nullptr) {
        return nullptr;
    }
    size_t cap = 4096;
    size_t n = 0;
    char* buf = static_cast<char*>(malloc(cap));
    while (buf != nullptr) {
        const size_t got = fread(buf + n, 1, cap - n - 1, f);
        n += got;
        if (got == 0) {
            break;
        }
        if (n + 1 == cap) {
            char* grown = static_cast<char*>(realloc(buf, cap * 2));
            if (grown == nullptr) {
                free(buf);
                buf = nullptr;
                break;
            }
            buf = grown;
            cap *= 2;
        }
    }
    const bool bad = ferror(f) != 0;
    fclose(f);
    if (buf == nullptr || bad) {
        free(buf);
        return nullptr;
    }
    buf[n] = '\0';
    *len = n;
    return buf;
}

// The descriptor's first identity, written into the synthetic mod DLL's CodeView record (the GUID bytes as stored, then the age), so an
// adapter with an identity set is started at gamedll-ready as on its own game DLL.
void adopt_first_identity() {
    const CivmlModuleDescriptor* d = module_describe();
    if (d == nullptr || d->mod_scope == nullptr || d->mod_scope->count == 0 || d->mod_scope->identities == nullptr) {
        return;
    }
    const CivmlScopeIdentity& id = d->mod_scope->identities[0];
    for (unsigned i = 0; i < 16; ++i) {
        hostfx::g_arena->mod.bytes[pebuild::kCodeViewRva + 4 + i] = id.guid[i];
    }
    pebuild::put32(&hostfx::g_arena->mod, pebuild::kCodeViewRva + 20, id.age);
}

int usage() {
    fprintf(stderr, "usage: option-reads [--config FILE] [--mod-folder NAME | --mod-base] [--exe-build LABEL]\n");
    return 2;
}

}  // namespace

int main(int argc, char** argv) {
    const char* config_path = nullptr;
    const char* mod_folder = nullptr;
    bool mod_base = false;
    const char* exe_build = "";
    for (int i = 1; i < argc; ++i) {
        if (strcmp(argv[i], "--config") == 0 && i + 1 < argc) {
            config_path = argv[++i];
        } else if (strcmp(argv[i], "--mod-folder") == 0 && i + 1 < argc) {
            mod_folder = argv[++i];
        } else if (strcmp(argv[i], "--mod-base") == 0) {
            mod_base = true;
        } else if (strcmp(argv[i], "--exe-build") == 0 && i + 1 < argc) {
            exe_build = argv[++i];
        } else {
            return usage();
        }
    }
    if (mod_base && mod_folder != nullptr) {
        return usage();
    }
    const civ4ml::ConfigSet* cfg = nullptr;
    char* text = nullptr;   // the configuration's bytes: the parsed set points into them, so they are freed only at the end
    if (config_path != nullptr) {
        size_t len = 0;
        text = read_file(config_path, &len);
        if (text == nullptr) {
            fprintf(stderr, "option-reads: cannot read %s\n", config_path);
            return 2;
        }
        static civ4ml::ConfigSet set;
        civ4ml::config_parse_heap(text, len, &set);
        if (set.status != civ4ml::kConfigOk) {
            printf("config=rejected reason=%s\n", set.reason != nullptr ? set.reason : "?");
            free(text);
            return 3;
        }
        cfg = &set;
    }
    hostfx::g_env_mod_kind = mod_base ? CIVML_MOD_BASE : (mod_folder != nullptr ? CIVML_MOD_FOLDER : CIVML_MOD_UNKNOWN);
    hostfx::g_env_mod_folder = mod_folder;
    civ4ml::Host* h = hostfx::fresh_host(cfg);
    hostfx::reset_fakes();
    h->env.exe_build_label = exe_build;
    adopt_first_identity();
    g_host_option_get = h->api.option_get;
    h->api.option_get = record_option_get;

    civ4ml::HostModuleExports e = {module_describe, wrap_init, wrap_on_phase, module_shutdown};
    printf("module=%s\n", OR_DLL_FILE);
    if (civ4ml::host_add_module(h, e, OR_DLL_FILE) != CIVML_OK) {
        fprintf(stderr, "option-reads: the loader's module host refused the module\n%s", hostfx::g_log);
        free(text);
        return 1;
    }
    civ4ml::host_start(h);
    civ4ml::host_code_ready(h, true);
    civ4ml::host_mod_loaded(h, hostfx::mod_span(), true, nullptr, CIVML_LOCK_HELD_BY_SELF);
    civ4ml::host_library_loaded(h, hostfx::mod_span(), true, nullptr, 0, false);
    civ4ml::host_safe_point(h);
    civ4ml::host_python_ready(h);
    civ4ml::host_d3d_ready(h);
    civ4ml::host_safe_point(h);
    civ4ml::host_exit(h);

    printf("init=%d\n", g_init_ran ? 1 : 0);
    static const char* const kPhaseWords[8] = {"?", "loaded", "code-ready", "gamedll-mapped", "gamedll-ready", "python-ready",
                                               "d3d-ready", "shutdown"};
    printf("phases=");
    bool any = false;
    for (unsigned p = 1; p < 8; ++p) {
        if ((g_phases & (1u << p)) != 0) {
            printf("%s%s", any ? "," : "", kPhaseWords[p]);
            any = true;
        }
    }
    printf("%s\n", any ? "" : "none");
    for (unsigned i = 0; i < g_read_count; ++i) {
        const Read& r = g_reads[i];
        printf("read key=");
        put_escaped(r.key, strlen(r.key));
        printf("%s status=%s len=%u value=", r.key_cut ? " key-cut=1" : "", status_word(r.status), r.len);
        put_escaped(r.value, r.value_len);
        putchar('\n');
    }
    if (g_reads_dropped) {
        printf("reads-dropped=1\n");
    }
    free(text);
    return 0;
}

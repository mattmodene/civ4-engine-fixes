// tools/ini-check.cpp
//
// Purpose: a host-side command that reads a civ4ml.ini with the loader's own parser (config_parse, the HOST-004
//          reader of support/ini.cpp, compiled in place from a civ4-mod-loader checkout, never copied here) and
//          prints what it found. `make stage-play` and `make stage-test` run it over the merged configuration so the staged file is accepted
//          by the parser the loader runs, not by a second one written here. It is a development tool: it is never
//          linked into a module DLL, so the module subset rules do not apply to it.
// Authors: Matt Modene (@mattmodene)
//
// Usage: ini-check FILE      (FILE of `-` reads standard input)
// Output: on acceptance, one `module NAME` line per module section, in file order, and exit 0. On rejection,
//         `ini-check: rejected: reason=WORD line=N` on stderr and exit 1. Unreadable file or usage: exit 2.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "support/ini.h"

using namespace civ4ml;

int main(int argc, char** argv) {
    if (argc != 2) { fprintf(stderr, "usage: ini-check FILE\n"); return 2; }
    FILE* f = strcmp(argv[1], "-") == 0 ? stdin : fopen(argv[1], "rb");
    if (!f) { fprintf(stderr, "ini-check: cannot read %s\n", argv[1]); return 2; }
    // The loader has no size or line limit (HOST-004 item 3): read the whole input, then count first and take the
    // module and option tables from the heap, as the loader's core does.
    size_t cap = 1 << 16, n = 0;
    char* buf = (char*)malloc(cap);
    if (!buf) { fprintf(stderr, "ini-check: out of memory\n"); return 2; }
    for (;;) {
        if (n == cap) {
            cap *= 2;
            char* bigger = (char*)realloc(buf, cap);
            if (!bigger) { free(buf); fprintf(stderr, "ini-check: out of memory\n"); return 2; }
            buf = bigger;
        }
        const size_t got = fread(buf + n, 1, cap - n, f);
        n += got;
        if (got == 0) break;
    }
    int err = ferror(f);
    if (f != stdin) fclose(f);
    if (err) { free(buf); fprintf(stderr, "ini-check: read error on %s\n", argv[1]); return 2; }
    const ConfigCounts need = config_count(buf, n);
    ConfigModule* modules = (ConfigModule*)calloc(need.modules ? need.modules : 1, sizeof(ConfigModule));
    ConfigOption* options = (ConfigOption*)calloc(need.options ? need.options : 1, sizeof(ConfigOption));
    ConfigSet* set = (ConfigSet*)calloc(1, sizeof(ConfigSet));
    if (!modules || !options || !set) { free(buf); free(modules); free(options); free(set); fprintf(stderr, "ini-check: out of memory\n"); return 2; }
    config_parse(buf, n, modules, options, need, set);
    int rc = 0;
    if (set->status != kConfigOk) {
        fprintf(stderr, "ini-check: rejected: reason=%s line=%u\n", set->reason ? set->reason : "unknown", set->error_line);
        rc = 1;
    } else {
        for (unsigned i = 0; i < set->module_count; ++i)
            printf("module %.*s\n", (int)set->modules[i].name_len, set->modules[i].name);
    }
    free(buf);
    free(modules);
    free(options);
    free(set);
    return rc;
}

/* sdk/civml_sdk.h
 *
 * Purpose: the module ABI of the loader (SDK-001 item 11, field for field): the four module
 *          exports, the descriptor, the HostApi, the window and site types, the status codes
 *          and the ABI version. Valid C11 and C++20; fixed-width types only; no CRT object,
 *          no loader-private type, no other header of this project.
 * Authors: Matt Modene (@mattmodene)
 *
 * THE ABI IS APPEND-ONLY (SDK-001 item 2, 11.1). Within a major version, fields, functions,
 * constants, status codes, site kinds, phase flags and `needs` bits are only ever added
 * at the end. Nothing is renamed, reordered, resized or given a new meaning, and a reserved
 * bit or value stays reserved until it is defined. A change that cannot be an append is a
 * new CIVML_ABI_MAJOR.
 *
 * No enum, bool, size_t or bit-field appears in a struct or a signature: their width is the
 * compiler's choice and the two sides may be built by different toolchains. Every enumerated
 * value is a uint32_t with a #define constant; zero means "not declared" in every enumerated
 * field of the descriptor, and no defined value is zero.
 *
 * Layouts are the i686 ones (every pointer 4 bytes) and are asserted at compile time under
 * __i386__ or _M_IX86 only, so the header-as-C check still compiles on a 64-bit host.
 *
 * Ownership: whatever a module passes in a call is the caller's and the loader copies what it
 * keeps before the call returns. Whatever the loader hands out (the HostApi, the strings in
 * CivmlHostInfo and CivmlModDllIdentity) is the loader's and valid for the life of the process.
 * The one exception is `original_out` of detour and interpose: the module's own storage,
 * written by the loader later, so it must be valid for the process (a static). Module DLLs are
 * never unloaded while the process runs. Strings are UTF-8.
 *
 * Calling a __thiscall export, or writing a replacement for one: civml_thiscall.h.
 */
#ifndef CIVML_SDK_SDK_H
#define CIVML_SDK_SDK_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ---- Calling convention (11.1): every module export and HostApi function is __cdecl.
 * Spelled out; empty where the convention does not exist. */
#if defined(_WIN32) && (defined(__i386__) || defined(_M_IX86))
#define CIVML_CDECL __cdecl
#else
#define CIVML_CDECL
#endif

/* ---- Versioning (item 9, 11.2). The major is the ABI generation; the minor counts append
 * steps within it. A module states the version it needs in `abi_required`; the loader refuses
 * it before module_init when the majors differ or when its own minor is below the module's.
 * This header is version 1.7: 1.0, plus `mod_folder` (1.1, the HostApi function at offset 76), plus the needs bit
 * CIVML_NEEDS_AFTER_CODE_READY (1.2, no layout change), plus the map watch (1.3: `map_watch` at offset 80 and `map_state`
 * at 84, CivmlMapEvent and CivmlMapState), plus the Python-to-module service bridge (1.4: `py_service_register` at offset 88,
 * CivmlServiceRequest), plus the PDB field offsets (1.5: `field_offset` at offset 92, CIVML_ERR_NO_PDB_MAP and CIVML_ERR_PDB_AGE),
 * plus the member and data-symbol type summaries (1.6: `field_info` at offset 96 and `data_symbol` at 100, CivmlTypeSummary,
 * CivmlFieldInfo, CivmlDataInfo, the CIVML_TYPE_* kinds and flags, and CIVML_ERR_TYPE_MISMATCH, which only the helpers of
 * civml_field.h return),
 * plus the claimed data writes (1.7: `data_claim` at offset 104 and `data_write` at 108; no new struct, constant or status).
 * A module built against 1.0 to 1.6 runs on a 1.7 loader unchanged: nothing it uses moved or changed
 * meaning. */
#define CIVML_ABI_MAJOR 1u
/* Each append step (a minor bump, SDK-001 11.2, 11.12) edits, in the same change: CIVML_ABI_MINOR
 * here, the `CIVML_ABI_VERSION == ...` assertion below to the new value, and the `sizeof` and
 * `offsetof` assertions of every struct that grew (a new line for each appended field, the new
 * total for the struct). A failing assertion in an append is the tripwire working, not an
 * accident; tests/native/test_sdk_abi.cpp is updated with it. */
#define CIVML_ABI_MINOR 7u
/* The descriptor's `mod_scope` (offset 32; SDK-001 11.4): a non-null `mod_scope` is the adapter's identity set
 * (CivmlModScope, CivmlScopeIdentity), and the module starts only when it holds the mod DLL's CodeView GUID and
 * age. */
#define CIVML_ABI_VERSION ((CIVML_ABI_MAJOR << 16) | CIVML_ABI_MINOR)
#define CIVML_ABI_VERSION_MAJOR(v) ((uint32_t)(v) >> 16)
#define CIVML_ABI_VERSION_MINOR(v) ((uint32_t)(v) & 0xFFFFu)

/* ---- Status (11.7). The codes are appended only; a module treats any non-zero code it does
 * not know as failure. The log word of each is in the comment. */
typedef uint32_t CivmlStatus;
#define CIVML_OK                0u
#define CIVML_ERR_ARGUMENT      1u  /* argument      */
#define CIVML_ERR_LOADER_LOCK   2u  /* loader-lock   */
#define CIVML_ERR_PHASE         3u  /* phase         */
#define CIVML_ERR_NOT_FOUND     4u  /* not-found     */
#define CIVML_ERR_MISMATCH      5u  /* offset-miss   */
#define CIVML_ERR_CONFLICT      6u  /* conflict      */
#define CIVML_ERR_LIMIT         7u  /* limit         */
#define CIVML_ERR_BUFFER        8u  /* buffer        */
#define CIVML_ERR_UNSUPPORTED   9u  /* unsupported   */
#define CIVML_ERR_NOT_PERMITTED 10u /* not-permitted */
#define CIVML_ERR_DISABLED      11u /* disabled      */
#define CIVML_ERR_INTERNAL      12u /* internal      */
#define CIVML_ERR_MODULE        13u /* module: a module's own return, failed for its own reason */
#define CIVML_ERR_PYTHON        14u /* python (SDK-003): Python raised, an import failed, or a result was of the wrong type or range */
#define CIVML_ERR_NO_PDB_MAP    15u /* no-pdb-map (ABI 1.5, field_offset): no symbol map holds this mod DLL's GUID */
#define CIVML_ERR_PDB_AGE       16u /* pdb-age (ABI 1.5, field_offset): a map of this GUID exists, but of another age than the DLL's */
#define CIVML_ERR_TYPE_MISMATCH 17u /* type-mismatch (ABI 1.6): a field's or data symbol's kind, size or signedness is not one the module accepts.
                                     * Returned only by the helpers of civml_field.h, never by the loader. */

/* ---- Module handle (11.1): incomplete; the loader passes it to every export and the module
 * passes it back as the first argument of every HostApi call. */
typedef struct CivmlModule CivmlModule;

/* ---- Descriptor (item 3, 11.4): 36 bytes, the module's static storage. */

/* ---- Adapter scope (HOOK-003 item 3, CEF-003 item 2): the mod builds an adapter supports. An adapter's
 * descriptor points `mod_scope` at one of these (static storage); the loader holds the module until
 * `gamedll-ready` and initialises it only when the mod DLL's CodeView identity equals one entry: the GUID
 * bytes as stored in the RSDS record (CivmlModDllIdentity.guid) and the DLL's own CodeView age, both exactly.
 * A DLL with no readable CodeView record matches nothing. No other field is compared; the PDB's age is the
 * map's business (HOOK-004 item 3), not the identity's. An adapter that must run on whatever mod DLL loads (a scan-located
 * adapter) names no scope: it sets CIVML_NEEDS_MOD_ADAPTER and leaves `mod_scope` null. */
typedef struct CivmlScopeIdentity {
    uint8_t  guid[16]; /*  0: the CodeView GUID bytes as stored          */
    uint32_t age;      /* 16: the DLL's CodeView age                     */
} CivmlScopeIdentity;  /* 20 bytes */

typedef struct CivmlModScope {
    uint32_t                   struct_size; /*  0: the module's sizeof(CivmlModScope); at least 12 */
    uint32_t                   count;       /*  4: 1 or more (no upper limit: the loader reads the list in place) */
    const CivmlScopeIdentity*  identities;  /*  8: `count` entries, in the module's static storage */
} CivmlModScope;

#define CIVML_TARGET_EXE     1u
#define CIVML_TARGET_MOD_DLL 2u
#define CIVML_TARGET_BOTH    3u /* the two bits */

#define CIVML_EFFECT_PRESENTATION 1u
#define CIVML_EFFECT_GAMESTATE    2u

#define CIVML_STATE_NONE    1u
#define CIVML_STATE_DERIVED 2u
#define CIVML_STATE_SIDECAR 3u

/* ---- The `needs` vocabulary (11.5). Every other bit is reserved and must be zero. */
#define CIVML_NEEDS_GAMEDLL_MAPPED 0x1u /* formerly pre-init */
#define CIVML_NEEDS_GAMEDLL_READY  0x2u /* formerly pre-first-exe-call */
#define CIVML_NEEDS_PDB_MAP        0x4u /* a PDB map matching the mod DLL (HOOK-004); a module that uses CIVML_SITE_PDB_SYMBOL declares it */
#define CIVML_NEEDS_PYTHON_READY   0x8u
#define CIVML_NEEDS_SESSION_GATE   0x10u /* the module honours the per-game session gate (SDK-002 item 6): it calls `session_gate` (11.8) at each new map and each load before it acts, and leaves the game alone when the verdict is inert */
/* (SDK-001 11.4 and 11.5, HOOK-003 items 3 and 4): the module is an ADAPTER OF WHATEVER MOD DLL
 * LOADS, with no identity set and no folder scope ("It attempts to load if it's configured. Period.", owner, 2026-12-08).
 * Like an adapter with a `mod_scope`, it is held until `gamedll-ready` and may write into the mod DLL (a detour at a
 * CIVML_SITE_WINDOW, CIVML_SITE_PDB_SYMBOL or CIVML_SITE_SCAN site there; never `patch`). Unlike one, nothing about the mod
 * DLL is compared: once the mod DLL is mapped it is started, and only its hashed windows decide what is written (HOOK-001
 * item 1). The mod DLL's GUID, age and folder are log context, never a gate. Exclusive with `mod_scope`: a descriptor that
 * sets both is refused (`adapter-scope-conflict`). A module that declares neither is not an adapter and is refused every
 * mod-DLL write by build address (CIVML_ERR_NOT_PERMITTED). When no
 * mod DLL ever loads, the module is never started and the loader says so at exit (`not-loaded reason=no-mod-dll`); when one
 * was mapped but `gamedll-ready` never came, the reason is `mod-not-ready` (owner, 2026-12-08). */
#define CIVML_NEEDS_MOD_ADAPTER    0x20u
/* (ABI 1.2; SDK-001 11.5, HOST-002 rule 11): START ME AFTER `code-ready`. The module is held at start and started (module_init,
 * then its exe plan committed at once) in context C as soon as `code-ready` is delivered, whether or not a mod DLL ever loads.
 * Inside that module_init an exe site_verify answers (it is CIVML_ERR_PHASE before `code-ready`), so a module can locate an
 * exe window there, by its table or by verifying candidate RVAs, and register the detour it found. It is NOT an adapter and
 * gets no adapter permission: a mod-DLL window, scan or PDB site is CIVML_ERR_NOT_PERMITTED as for any module without an
 * adapter role. Refused at describe beside a `mod_scope` or CIVML_NEEDS_MOD_ADAPTER (`adapter-code-ready-conflict`): an
 * adapter is held to `gamedll-ready`, later than `code-ready`, already. Like any held module it cannot have
 * CIVML_NEEDS_GAMEDLL_MAPPED (`held-impossible reason=needs-gamedll-mapped`). Its exe plan is committed after every module
 * started at the first safe point, so it loses a claim conflict. When `code-ready` never comes the module is never started
 * and the loader says so at exit (`not-loaded reason=no-code-ready`). */
#define CIVML_NEEDS_AFTER_CODE_READY 0x40u

/* The field is named `needs` (owner decision, 2026-11-30; SDK-001 11.4): `requires` is a keyword
 * in C++20, so it cannot be a member name in a header that compiles as C++20. */
typedef struct CivmlModuleDescriptor {
    uint32_t             struct_size;  /*  0: the module's sizeof; at least 36           */
    uint32_t             abi_required; /*  4: CIVML_ABI_VERSION of the header built with */
    const char*          name;         /*  8: 1..64 bytes of A-Z a-z 0-9 . _ -; equals the DLL file stem (11.4) */
    const char*          version;      /* 12: 1..64 bytes; display only                   */
    uint32_t             target_kind;  /* 16: CIVML_TARGET_*                              */
    uint32_t             effect;       /* 20: CIVML_EFFECT_*                              */
    uint32_t             state;        /* 24: CIVML_STATE_*                               */
    uint32_t             needs;        /* 28: CIVML_NEEDS_* bits                          */
    const CivmlModScope* mod_scope;    /* 32: null means any (an adapter of any mod DLL sets CIVML_NEEDS_MOD_ADAPTER instead); else the adapter's identity set */
} CivmlModuleDescriptor;

/* ---- Phases, contexts and CivmlPhaseInfo (11.6). Loader-owned, 16 bytes. */
#define CIVML_PHASE_LOADED         1u
#define CIVML_PHASE_CODE_READY     2u
#define CIVML_PHASE_GAMEDLL_MAPPED 3u
#define CIVML_PHASE_GAMEDLL_READY  4u
#define CIVML_PHASE_PYTHON_READY   5u
#define CIVML_PHASE_D3D_READY      6u
/* The shutdown phase is delivered when the exe calls ExitProcess, on that thread, outside the
 * loader lock and before any DLL detaches: context C, so the handler may make the context C read
 * calls and registers nothing (owner decision 2026-11-30, HOST-002). A process that ends another way
 * (TerminateProcess, a crash) delivers none. (Distinct from the module_shutdown export, which runs in
 * context C when the loader disables a module.) */
#define CIVML_PHASE_SHUTDOWN       7u

/* The three contexts a call or a phase runs in (HOST-002; SDK-001 11.8):
 *   A  process attach or detach, under the loader lock; no module code runs here.
 *   B  a load-notification callback, under the loader lock; in-memory work only.
 *   C  the loader's safe point, outside the lock; module_init and the registration calls. */
#define CIVML_CTX_A 1u
#define CIVML_CTX_B 2u
#define CIVML_CTX_C 3u

#define CIVML_PHASE_F_REPLAYED 0x1u /* the phase had already happened at registration */
#define CIVML_PHASE_F_LATE     0x2u /* the phase's own guarantee did not hold */

typedef struct CivmlPhaseInfo {
    uint32_t struct_size; /*  0 */
    uint32_t phase;       /*  4: CIVML_PHASE_*   */
    uint32_t context;     /*  8: CIVML_CTX_*     */
    uint32_t flags;       /* 12: CIVML_PHASE_F_* */
} CivmlPhaseInfo;

/* ---- Window and site descriptors (11.9). */
#define CIVML_WINDOW_SHA256_SIZE 32u

/* Field for field the matcher's CivmlSigWindow (core/sigmatch.h); the loader asserts the two
 * layouts equal (tests/native/test_sdk_abi.cpp). No struct_size: its form is CML-002's. */
typedef struct CivmlWindow {
    const uint8_t* mask;                              /*  0: `length` bytes, each 0xFF matched or 0x00 wildcard */
    uint32_t       length;                            /*  4 */
    uint32_t       rva;                               /*  8: relative to the base of the image the site names */
    uint8_t        sha256[CIVML_WINDOW_SHA256_SIZE];  /* 12: hash of the window, masked bytes read as zero */
} CivmlWindow;

#define CIVML_IMAGE_EXE     1u
#define CIVML_IMAGE_MOD_DLL 2u

#define CIVML_SITE_WINDOW 1u /* `window` and `offset`; export_name null */
#define CIVML_SITE_EXPORT 2u /* `export_name`; window null and offset 0 in v1 */
/* (HOOK-004, SDK-001 11.12): an address the user's own PDB map holds for `symbol` (the decorated name an
 * adapter's request list names), in the mod DLL only (image CIVML_IMAGE_MOD_DLL; the exe has no PDB map). `window`
 * is REQUIRED: the hashed expected bytes (HOOK-001) that the loader verifies at the symbol's address before anything
 * is written. For this kind `window->rva` is the byte distance from the symbol's address to the window's first byte
 * and not an image address. v1 PDB sites are entry windows, so it must be 0: `site_verify` and `detour` refuse any
 * other value with CIVML_ERR_ARGUMENT (SDK-001 11.8, HOOK-004 item 7). `offset` is below window->length as for
 * CIVML_SITE_WINDOW; export_name is null. The module must declare CIVML_NEEDS_PDB_MAP. A `site_verify` that does not
 * resolve logs one WARN line naming the site and `reason=no-pdb-map`, `symbol-not-found` or `offset-miss`. */
#define CIVML_SITE_PDB_SYMBOL 3u
/* (SDK-001 11.9 and 11.12, HOOK-001 item 1, HOOK-002 item 5): a window the loader LOCATES by
 * scanning the executable sections of the mod DLL (image CIVML_IMAGE_MOD_DLL only; on the exe it is
 * CIVML_ERR_NOT_PERMITTED: the exe stays offset-only). Adapters only (a `mod_scope` or CIVML_NEEDS_MOD_ADAPTER); `detour`
 * and `site_verify` accept it, `patch` refuses it. `window` is REQUIRED; `window->rva` is a HINT only, the RVA in the build
 * the window was taken from (the `.sighash` value, never zeroed), and it is never trusted: the scan decides. `offset` is
 * below window->length; export_name and symbol are null. The loader scans the 16-byte-aligned RVAs first and, only when
 * that finds no match, every RVA; the site resolves only when the count is EXACTLY ONE (the full scan's count when it ran),
 * and the window is hashed again at the located address before anything is written. Zero matches is `sig-not-found`
 * (CIVML_ERR_NOT_FOUND from site_verify), two or more `sig-ambiguous` (CIVML_ERR_MISMATCH); a detour that does not resolve
 * disables the module with one WARN line and writes nothing. Context C only (adapters are held to `gamedll-ready`): a scan
 * from context B is CIVML_ERR_PHASE. The result is cached for the process, so site_verify then detour scans once. */
#define CIVML_SITE_SCAN       4u

/* Module-owned. A field a kind does not use must be zero or null (CIVML_ERR_ARGUMENT otherwise). */
typedef struct CivmlSite {
    uint32_t           struct_size; /*  0: the module's sizeof; at least 28 */
    uint32_t           image;       /*  4: CIVML_IMAGE_* */
    uint32_t           kind;        /*  8: CIVML_SITE_*  */
    uint32_t           offset;      /* 12: below window->length for CIVML_SITE_WINDOW, CIVML_SITE_PDB_SYMBOL and CIVML_SITE_SCAN */
    const CivmlWindow* window;      /* 16 */
    const char*        export_name; /* 20 */
    const char*        symbol;      /* 24: CIVML_SITE_PDB_SYMBOL only (null for every other kind) */
} CivmlSite;

/* ---- Out-structs the loader fills (11.1 (c), 11.8). The caller sets struct_size to its sizeof;
 * the loader fills the fields that fit both sizes and writes back the bytes it filled. A caller
 * size below the v1 size is CIVML_ERR_ARGUMENT. */
#define CIVML_SHIM_VERSION_DLL 1u
#define CIVML_SHIM_D3D9_DLL    2u

#define CIVML_SESSION_UNKNOWN 0u
#define CIVML_SESSION_SINGLE  1u
#define CIVML_SESSION_MULTI   2u /* a network game (Pitboss included) */
/* (SDK-002 item 6, owner answer 2026-12-02): hotseat counts as single player and PBEM as network for the policy. */
#define CIVML_SESSION_HOTSEAT 3u
#define CIVML_SESSION_PBEM    4u

/* The verdict `session_gate` writes. 0 is never written. */
#define CIVML_GATE_ACTIVE 1u
#define CIVML_GATE_INERT  2u

typedef struct CivmlHostInfo {
    uint32_t    struct_size;     /*  0 */
    uint32_t    abi_version;     /*  4 */
    uint32_t    shim;            /*  8: CIVML_SHIM_*    */
    uint32_t    session_mode;    /* 12: CIVML_SESSION_* */
    const void* exe_base;        /* 16 */
    uint32_t    exe_image_size;  /* 20 */
    const char* exe_build_label; /* 24: e.g. steam-53869b61; empty on an unrecognised build */
    const char* loader_version;  /* 28 */
} CivmlHostInfo;

typedef struct CivmlModDllIdentity {
    uint32_t    struct_size;  /*  0 */
    uint32_t    identified;   /*  4: 1 when the DLL holds every name the exe delay-imports, else 0 */
    const void* base;         /*  8 */
    uint32_t    image_size;   /* 12 */
    uint32_t    file_size;    /* 16: 0 in context B; filled from gamedll-ready on */
    uint32_t    pe_timestamp; /* 20 */
    uint8_t     guid[16];     /* 24: as stored in the CodeView record */
    uint32_t    age;          /* 40 */
    const char* pdb_name;     /* 44 */
    const char* path;         /* 48: install-relative or placeholder-rooted, never absolute */
} CivmlModDllIdentity;

/* ---- HostApi (item 2, 11.8): 112 bytes (ABI 1.7; 104 in 1.6, 96 in 1.5, 92 in 1.4, 88 in 1.3, 80 in 1.1 and 1.2, 76 in 1.0), loader-owned, valid for the process. Every function
 * takes the module handle first. A module reads a field only when CIVML_HAS_FIELD says it lies
 * inside struct_size. A module that requires ABI 1.1 (abi_required) needs no check for any field
 * listed here, because the loader refuses it before module_init when its own minor is lower; a module
 * that requires 1.0 and wants `mod_folder` checks CIVML_HAS_FIELD(CivmlHostApi, api, mod_folder). */
#define CIVML_LOG_ERROR 1u
#define CIVML_LOG_WARN  2u
#define CIVML_LOG_INFO  3u
#define CIVML_LOG_DEBUG 4u

typedef void (CIVML_CDECL *CivmlLogFn)(CivmlModule* self, uint32_t level, const char* message);
typedef CivmlStatus (CIVML_CDECL *CivmlOptionGetFn)(CivmlModule* self, const char* key, char* out,
                                                    uint32_t cap, uint32_t* len);
typedef CivmlStatus (CIVML_CDECL *CivmlHostInfoFn)(CivmlModule* self, CivmlHostInfo* out);
typedef CivmlStatus (CIVML_CDECL *CivmlModDllIdentityFn)(CivmlModule* self, CivmlModDllIdentity* out);
typedef CivmlStatus (CIVML_CDECL *CivmlExportFindFn)(CivmlModule* self, uint32_t image,
                                                     const char* name, void** address);
typedef CivmlStatus (CIVML_CDECL *CivmlSiteVerifyFn)(CivmlModule* self, const CivmlSite* site,
                                                     void** address);
typedef CivmlStatus (CIVML_CDECL *CivmlPatchFn)(CivmlModule* self, const CivmlSite* site,
                                                const uint8_t* replacement, uint32_t length);
/* detour. WARNING: the calling convention is not the whole contract. The exe and the mod DLL were compiled with knowledge of
 * which registers a function changes, so a caller in the same image may go on using ECX, EDX or an SSE register after the call
 * because the original never changes it. A replacement that changes that register can crash the game or silently change a result,
 * and a compiler flag can make the fault appear or vanish. If a caller relies on a register, the replacement must keep it, and
 * `no_caller_saved_registers` alone does not: with the pinned clang it leaves out ECX of a thiscall function. How to check:
 * docs/module-author-guide.md in the loader's repository, "Before you detour a function". interpose does not have this problem:
 * it reaches only the exe's calls into the mod DLL. */
typedef CivmlStatus (CIVML_CDECL *CivmlDetourFn)(CivmlModule* self, const CivmlSite* site,
                                                 void* replacement, void** original_out);
typedef CivmlStatus (CIVML_CDECL *CivmlInterposeFn)(CivmlModule* self, const char* export_name,
                                                    void* replacement, void** original_out);
/* request_disable (11.8): the module asks to be disabled. Any thread, any context module code runs in
 * (B and C); no lock, no allocation, no logging. `reason` is a short token or NULL (`requested`); at
 * most CIVML_REQUEST_REASON_MAX bytes are kept and every byte outside a-z 0-9 - becomes '-' (a bad
 * reason never fails the call). The first call wins; CIVML_OK for it and for repeats while the module
 * runs, CIVML_ERR_ARGUMENT for a `self` that is not a loaded module, CIVML_ERR_DISABLED once it is
 * disabled. Nothing happens inside the call (a call in module_init is honoured after it returns): the
 * next safe point writes one INFO line `disabled ... reason=requested detail=<token>`, reverts both
 * plans in reverse and calls module_shutdown. Not a fault; the crash ledger does not count it.
 * Known limits:
 *  - The status is a snapshot. A call racing a disable by the loader (a fault) may return
 *    CIVML_OK although the module is already disabled; the request is then ignored, and nothing is
 *    reverted or shut down twice.
 *  - `reason` is read on the caller's thread, outside any fence: pass NULL or a pointer to a
 *    NUL-terminated string or to at least CIVML_REQUEST_REASON_MAX readable bytes. A bad pointer
 *    faults inside the loader and ends the process (`log`'s message has the same rule).
 *  - Like every HostApi function, `self` is checked to be a loaded module's handle, not the caller's
 *    own: a module that passes another module's handle disables that module. Pass only your own.
 */
#define CIVML_REQUEST_REASON_MAX 32u
typedef CivmlStatus (CIVML_CDECL *CivmlRequestDisableFn)(CivmlModule* self, const char* reason);

/* ---- The Python bridge (SDK-003 items 7 to 11).
 * Capabilities: a module announces what it does so a map script (through the `civ4ml` Python module) can decide
 * by it. The id is `<name>/<version>`: a name of 1 or more bytes of a-z 0-9 and '-', starting with a letter, then
 * '/', then a version, a positive decimal with no leading zero, of any length (compared as a digit string). There is no
 * limit on the length of an id or on the number of entries, in all or per module: the loader's table grows in blocks from
 * the system (SDK-003 item 7, CML-006). `flags` is CIVML_CAPABILITY_F_VALUED when `value` is meaningful; every other bit is
 * reserved and must be zero. */
#define CIVML_CAPABILITY_F_VALUED 0x1u

/* Out-struct of map_info (the third direction of SDK-001 11.1 (c)): 28 bytes, every field int32_t after struct_size. */
typedef struct CivmlMapInfo {
    uint32_t struct_size;     /*  0: in: the caller's sizeof; at least 28 */
    int32_t grid_width;       /*  4 */
    int32_t grid_height;      /*  8 */
    int32_t wrap_x;           /* 12: 0 or 1 */
    int32_t wrap_y;           /* 16: 0 or 1 */
    int32_t top_latitude;     /* 20 */
    int32_t bottom_latitude;  /* 24 */
} CivmlMapInfo;

/* capability_set / capability_withdraw (contexts B and C; the thread of a loader callback): CIVML_ERR_ARGUMENT for a
 * malformed id or a reserved bit; CIVML_ERR_CONFLICT for an id another module owns; CIVML_ERR_LIMIT when the table, or
 * the module's share of it, is full. withdraw removes one of the module's own ids, or every one when `id` is NULL;
 * an id the module does not own is CIVML_ERR_NOT_FOUND. A capability is reported only while its owner runs.
 * mapscript_call / map_info: the Python thread only, once the game's own Python has started; they call into the game's
 * Python (SDK-003 item 11 for every refusal: CIVML_ERR_PHASE, CIVML_ERR_LOADER_LOCK, CIVML_ERR_UNSUPPORTED) and
 * CIVML_ERR_NOT_FOUND / CIVML_ERR_PYTHON for the outcomes of item 8. `function` is 1 to 64 bytes of A-Z a-z 0-9 _,
 * starting with a letter or '_'; the result is the function's integer result. */
typedef CivmlStatus (CIVML_CDECL *CivmlCapabilitySetFn)(CivmlModule* self, const char* id, uint32_t flags, int32_t value);
typedef CivmlStatus (CIVML_CDECL *CivmlCapabilityWithdrawFn)(CivmlModule* self, const char* id);
typedef CivmlStatus (CIVML_CDECL *CivmlMapscriptCallFn)(CivmlModule* self, const char* function, int32_t* result);
typedef CivmlStatus (CIVML_CDECL *CivmlMapInfoFn)(CivmlModule* self, CivmlMapInfo* out);

/* session_gate (SDK-001 11.8, SDK-002 item 6, HOST-002 rule 9): the module asks the loader whether the policy
 * lets it act in THIS game. Call it from the game-start trigger (the map watch's CIVML_MAP_EV_INIT_BEGIN on a new map, its
 * CIVML_MAP_EV_READY with CIVML_MAP_ORIGIN_LOAD on a load) before acting on the game; keep `*verdict` until the next game start.
 * `*verdict` is written on EVERY return: CIVML_GATE_ACTIVE or CIVML_GATE_INERT (never 0), CIVML_GATE_INERT with any
 * status but CIVML_OK. `kind` may be NULL; otherwise it gets the CIVML_SESSION_* value read (UNKNOWN when the game could
 * not answer). The Python thread only (the rules of SDK-003 item 11): a call off it, or under the loader lock, returns
 * that item's status with CIVML_GATE_INERT. When the game cannot answer (the bridge is not ready, refused, Python raised,
 * a bad result) the status is CIVML_OK, the kind UNKNOWN and the verdict the safe reading: active only with
 * `multiplayer=on` in the module's base section, with one WARN line. Hotseat answers as single player, PBEM as network.
 * A `presentation` module always gets CIVML_GATE_ACTIVE. CIVML_ERR_ARGUMENT for a null `verdict` or a bad `self`,
 * CIVML_ERR_DISABLED once the module is disabled. */
typedef CivmlStatus (CIVML_CDECL *CivmlSessionGateFn)(CivmlModule* self, uint32_t* verdict, uint32_t* kind);

/* ---- The tick and the module-named Python call (SDK-001 11.8 and 11.12, SDK-003 item 14, HOST-002 rule 6).
 *
 * tick_register (context C, module_init only, like the other registrations): the module asks for `fn(self, now_ms)` to be
 * called periodically. `flags` is reserved and must be 0 (CIVML_ERR_ARGUMENT otherwise); a null `fn` is CIVML_ERR_ARGUMENT;
 * one tick a module (a second call is CIVML_ERR_CONFLICT). `now_ms` is the exe's millisecond clock (a 32-bit tick that wraps
 * after 49.7 days: compare differences, never values).
 * Where and when `fn` runs: on the PYTHON THREAD only, the thread that returned from the mod DLL's `DLLPublishToPython`
 * (SDK-003 item 11), so never before that call returned (the bridge is published, `python-ready` is on its way) and never before
 * the codec-free readiness test of item 11 has passed. It is driven by the exe's own `timeGetTime` calls (the heartbeat slot),
 * at most CIVML_TICK_HZ times a second, at the first such call from `.text` after the interval. No frame boundary is
 * claimed: the calls come from the game's own thread far more often than a frame. It is never
 * called: inside a heartbeat or any other loader call (a safe point, `module_init`, a phase handler, a load notification), nested
 * (inside itself, or inside a bridge call), under the loader lock, for a module that is not running (not started, held, refused,
 * disabled, or inside its own `module_init`), or in the interval after a call that did not return. The loader brackets each call
 * (support/deferral.h): a disable of the module waits until `fn` returned, so `module_shutdown` never runs under it. A fault in
 * `fn` is caught by the fence, and the module is disabled with an ERROR line.
 * Exclusive: the loader holds its host-call entry flag for the whole of a delivery, so no heartbeat, phase handler or other loader
 * call runs at the same time as any tick (on any thread); a heartbeat that falls due meanwhile is skipped and runs after it. A tick
 * that makes the process exit gets no `shutdown` phase. A Python error already pending when the tick starts is kept across every
 * Python call the loader makes for it.
 * What `fn` may call: `log`, `request_disable`, `mapscript_call`, `map_info`, `session_gate` and `python_call`, all of which are
 * Python-thread calls. Every other HostApi call is CIVML_ERR_PHASE from inside `fn` (it is not a loader callback). `fn` must
 * return soon: it runs on the game's own thread, inside one of the exe's own calls, so a slow `fn` delays the game.
 * Precondition of any tick (not a gap): the loader publishes the Python bridge, and so can deliver a tick, only when the python-ready
 * interposition on `DLLPublishToPython` is armed, which core/modhost.cpp arm_python_ready does for a running module or for a non-empty
 * content listing (the packages under `civ4ml/content/` listed at gamedll-ready, HOST-008 item 3); the module that registers a tick is
 * itself a running module, so its own bridge is always armed.
 *
 * python_call (the Python thread only; the refusals of SDK-003 item 11): call one function, with no argument, of one module
 * on the game's own `sys.path`, and return its integer result (an int in the signed 32-bit range; None counts as 0). Both
 * `module` and `function` are 1 to 64 bytes of A-Z a-z 0-9 _, starting with a letter or '_' (no dot, no path: a bad name is
 * CIVML_ERR_ARGUMENT). `flags` is 0 or CIVML_PYCALL_IMPORT; any other bit is CIVML_ERR_ARGUMENT. Without the flag the module must
 * already be imported (in `sys.modules`); with it, when absent the loader runs one `__import__` of `module` (the same allowance
 * as the cold load of the map script, SDK-003 item 8). Outcomes: CIVML_OK with the result in `*result`; CIVML_ERR_NOT_FOUND
 * (the module is not imported and the flag is clear or the import is blocked, or the function is missing or None);
 * CIVML_ERR_PYTHON (the import or the call raised, or the result was of the wrong type or range); the item 11 refusals
 * (CIVML_ERR_PHASE, CIVML_ERR_LOADER_LOCK, CIVML_ERR_UNSUPPORTED) and CIVML_ERR_NOT_PERMITTED for a gate-aware module that is
 * inert in this game. A call from inside the module's own `fn` is the normal use. The loader runs fixed text only; `module` and
 * `function` are used as names, never as text. */
#define CIVML_PYCALL_IMPORT 0x1u
#define CIVML_TICK_HZ       4u   /* the ceiling of tick delivery (HOST-002 rule 6): one call at most every 250 ms */

typedef void (CIVML_CDECL *CivmlTickFn)(CivmlModule* self, uint32_t now_ms);
typedef CivmlStatus (CIVML_CDECL *CivmlTickRegisterFn)(CivmlModule* self, CivmlTickFn fn, uint32_t flags);
typedef CivmlStatus (CIVML_CDECL *CivmlPythonCallFn)(CivmlModule* self, const char* module, const char* function,
                                                     uint32_t flags, int32_t* result);

/* mod_folder (ABI 1.1, SDK-001 11.8; contexts B and C on a loader-callback thread, like moddll_identity, and in every
 * phase: it reads the process's own command line, which exists from the start): reports which mod the game was started with, as
 * the folder name under `Mods`, for a module whose sidecar `mods` key (SDK-004 item 4) names the mods it supports and that must itself
 * stand down (request_disable, reason `mod-not-supported`) when the active mod is not one of them.
 *   *kind  CIVML_MOD_BASE     the unmodded game (the command line names no mod): *name is "base".
 *          CIVML_MOD_FOLDER   a mod: *name is its folder name under `Mods`, as written on the command line (1 to 64 bytes
 *                             of printable ASCII, the space included, except < > : " / \ | ? * and `,`; not starting with a space,
 *                             not ending with a space or `.`, not `.` or `..`, not a Windows device name; compare without regard to
 *                             case; SDK-001 11.8).
 *          CIVML_MOD_UNKNOWN  the host cannot say: the command line holds a `mod=` the host cannot read as a single folder under
 *                             `Mods` (a path, a name outside the grammar or called `base`), more than one `mod=`, or no
 *                             readable command line. *name is "". A module that restricts `mods` treats it as not supported.
 * The answer is the command line's, never derived from the mod DLL or its path (a mod that ships no DLL of its own runs the game's,
 * and a path outside the install gives only a file name). `name` is the loader's, valid for the process. Both pointers are required
 * (CIVML_ERR_ARGUMENT otherwise); both outputs are written on every return, as CIVML_MOD_UNKNOWN and "" unless the status is CIVML_OK. */
#define CIVML_MOD_UNKNOWN 0u
#define CIVML_MOD_BASE    1u
#define CIVML_MOD_FOLDER  2u
#define CIVML_MOD_FOLDER_MAX 255u  /* the longest folder name the host reports, without the NUL: the documented length of one Windows
                                    * name component (a folder is one component under `Mods`); no ABI step (SDK-001 11.8). `name` is
                                    * valid for the process, so a module never needs to copy it; one that does sizes its buffer
                                    * CIVML_MOD_FOLDER_MAX + 1 */

typedef CivmlStatus (CIVML_CDECL *CivmlModFolderFn)(CivmlModule* self, uint32_t* kind, const char** name);

/* ---- The map watch (ABI 1.3; SDK-001 11.8, HOST-003 item 9). The loader, not a module, watches the exe's calls into the
 * mod DLL's CvMap::reset, CvMap::init and CvMap::setupGraphical (its own delay-slot interpositions, HOST-003 item 6, armed at
 * `gamedll-ready` when a running module registered a handler and the three exports and slots exist), tells a new map from a
 * load ONCE, and tells every module that registered a handler. Under HOOK-001 item 2 one claimant holds each slot; the loader is that claimant,
 * so a module needs no interposition of its own on these calls to see a game start.
 *
 * The events, in the order the exe's calls make them (one game: [RESET] INIT_BEGIN INIT_END READY for a new map,
 * [RESET] READY for a load; the save's own reset and read run inside the game DLL and are never seen):
 *   CIVML_MAP_EV_RESET       before the exe's CvMap::reset: the game in force is torn down (quit to the menu, or leaving it
 *                            for another game), with or without init data. origin NONE. No event after reset returns.
 *   CIVML_MAP_EV_INIT_BEGIN  before the exe's CvMap::init: a new map starts. origin NEW_MAP; CIVML_MAP_F_INIT_DATA when the
 *                            call carries init data (a start decided without generation: a World Builder file or a scenario).
 *                            `game` is raised here. The place to ask session_gate for a new map (before generation).
 *   CIVML_MAP_EV_INIT_END    after CvMap::init returned: the new map exists, before its setupGraphical. Same origin and flags.
 *   CIVML_MAP_EV_READY       after CvMap::setupGraphical returned. origin NEW_MAP when it closes the new map whose INIT_BEGIN
 *                            came before it (flags as that map's), otherwise LOAD: a map read from a save is in place, and
 *                            `game` and `loads` are raised here. The place to ask session_gate for a load.
 * Where and when a handler runs: synchronously, on the thread that made the exe's call (the game's own thread, which is the
 * Python thread), inside that call, outside the loader lock, as a LOADER CALLBACK IN CONTEXT C: exclusive (the loader holds
 * its entry flag for the whole delivery, so no heartbeat, phase handler, tick or other delivery runs at the same time),
 * fenced (a fault disables the module with one ERROR line), never nested, in module start order. Inside it every context C
 * read call works (option_get, host_info, moddll_identity, export_find, site_verify, capability_set and _withdraw,
 * mod_folder, map_state), and so do the Python-thread calls (mapscript_call, map_info, session_gate, python_call) and log
 * and request_disable; the registration calls (patch, detour, interpose, tick_register, map_watch) are CIVML_ERR_PHASE.
 * A handler must return soon: the exe's call waits for it.
 * NOT DELIVERED (the classification still runs, `missed` counts it, and one WARN line names it): an exe call made while this
 * thread already holds the loader (inside a tick, a phase handler, module_init or another delivery: `reason=nested`), or
 * while another thread holds it past the bounded wait (`reason=busy`), or under the loader lock. A module that must not lose
 * an event compares `missed` (or `game`) with the last value it saw.
 * The classification: a setupGraphical return that does not close a new map is a load, whatever came before it (a reset, or
 * nothing since the last READY). The counters start at 0 and count for the process. */
#define CIVML_MAP_EV_RESET      1u
#define CIVML_MAP_EV_INIT_BEGIN 2u
#define CIVML_MAP_EV_INIT_END   3u
#define CIVML_MAP_EV_READY      4u

#define CIVML_MAP_ORIGIN_NONE    0u /* RESET, and CivmlMapState before the first READY */
#define CIVML_MAP_ORIGIN_NEW_MAP 1u
#define CIVML_MAP_ORIGIN_LOAD    2u

#define CIVML_MAP_F_INIT_DATA 0x1u /* the new map's init carried init data; every other bit is reserved and 0 */

/* Loader-owned, read-only to the handler, valid during the call only (copy what you keep). 36 bytes. */
typedef struct CivmlMapEvent {
    uint32_t struct_size; /*  0: the loader's sizeof */
    uint32_t event;       /*  4: CIVML_MAP_EV_* */
    uint32_t origin;      /*  8: CIVML_MAP_ORIGIN_* */
    uint32_t flags;       /* 12: CIVML_MAP_F_* */
    uint32_t game;        /* 16: the game number: raised by INIT_BEGIN and by a load's READY; 0 before the first */
    uint32_t new_maps;    /* 20: INIT_BEGIN events so far, this one included */
    uint32_t loads;       /* 24: loads so far, this one included */
    uint32_t resets;      /* 28: RESET events so far, this one included */
    uint32_t missed;      /* 32: events classified and not delivered so far (see NOT DELIVERED) */
} CivmlMapEvent;

/* map_state's answer: whether the watch is in place, and the counters. 32 bytes. */
#define CIVML_MAPWATCH_PENDING     1u /* not armed: before `gamedll-ready`, or no running module registered a handler then */
#define CIVML_MAPWATCH_ON          2u /* armed: the exe's calls are seen and classified */
#define CIVML_MAPWATCH_UNAVAILABLE 3u /* cannot be armed or was withdrawn (an export or slot missing, a slot another
                                       * claimant holds, a foreign slot, the mod DLL unmapped); one WARN line said why.
                                       * No module is disabled for it: the handlers are simply never called */

typedef struct CivmlMapState {
    uint32_t struct_size; /*  0: in: the caller's sizeof; at least 32 */
    uint32_t watch;       /*  4: CIVML_MAPWATCH_* */
    uint32_t origin;      /*  8: the origin of the last READY (NONE before the first) */
    uint32_t game;        /* 12 */
    uint32_t new_maps;    /* 16 */
    uint32_t loads;       /* 20 */
    uint32_t resets;      /* 24 */
    uint32_t missed;      /* 28 */
} CivmlMapState;

/* map_watch (context C, module_init only, like tick_register): register `fn` as this module's map handler. `flags` is
 * reserved and must be 0 and a null `fn` is CIVML_ERR_ARGUMENT; one handler a module (a second call is CIVML_ERR_CONFLICT).
 * Registering never fails because the watch is unavailable: ask map_state (from `gamedll-ready` on) whether it is ON.
 * map_state (any thread, any context; in-memory, no lock a caller can wait on for long): fill *out; origin, game,
 * new_maps, loads and resets are consistent with each other, while watch and missed are read separately and may differ
 * by an instant. CIVML_ERR_ARGUMENT for a null `out` or a `struct_size` below 32; CIVML_ERR_DISABLED once the module is disabled. */
typedef void (CIVML_CDECL *CivmlMapEventFn)(CivmlModule* self, const CivmlMapEvent* event);
typedef CivmlStatus (CIVML_CDECL *CivmlMapWatchFn)(CivmlModule* self, CivmlMapEventFn fn, uint32_t flags);
typedef CivmlStatus (CIVML_CDECL *CivmlMapStateFn)(CivmlModule* self, CivmlMapState* out);

/* ---- The Python-to-module service bridge (ABI 1.4; SDK-005, SDK-001 11.8). The game's Python reaches a module through two
 * members of the `civ4ml` module, `call(service, op, i1=0, i2=0, i3=0)` and `push(service, op, data)`, each returning an int. A
 * module registers a SERVICE under a versioned name (the grammar of a capability id, `<name>/<version>`: a-z 0-9 '-' from
 * a letter, '/', a positive decimal) with one handler; the handler answers every call to it. `civ4ml.has(name)` is true while the service is
 * registered by a running module (a service is announced as a capability of the same name, so the capability rules apply: no entry limit,
 * withdrawn when its module is disabled, hidden while a gate-aware module is inert).
 *
 * py_service_register (context C, module_init only, like tick_register): `flags` is reserved and must be 0, a null `fn` or a malformed
 * `name` is CIVML_ERR_ARGUMENT; a name another module holds is CIVML_ERR_CONFLICT, as is a second registration of the same name by
 * the same module; CIVML_ERR_LIMIT only when the system refuses the memory for the table (one `no-memory` line). capability_withdraw of the name withdraws the
 * service with it (and capability_set of the name by its owner keeps it registered).
 *
 * Where and when `fn` runs: synchronously inside the Python call, on the Python thread (the game's own thread, which holds the
 * interpreter lock: the caller of `civ4ml.call` holds it, and the loader neither takes nor drops it), as a LOADER CALLBACK IN CONTEXT C:
 * exclusive (the loader holds its entry flag for the whole call, so no heartbeat, phase handler, tick, map event or other service call
 * runs at the same time), fenced (a fault disables the module with one ERROR line and the call answers CIVML_SERVICE_ERR_FAULT), never
 * nested, never under the loader lock. No queue, timer, thread, clock or random draw is involved: the same sequence of calls gives
 * the same results. Inside `fn` every context C read call works (option_get, host_info, moddll_identity, export_find, site_verify,
 * capability_set and _withdraw, mod_folder, map_state), and so do the Python-thread calls (mapscript_call, map_info, session_gate,
 * python_call) and log and request_disable; the registration calls are CIVML_ERR_PHASE. A call from `fn` into Python that comes back to
 * `civ4ml.call` or `civ4ml.push` is refused (CIVML_SERVICE_ERR_PHASE). `fn` must return soon: the game's thread waits for it.
 *
 * The request is the loader's, valid during the call only: `op` is NUL-terminated and, with `data`, points into storage the loader (or
 * Python) owns and may reuse, so a handler copies what it keeps into its own static tables (SDK-001, CML-006). For CIVML_SERVICE_CALL,
 * `i1` to `i3` are the caller's ints (each in the signed 32-bit range) and `data` is null with `length` 0; for CIVML_SERVICE_PUSH the
 * ints are 0 and `data` holds the bytes of the caller's `str` (at most CIVML_SERVICE_PAYLOAD_MAX, the size a Python 2.4 `str` can hold; not NUL-terminated by contract, though
 * it is followed by one byte of 0). `op` is 1 or more bytes of A-Z a-z 0-9 _ . starting with a letter or '_'. The
 * loader reads the arguments codec-free (SDK-003 item 11): a `str` only, never `unicode`, and the `"s"` format is never used.
 *
 * The handler returns an int: 0 for success, a negative value for its own failure, a non-negative one for a count. The loader answers
 * the caller itself, and never raises, for the cases below; they are the reserved range INT32_MIN to INT32_MIN + 255, which a handler
 * must not return:
 *   CIVML_SERVICE_ERR_UNAVAILABLE  no such service, or its module is not running, is disabled, is held, or is a gate-aware module
 *                                  that is inert in this game. A caller treats it as "feature unavailable".
 *   CIVML_SERVICE_ERR_ARGUMENT     a malformed service name, op or int, a payload over the cap, or a `data` that is not a `str`.
 *   CIVML_SERVICE_ERR_PHASE        refused: under the loader lock, off the Python thread, inside a bridge call or another loader
 *                                  callback (nested), before the host started or after `shutdown`, or the host was busy past the
 *                                  bounded wait. Nothing ran; the caller may retry later.
 *   CIVML_SERVICE_ERR_FAULT        the handler faulted: the module is disabled; no result.
 * (a malformed call that Python itself rejects, such as the wrong number of arguments, raises TypeError as for every `civ4ml`
 * function.) */
#define CIVML_SERVICE_CALL        1u
#define CIVML_SERVICE_PUSH        2u
#define CIVML_SERVICE_PAYLOAD_MAX 2147483647u
#define CIVML_SERVICE_ERR_UNAVAILABLE (-2147483647)   /* INT32_MIN + 1 */
#define CIVML_SERVICE_ERR_ARGUMENT    (-2147483646)   /* INT32_MIN + 2 */
#define CIVML_SERVICE_ERR_PHASE       (-2147483645)   /* INT32_MIN + 3 */
#define CIVML_SERVICE_ERR_FAULT       (-2147483644)   /* INT32_MIN + 4 */

typedef struct CivmlServiceRequest {
    uint32_t       struct_size; /*  0: the loader's sizeof */
    uint32_t       kind;        /*  4: CIVML_SERVICE_CALL or CIVML_SERVICE_PUSH */
    const char*    op;          /*  8: NUL-terminated */
    int32_t        i1;          /* 12 */
    int32_t        i2;          /* 16 */
    int32_t        i3;          /* 20 */
    const uint8_t* data;        /* 24: PUSH: the payload; CALL: null */
    uint32_t       length;      /* 28: bytes of `data` */
} CivmlServiceRequest;          /* 32 bytes */

typedef int32_t (CIVML_CDECL *CivmlServiceFn)(CivmlModule* self, const CivmlServiceRequest* request);
typedef CivmlStatus (CIVML_CDECL *CivmlServiceRegisterFn)(CivmlModule* self, const char* name, CivmlServiceFn fn, uint32_t flags);

/* ---- field_offset (ABI 1.5; HOOK-004 A2 and A4, B1b): the byte offset of a data member inside its class, from the PDB's type
 * stream, through the local map the map tool wrote (the loader never opens a PDB; the offset was put in the map by the tool, from a
 * request line `field Class::member`). `name` is `Class::member` as the PDB spells the class (a namespace or outer class is part of
 * it): printable ASCII without a space, the class everything before the LAST "::", both parts non-empty; 255 bytes at most.
 * The result is written to `*out` ONLY on CIVML_OK, and is the member's offset from the start of the class (for a member inherited
 * from a base, the base's offset added); it is the number for the mod DLL's own build, which the map is named by (its GUID and
 * age). Nothing verifies it against the DLL's bytes (HOOK-004 A7): an adapter that needs more certainty checks a sentinel itself.
 *
 * Allowed from context B and context C, and from a phase handler or a tick or a service handler; needs CIVML_NEEDS_PDB_MAP (else
 * CIVML_ERR_NOT_PERMITTED), like a PDB-symbol site. Statuses, each different:
 *   CIVML_OK              found.
 *   CIVML_ERR_NOT_FOUND   a map of this build exists and has no such field (the tool was not asked for it, or the PDB has no such
 *                         member; the tool refuses to write a map for a bit-field, a static member, a member of a union or
 *                         a member reached only through a virtual base, naming it `bad-field`, so no loader meets one;
 *                         `field-not-found` in the tool means only that the name is absent).
 *   CIVML_ERR_NO_PDB_MAP  no map holds this mod DLL's GUID (or the DLL has no CodeView record).
 *   CIVML_ERR_PDB_AGE     a map of this GUID exists but of another age: it was made from a PDB that is not this build's.
 *   CIVML_ERR_PHASE       the mod DLL is not loaded yet.
 *   CIVML_ERR_ARGUMENT    a null pointer or a malformed name.
 * A module that finds no field disables itself with `request_disable`, as it does for a missing symbol. */
typedef CivmlStatus (CIVML_CDECL *CivmlFieldOffsetFn)(CivmlModule* self, const char* name, uint32_t* out);

/* ---- Type summaries and field_info / data_symbol (ABI 1.6; SDK-001 11.8, HOOK-004 C1 to C5). The map holds, for each field and each
 * data symbol it was asked for, a summary of the object's type; the loader hands it on unchanged. Every entry the map holds is
 * answered CIVML_OK, an opaque one included: whether the type suits the module is the module's call (the helpers of civml_field.h
 * judge it and answer CIVML_ERR_TYPE_MISMATCH). */
#define CIVML_TYPE_INT     1u /* integer, wchar_t and a plain char included; CIVML_TYPE_F_SIGNED says whether it is signed */
#define CIVML_TYPE_BOOL    2u
#define CIVML_TYPE_FLOAT   3u
#define CIVML_TYPE_ENUM    4u /* the underlying type's size; CIVML_TYPE_F_SIGNED from the underlying type */
#define CIVML_TYPE_POINTER 5u /* a pointer or a reference */
#define CIVML_TYPE_ARRAY   6u /* flags, elem_size and elem_kind are the innermost element's; size is the total bytes */
#define CIVML_TYPE_RECORD  7u /* a class, struct or union held by value */
#define CIVML_TYPE_OPAQUE  8u /* a type the walk does not describe; size may be 0 */
#define CIVML_TYPE_F_SIGNED     0x1u /* of the innermost element */
#define CIVML_TYPE_F_PLAIN_CHAR 0x2u /* a plain `char` (signedness is a compiler option): never reported signed */

/* Fixed at 20 bytes, no pointer; embedded in CivmlFieldInfo and CivmlDataInfo and never grown. */
typedef struct CivmlTypeSummary {
    uint32_t size;      /*  0: bytes (an array's total); 0 only for an opaque, a record or an array of unknown size */
    uint32_t kind;      /*  4: CIVML_TYPE_*; never 0 in a filled summary */
    uint32_t flags;     /*  8: CIVML_TYPE_F_* */
    uint32_t elem_size; /* 12: the innermost element's size; equal to `size` unless kind is CIVML_TYPE_ARRAY */
    uint32_t elem_kind; /* 16: the innermost element's kind; equal to `kind` unless kind is CIVML_TYPE_ARRAY; never an array */
} CivmlTypeSummary;

/* Direction (c) of SDK-001 11.1: the caller sets `struct_size` to its sizeof (at least 28, else CIVML_ERR_ARGUMENT); the loader
 * writes `*out` only on CIVML_OK and sets struct_size to the bytes it filled. */
typedef struct CivmlFieldInfo {
    uint32_t         struct_size; /*  0 */
    uint32_t         offset;      /*  4: equal to field_offset's answer */
    CivmlTypeSummary type;        /*  8 */
} CivmlFieldInfo;                 /* 28 bytes */

typedef struct CivmlDataInfo {
    uint32_t         struct_size; /*  0 */
    const void*      address;     /*  4: the object in the loaded mod DLL (its base plus the map's relative address); the loader never reads or writes it */
    CivmlTypeSummary type;        /*  8 */
} CivmlDataInfo;                  /* 28 bytes on i686 */

/* field_info (ABI 1.6): as field_offset (contexts B and C, the needs bit CIVML_NEEDS_PDB_MAP, the same statuses in the same order),
 * and fills the offset and the type summary. data_symbol (ABI 1.6) takes the UNDECORATED name of a data symbol (`Class::member` for
 * a static member; 1 to 255 printable ASCII characters, no space) and fills the object's address and the type summary; an absent
 * name, or an address outside the mod DLL's image, is CIVML_ERR_NOT_FOUND. A format-1 map answers CIVML_ERR_NO_PDB_MAP. No log line
 * carries an offset, an address or a relative address. The typed, checked entry for a module is sdk/civml_field.h. */
typedef CivmlStatus (CIVML_CDECL *CivmlFieldInfoFn)(CivmlModule* self, const char* name, CivmlFieldInfo* out);
typedef CivmlStatus (CIVML_CDECL *CivmlDataSymbolFn)(CivmlModule* self, const char* name, CivmlDataInfo* out);

/* ---- Data claim and data write (ABI 1.7; SDK-001 11.8, HOOK-001 item 9). A static datum is a variable inside the exe or mod DLL
 * image: a module claims its range once, then writes it only through data_write. `length` is 1, 2 or 4 and `address` a multiple of it.
 * The address comes from a verified window (site_verify) or a PDB data symbol (data_symbol); the loader cannot check that it does.
 *
 * data_claim: context C, inside a loader callback (module_init, module_on_phase, a map event handler or a Python service handler;
 * CIVML_ERR_PHASE from a module tick). In this order:
 * CIVML_ERR_ARGUMENT (null, length, alignment, `self`); CIVML_ERR_DISABLED; CIVML_ERR_LOADER_LOCK (context B); CIVML_ERR_PHASE (not on
 * the thread of a loader callback); CIVML_ERR_ARGUMENT (not wholly inside the exe or the mapped mod DLL); CIVML_ERR_NOT_PERMITTED (page
 * not committed, or executable); CIVML_ERR_CONFLICT (overlaps any live claim, the caller's own included: both holders are logged and
 * the CALLER IS DISABLED at the next safe point, in module_init after it returns); CIVML_ERR_LIMIT (no memory). Never claim an import
 * or delay-import slot: use interpose.
 *
 * data_write: any thread, contexts B and C. Replaces the target with `value` only if it holds `expected`, in one sequentially consistent
 * compare-and-swap; on any status but CIVML_OK nothing is written. `expected` and `value` need not be aligned. In this order:
 * CIVML_ERR_ARGUMENT (null, length, alignment, `self`); CIVML_ERR_DISABLED (the module's module_shutdown has returned);
 * CIVML_ERR_NOT_PERMITTED (inside the exe or mod DLL image and not wholly inside one claim of the caller; then: page not committed,
 * guarded, or neither read-write nor write-copy); CIVML_ERR_MISMATCH (the target does not hold `expected`). No lock, no allocation, no
 * log line, no page-protection change: log the status yourself. For occasional writes, not per-frame ones.
 *
 * A heap address (outside both images) has no claim and no conflict detection. The loader reverts no data: restore what you must with
 * data_write, which keeps working for a disabled module until its module_shutdown returns; its claims are released then. */
typedef CivmlStatus (CIVML_CDECL *CivmlDataClaimFn)(CivmlModule* self, void* address, uint32_t length);
typedef CivmlStatus (CIVML_CDECL *CivmlDataWriteFn)(CivmlModule* self, void* address, const void* expected, const void* value,
                                                    uint32_t length);

typedef struct CivmlHostApi {
    uint32_t              struct_size;     /*  0: the loader's sizeof */
    uint32_t              abi_version;     /*  4: the loader's CIVML_ABI_VERSION */
    CivmlLogFn            log;             /*  8: any thread, any context */
    CivmlOptionGetFn      option_get;      /* 12: contexts B, C */
    CivmlHostInfoFn       host_info;       /* 16: contexts B, C */
    CivmlModDllIdentityFn moddll_identity; /* 20: contexts B, C */
    CivmlExportFindFn     export_find;     /* 24: contexts B, C */
    CivmlSiteVerifyFn     site_verify;     /* 28: contexts B, C; read-only; CIVML_SITE_WINDOW (exe or mod DLL), CIVML_SITE_PDB_SYMBOL (mod DLL, needs pdb-map), CIVML_SITE_SCAN (mod DLL, adapters, context C only) */
    CivmlPatchFn          patch;           /* 32: context C, module_init only */
    CivmlDetourFn         detour;          /* 36: context C, module_init only */
    CivmlInterposeFn      interpose;       /* 40: context C, module_init only */
    CivmlRequestDisableFn request_disable; /* 44: any thread, contexts B and C; settled at the next safe point */
    CivmlCapabilitySetFn      capability_set;      /* 48: contexts B and C */
    CivmlCapabilityWithdrawFn capability_withdraw; /* 52: contexts B and C */
    CivmlMapscriptCallFn      mapscript_call;      /* 56: the Python thread only */
    CivmlMapInfoFn            map_info;            /* 60: the Python thread only */
    CivmlSessionGateFn        session_gate;        /* 64: the Python thread only */
    CivmlTickRegisterFn       tick_register;       /* 68: context C, module_init only */
    CivmlPythonCallFn         python_call;         /* 72: the Python thread only */
    CivmlModFolderFn          mod_folder;          /* 76: contexts B and C (ABI 1.1) */
    CivmlMapWatchFn           map_watch;           /* 80: context C, module_init only (ABI 1.3) */
    CivmlMapStateFn           map_state;           /* 84: any thread (ABI 1.3) */
    CivmlServiceRegisterFn    py_service_register; /* 88: context C, module_init only (ABI 1.4) */
    CivmlFieldOffsetFn        field_offset;        /* 92: contexts B and C (ABI 1.5) */
    CivmlFieldInfoFn          field_info;          /* 96: contexts B and C (ABI 1.6) */
    CivmlDataSymbolFn         data_symbol;         /* 100: contexts B and C (ABI 1.6) */
    CivmlDataClaimFn          data_claim;          /* 104: context C, in a loader callback (ABI 1.7) */
    CivmlDataWriteFn          data_write;          /* 108: any thread, contexts B and C (ABI 1.7) */
} CivmlHostApi;

/* 1 when `field` of the struct *ptr lies inside its struct_size. */
#define CIVML_HAS_FIELD(type, ptr, field) \
    (offsetof(type, field) + sizeof(((const type*)0)->field) <= (size_t)(ptr)->struct_size)

/* ---- The four module exports (item 1, 11.3), exported under exactly these undecorated names;
 * all four are required. The typedefs let a loader and a module check their signatures against
 * one definition. */
typedef const CivmlModuleDescriptor* (CIVML_CDECL *CivmlModuleDescribeFn)(void);
typedef CivmlStatus (CIVML_CDECL *CivmlModuleInitFn)(CivmlModule* self, const CivmlHostApi* api);
typedef CivmlStatus (CIVML_CDECL *CivmlModuleOnPhaseFn)(CivmlModule* self, const CivmlPhaseInfo* info);
typedef void (CIVML_CDECL *CivmlModuleShutdownFn)(CivmlModule* self);

/* Declares or defines one of the four exports with the right linkage: extern "C" under C++ (no
 * name mangling), dllexport, and CIVML_CDECL (an i686 stdcall export would be decorated
 * `_name@N`, and the loader looks the undecorated name up). Use:
 *     CIVML_MODULE_EXPORT const CivmlModuleDescriptor* module_describe(void) { ... }
 * Packaging only (SDK-001 11.3); it changes no layout. Outside Windows (host builds of the
 * tests) it makes the symbol default-visibility instead of dllexport. */
#if defined(_WIN32) || defined(__CYGWIN__)
#define CIVML_DLLEXPORT __declspec(dllexport)
#elif defined(__GNUC__) || defined(__clang__)
#define CIVML_DLLEXPORT __attribute__((visibility("default")))
#else
#define CIVML_DLLEXPORT
#endif
#ifdef __cplusplus
#define CIVML_MODULE_EXPORT extern "C" CIVML_DLLEXPORT CIVML_CDECL
#else
#define CIVML_MODULE_EXPORT CIVML_DLLEXPORT CIVML_CDECL
#endif

#define CIVML_EXPORT_DESCRIBE "module_describe"
#define CIVML_EXPORT_INIT     "module_init"
#define CIVML_EXPORT_ON_PHASE "module_on_phase"
#define CIVML_EXPORT_SHUTDOWN "module_shutdown"

/* ---- Layout assertions (i686 only): a drift in a size or an offset fails the build. */
#ifdef __cplusplus
#define CIVML_SDK_ASSERT(cond, msg) static_assert(cond, msg)
#else
#define CIVML_SDK_ASSERT(cond, msg) _Static_assert(cond, msg)
#endif

CIVML_SDK_ASSERT(CIVML_ABI_VERSION == 0x00010007u, "ABI version v1.7");

/* No pointer in these two: the same layout on every host. */
CIVML_SDK_ASSERT(sizeof(CivmlMapEvent) == 36, "map event size");
CIVML_SDK_ASSERT(offsetof(CivmlMapEvent, event) == 4, "map_event.event");
CIVML_SDK_ASSERT(offsetof(CivmlMapEvent, origin) == 8, "map_event.origin");
CIVML_SDK_ASSERT(offsetof(CivmlMapEvent, flags) == 12, "map_event.flags");
CIVML_SDK_ASSERT(offsetof(CivmlMapEvent, game) == 16, "map_event.game");
CIVML_SDK_ASSERT(offsetof(CivmlMapEvent, new_maps) == 20, "map_event.new_maps");
CIVML_SDK_ASSERT(offsetof(CivmlMapEvent, loads) == 24, "map_event.loads");
CIVML_SDK_ASSERT(offsetof(CivmlMapEvent, resets) == 28, "map_event.resets");
CIVML_SDK_ASSERT(offsetof(CivmlMapEvent, missed) == 32, "map_event.missed");
CIVML_SDK_ASSERT(sizeof(CivmlTypeSummary) == 20, "type summary size");
CIVML_SDK_ASSERT(offsetof(CivmlTypeSummary, kind) == 4, "type_summary.kind");
CIVML_SDK_ASSERT(offsetof(CivmlTypeSummary, flags) == 8, "type_summary.flags");
CIVML_SDK_ASSERT(offsetof(CivmlTypeSummary, elem_size) == 12, "type_summary.elem_size");
CIVML_SDK_ASSERT(offsetof(CivmlTypeSummary, elem_kind) == 16, "type_summary.elem_kind");
CIVML_SDK_ASSERT(sizeof(CivmlFieldInfo) == 28, "field info size");
CIVML_SDK_ASSERT(offsetof(CivmlFieldInfo, offset) == 4, "field_info.offset");
CIVML_SDK_ASSERT(offsetof(CivmlFieldInfo, type) == 8, "field_info.type");
CIVML_SDK_ASSERT(sizeof(CivmlMapState) == 32, "map state size");
CIVML_SDK_ASSERT(offsetof(CivmlMapState, watch) == 4, "map_state.watch");
CIVML_SDK_ASSERT(offsetof(CivmlMapState, origin) == 8, "map_state.origin");
CIVML_SDK_ASSERT(offsetof(CivmlMapState, game) == 12, "map_state.game");
CIVML_SDK_ASSERT(offsetof(CivmlMapState, new_maps) == 16, "map_state.new_maps");
CIVML_SDK_ASSERT(offsetof(CivmlMapState, loads) == 20, "map_state.loads");
CIVML_SDK_ASSERT(offsetof(CivmlMapState, resets) == 24, "map_state.resets");
CIVML_SDK_ASSERT(offsetof(CivmlMapState, missed) == 28, "map_state.missed");

#if defined(__i386__) || defined(_M_IX86)
CIVML_SDK_ASSERT(sizeof(CivmlModuleDescriptor) == 36, "descriptor size");
CIVML_SDK_ASSERT(offsetof(CivmlModuleDescriptor, abi_required) == 4, "descriptor.abi_required");
CIVML_SDK_ASSERT(offsetof(CivmlModuleDescriptor, name) == 8, "descriptor.name");
CIVML_SDK_ASSERT(offsetof(CivmlModuleDescriptor, version) == 12, "descriptor.version");
CIVML_SDK_ASSERT(offsetof(CivmlModuleDescriptor, target_kind) == 16, "descriptor.target_kind");
CIVML_SDK_ASSERT(offsetof(CivmlModuleDescriptor, effect) == 20, "descriptor.effect");
CIVML_SDK_ASSERT(offsetof(CivmlModuleDescriptor, state) == 24, "descriptor.state");
CIVML_SDK_ASSERT(offsetof(CivmlModuleDescriptor, needs) == 28, "descriptor.needs");
CIVML_SDK_ASSERT(offsetof(CivmlModuleDescriptor, mod_scope) == 32, "descriptor.mod_scope");

CIVML_SDK_ASSERT(sizeof(CivmlScopeIdentity) == 20, "scope identity size");
CIVML_SDK_ASSERT(sizeof(CivmlModScope) == 12, "mod scope size");
CIVML_SDK_ASSERT(offsetof(CivmlModScope, count) == 4, "mod_scope.count");
CIVML_SDK_ASSERT(offsetof(CivmlModScope, identities) == 8, "mod_scope.identities");

CIVML_SDK_ASSERT(sizeof(CivmlPhaseInfo) == 16, "phase info size");
CIVML_SDK_ASSERT(offsetof(CivmlPhaseInfo, phase) == 4, "phase_info.phase");
CIVML_SDK_ASSERT(offsetof(CivmlPhaseInfo, context) == 8, "phase_info.context");
CIVML_SDK_ASSERT(offsetof(CivmlPhaseInfo, flags) == 12, "phase_info.flags");

CIVML_SDK_ASSERT(sizeof(CivmlWindow) == 44, "window size");
CIVML_SDK_ASSERT(offsetof(CivmlWindow, length) == 4, "window.length");
CIVML_SDK_ASSERT(offsetof(CivmlWindow, rva) == 8, "window.rva");
CIVML_SDK_ASSERT(offsetof(CivmlWindow, sha256) == 12, "window.sha256");

CIVML_SDK_ASSERT(sizeof(CivmlSite) == 28, "site size");
CIVML_SDK_ASSERT(offsetof(CivmlSite, image) == 4, "site.image");
CIVML_SDK_ASSERT(offsetof(CivmlSite, kind) == 8, "site.kind");
CIVML_SDK_ASSERT(offsetof(CivmlSite, offset) == 12, "site.offset");
CIVML_SDK_ASSERT(offsetof(CivmlSite, window) == 16, "site.window");
CIVML_SDK_ASSERT(offsetof(CivmlSite, export_name) == 20, "site.export_name");
CIVML_SDK_ASSERT(offsetof(CivmlSite, symbol) == 24, "site.symbol");

CIVML_SDK_ASSERT(sizeof(CivmlHostInfo) == 32, "host info size");
CIVML_SDK_ASSERT(offsetof(CivmlHostInfo, abi_version) == 4, "host_info.abi_version");
CIVML_SDK_ASSERT(offsetof(CivmlHostInfo, shim) == 8, "host_info.shim");
CIVML_SDK_ASSERT(offsetof(CivmlHostInfo, session_mode) == 12, "host_info.session_mode");
CIVML_SDK_ASSERT(offsetof(CivmlHostInfo, exe_base) == 16, "host_info.exe_base");
CIVML_SDK_ASSERT(offsetof(CivmlHostInfo, exe_image_size) == 20, "host_info.exe_image_size");
CIVML_SDK_ASSERT(offsetof(CivmlHostInfo, exe_build_label) == 24, "host_info.exe_build_label");
CIVML_SDK_ASSERT(offsetof(CivmlHostInfo, loader_version) == 28, "host_info.loader_version");

CIVML_SDK_ASSERT(sizeof(CivmlModDllIdentity) == 52, "mod-DLL identity size");
CIVML_SDK_ASSERT(offsetof(CivmlModDllIdentity, identified) == 4, "identity.identified");
CIVML_SDK_ASSERT(offsetof(CivmlModDllIdentity, base) == 8, "identity.base");
CIVML_SDK_ASSERT(offsetof(CivmlModDllIdentity, image_size) == 12, "identity.image_size");
CIVML_SDK_ASSERT(offsetof(CivmlModDllIdentity, file_size) == 16, "identity.file_size");
CIVML_SDK_ASSERT(offsetof(CivmlModDllIdentity, pe_timestamp) == 20, "identity.pe_timestamp");
CIVML_SDK_ASSERT(offsetof(CivmlModDllIdentity, guid) == 24, "identity.guid");
CIVML_SDK_ASSERT(offsetof(CivmlModDllIdentity, age) == 40, "identity.age");
CIVML_SDK_ASSERT(offsetof(CivmlModDllIdentity, pdb_name) == 44, "identity.pdb_name");
CIVML_SDK_ASSERT(offsetof(CivmlModDllIdentity, path) == 48, "identity.path");

CIVML_SDK_ASSERT(sizeof(CivmlMapInfo) == 28, "map info size");
CIVML_SDK_ASSERT(offsetof(CivmlMapInfo, grid_width) == 4, "map_info.grid_width");
CIVML_SDK_ASSERT(offsetof(CivmlMapInfo, grid_height) == 8, "map_info.grid_height");
CIVML_SDK_ASSERT(offsetof(CivmlMapInfo, wrap_x) == 12, "map_info.wrap_x");
CIVML_SDK_ASSERT(offsetof(CivmlMapInfo, wrap_y) == 16, "map_info.wrap_y");
CIVML_SDK_ASSERT(offsetof(CivmlMapInfo, top_latitude) == 20, "map_info.top_latitude");
CIVML_SDK_ASSERT(offsetof(CivmlMapInfo, bottom_latitude) == 24, "map_info.bottom_latitude");

CIVML_SDK_ASSERT(sizeof(CivmlDataInfo) == 28, "data info size");
CIVML_SDK_ASSERT(offsetof(CivmlDataInfo, address) == 4, "data_info.address");
CIVML_SDK_ASSERT(offsetof(CivmlDataInfo, type) == 8, "data_info.type");

CIVML_SDK_ASSERT(sizeof(CivmlHostApi) == 112, "HostApi size");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, abi_version) == 4, "api.abi_version");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, log) == 8, "api.log");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, option_get) == 12, "api.option_get");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, host_info) == 16, "api.host_info");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, moddll_identity) == 20, "api.moddll_identity");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, export_find) == 24, "api.export_find");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, site_verify) == 28, "api.site_verify");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, patch) == 32, "api.patch");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, detour) == 36, "api.detour");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, interpose) == 40, "api.interpose");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, request_disable) == 44, "api.request_disable");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, capability_set) == 48, "api.capability_set");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, capability_withdraw) == 52, "api.capability_withdraw");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, mapscript_call) == 56, "api.mapscript_call");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, map_info) == 60, "api.map_info");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, session_gate) == 64, "api.session_gate");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, tick_register) == 68, "api.tick_register");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, python_call) == 72, "api.python_call");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, mod_folder) == 76, "api.mod_folder");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, map_watch) == 80, "api.map_watch");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, map_state) == 84, "api.map_state");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, py_service_register) == 88, "api.py_service_register");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, field_offset) == 92, "api.field_offset");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, field_info) == 96, "api.field_info");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, data_symbol) == 100, "api.data_symbol");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, data_claim) == 104, "api.data_claim");
CIVML_SDK_ASSERT(offsetof(CivmlHostApi, data_write) == 108, "api.data_write");

CIVML_SDK_ASSERT(sizeof(CivmlServiceRequest) == 32, "service request size");
CIVML_SDK_ASSERT(offsetof(CivmlServiceRequest, kind) == 4, "service_request.kind");
CIVML_SDK_ASSERT(offsetof(CivmlServiceRequest, op) == 8, "service_request.op");
CIVML_SDK_ASSERT(offsetof(CivmlServiceRequest, i1) == 12, "service_request.i1");
CIVML_SDK_ASSERT(offsetof(CivmlServiceRequest, i2) == 16, "service_request.i2");
CIVML_SDK_ASSERT(offsetof(CivmlServiceRequest, i3) == 20, "service_request.i3");
CIVML_SDK_ASSERT(offsetof(CivmlServiceRequest, data) == 24, "service_request.data");
CIVML_SDK_ASSERT(offsetof(CivmlServiceRequest, length) == 28, "service_request.length");
#endif /* i686 */

#ifdef __cplusplus
}  /* extern "C" */
#endif

#endif /* CIVML_SDK_SDK_H */

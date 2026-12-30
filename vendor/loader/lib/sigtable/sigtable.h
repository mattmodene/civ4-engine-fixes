/* lib/sigtable/sigtable.h
 *
 * Purpose: the compiled-in table of hashed signature windows (the committed `.sighash`
 *          files, turned into const data at build time by tools/gen-sigtable.py). A module looks its
 *          window up here by the build label the loader reports (CivmlHostInfo.exe_build_label) and a
 *          window name, and hands the CivmlWindow to the loader's matcher through the HostApi. The
 *          module reads no file and no directory for it at run time.
 * Authors: Matt Modene (@mattmodene)
 *
 * Plain C, so the header compiles as C and as C++. The table definition is generated
 * (one per image set: build/gen/sigtable_<set>.cpp, never committed; a module links the one of its own images); the lookup is lib/sigtable/sigtable.cpp.
 */

#ifndef CIVML_SIGTABLE_H
#define CIVML_SIGTABLE_H

#include <stdint.h>

#include "sdk/civml_sdk.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct CivmlSigEntry {
    const char*  build_label; /* the loader's exe_build_label, e.g. gog-4a0c27e6; null ends the table */
    const char*  name;        /* the .sighash file stem, or `stem#N` (N from 1) when the file holds several windows */
    uint32_t     image;       /* CIVML_IMAGE_EXE (an `exe-<label>` directory) or CIVML_IMAGE_MOD_DLL (a `dll-<label>` one) */
    CivmlWindow  window;      /* mask, length, RVA and SHA-256, as the matcher takes them */
} CivmlSigEntry;

/* Ordered by image directory, file name and window order; the last entry has a null build_label. */
extern const CivmlSigEntry civml_sig_table[];
/* The number of entries before the terminator. */
extern const uint32_t civml_sig_table_count;

/* The window named `name` for the build `build_label`, or null when this build or name has none (an
 * unrecognised build has an empty label, which matches nothing). Both strings are compared whole. */
const CivmlWindow* civml_sig_find(const char* build_label, const char* name);

#ifdef __cplusplus
}
#endif

#endif /* CIVML_SIGTABLE_H */

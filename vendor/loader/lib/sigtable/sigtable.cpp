// lib/sigtable/sigtable.cpp
//
// Purpose: the lookup over the compiled-in signature table (lib/sigtable/sigtable.h). Restricted
//          subset (the loader's coding standard): no library, no allocation, no global constructor.
// Authors: Matt Modene (@mattmodene)

#include "lib/sigtable/sigtable.h"

namespace {

// Whole-string equality; a null on either side matches nothing (no strcmp: there is no C runtime).
bool same(const char* a, const char* b) {
    if (a == nullptr || b == nullptr) {
        return false;
    }
    while (*a != '\0' && *a == *b) {
        ++a;
        ++b;
    }
    return *a == *b;
}

}  // namespace

extern "C" const CivmlWindow* civml_sig_find(const char* build_label, const char* name) {
    for (const CivmlSigEntry* e = civml_sig_table; e->build_label != nullptr; ++e) {
        if (same(e->build_label, build_label) && same(e->name, name)) {
            return &e->window;
        }
    }
    return nullptr;
}

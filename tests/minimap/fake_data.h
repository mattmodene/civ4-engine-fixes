// tests/minimap/fake_data.h
//
// Purpose: the loader's `data_write` (ABI 1.7) over the fake engine memory of fake_engine.h, for the tests of the
//          takeover. The fake loader's own data_write (vendor/loader/tests/fixkit/fakehost.h) writes real memory; the
//          engine's addresses here are those of the fake image, so this one writes the FakeEngine instead. It keeps the
//          loader's rule that a word of the image is written only inside the module's own claim (the claims the fake
//          loader granted), and FakeEngine::loader_only makes the module's direct writer refuse that word: the only way
//          the word changes is this function. Hosted test code, not part of any DLL.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_TESTS_MINIMAP_FAKE_DATA_H
#define CIV4CEF_TESTS_MINIMAP_FAKE_DATA_H

#include <stdint.h>
#include <string.h>

#include "tests/fixkit/fakehost.h"
#include "tests/minimap/fake_engine.h"

namespace fakeeng {

inline FakeEngine* g_data_engine = nullptr;  // the engine memory the writes go to

// The statuses the test sets on the FakeHost apply first (data_write_status, data_write_fail_call); then the claim,
// the page (FakeEngine's deny range answers as the loader's page check does) and the compare.
inline CivmlStatus CIVML_CDECL fake_data_write(CivmlModule* self, void* address, const void* expected, const void* value,
                                               uint32_t length) {
    FakeHost* h = reinterpret_cast<FakeHost*>(self);
    ++h->data_write_calls;
    const CivmlStatus say =
        h->data_write_calls == h->data_write_fail_call ? h->data_write_fail_status : h->data_write_status;
    if (say != CIVML_OK) {
        return say;
    }
    const uintptr_t at = reinterpret_cast<uintptr_t>(address);
    bool            claimed = false;
    for (uint32_t i = 0; i < h->data_claim_count && !claimed; ++i) {
        claimed = at >= h->data_claims[i].begin && at + length <= h->data_claims[i].begin + h->data_claims[i].length;
    }
    FakeEngine* fe = g_data_engine;
    if (!claimed || fe == nullptr) {
        return CIVML_ERR_NOT_PERMITTED;
    }
    const uint32_t word = static_cast<uint32_t>(at);
    if (fe->write_hook != nullptr) {
        fe->write_hook(fe, word, length);
    }
    if (fe->deny_len != 0 && word < fe->deny_base + fe->deny_len && static_cast<uint64_t>(word) + length > fe->deny_base) {
        return CIVML_ERR_NOT_PERMITTED;
    }
    uint8_t* p = fe->at(word, length);
    if (p == nullptr) {
        return CIVML_ERR_NOT_PERMITTED;
    }
    if (memcmp(p, expected, length) != 0) {
        return CIVML_ERR_MISMATCH;
    }
    memcpy(p, value, length);
    return CIVML_OK;
}

}  // namespace fakeeng

#endif  // CIV4CEF_TESTS_MINIMAP_FAKE_DATA_H

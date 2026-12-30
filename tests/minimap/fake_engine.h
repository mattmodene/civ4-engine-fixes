// tests/minimap/fake_engine.h
//
// Purpose: a fake engine memory image for the tests of the minimap module's input reading
//          (modules/minimap/core/engine_inputs.h): a handful of mapped regions at chosen 32-bit addresses, each a
//          vector of bytes, behind the EngineMemory view the unit reads through. A range that is not wholly
//          inside one region is unreadable (the view returns null), as an unmapped engine address would be. It
//          keeps a hash of everything it holds, so a test can prove a read changed nothing. Every byte is
//          synthetic: no engine code or data appears anywhere in it. Hosted test code (standard library
//          allowed), not part of any DLL.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_TESTS_MINIMAP_FAKE_ENGINE_H
#define CIV4CEF_TESTS_MINIMAP_FAKE_ENGINE_H

#include <stdint.h>
#include <string.h>

#include <vector>

#include "modules/minimap/core/engine_inputs.h"
#include "modules/minimap/core/pixel_buffer.h"

namespace fakeeng {

class FakeEngine {
public:
    // Maps `size` zero bytes at `base`.
    // A region already mapped at `base` is replaced (a new object of the engine at the same place).
    void map(uint32_t base, uint32_t size) {
        Region* old = find_base(base);
        if (old != nullptr) {
            old->bytes.assign(size, 0);
            return;
        }
        Region r;
        r.base = base;
        r.bytes.assign(size, 0);
        regions_.push_back(r);
    }
    // Makes the region at `base` `size` bytes long (shorter: its tail becomes unmapped).
    void resize(uint32_t base, uint32_t size) {
        Region* r = find_base(base);
        if (r != nullptr) {
            r->bytes.resize(size, 0);
        }
    }
    bool put32(uint32_t address, uint32_t value) {
        uint8_t* p = writable(address, 4);
        if (p == nullptr) {
            return false;
        }
        for (unsigned k = 0; k < 4; ++k) {
            p[k] = static_cast<uint8_t>(value >> (8 * k));
        }
        return true;
    }
    bool putf(uint32_t address, float value) {
        return put32(address, civml::float_to_bits(value));
    }
    bool put_bytes(uint32_t address, const uint8_t* data, uint32_t n) {
        uint8_t* p = writable(address, n);
        if (p == nullptr) {
            return false;
        }
        memcpy(p, data, n);
        return true;
    }
    // A pointer to the bytes at `address` for the test's own use (null when unmapped).
    uint8_t* at(uint32_t address, uint32_t n) { return writable(address, n); }

    uint64_t fingerprint() const {
        uint64_t h = 0xcbf29ce484222325ull;
        for (const Region& r : regions_) {
            h = (h ^ r.base) * 0x100000001b3ull;
            for (uint8_t b : r.bytes) {
                h = (h ^ b) * 0x100000001b3ull;
            }
        }
        return h;
    }

    // The 32 bits at `address` (0 when unmapped), for a test that reads back what the module wrote.
    uint32_t get32(uint32_t address) {
        const uint8_t* p = writable(address, 4);
        if (p == nullptr) {
            return 0;
        }
        return static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) | (static_cast<uint32_t>(p[2]) << 16) |
               (static_cast<uint32_t>(p[3]) << 24);
    }

    uint32_t views = 0;    // how many times the unit asked to see memory
    uint32_t writes = 0;   // how many times the unit asked for a writable range
    // An address range the writer refuses (a read-only page): [deny_base, deny_base + deny_len); empty by default.
    uint32_t deny_base = 0;
    uint32_t deny_len = 0;
    // The one word the module may change only through the loader (the scale global; 0: none): the direct writer
    // refuses it, so a direct store to it cannot pass a test (tests/minimap/fake_data.h).
    uint32_t loader_only = 0;
    // Called at the start of every writable request, before it is answered (a test that changes the engine under
    // the module's feet: a compare-and-swap that loses).
    void (*write_hook)(FakeEngine* self, uint32_t address, uint32_t length) = nullptr;
    uint32_t protection_value = 8;   // what the fake reports as a page's protection (8: copy-on-write, in the system's numbers)
    uint32_t protection_asked = 0;   // how many times the unit asked

    civ4cef::minimap::EngineMemory memory() { return civ4cef::minimap::EngineMemory{&FakeEngine::view_fn, this}; }
    civ4cef::minimap::EngineWrite  writer() { return civ4cef::minimap::EngineWrite{&FakeEngine::write_fn, this, &FakeEngine::protection_fn}; }

private:
    struct Region {
        uint32_t             base;
        std::vector<uint8_t> bytes;
    };
    std::vector<Region> regions_;

    Region* find_base(uint32_t base) {
        for (Region& r : regions_) {
            if (r.base == base) {
                return &r;
            }
        }
        return nullptr;
    }
    uint8_t* writable(uint32_t address, uint32_t n) {
        for (Region& r : regions_) {
            if (address >= r.base && static_cast<uint64_t>(address) - r.base + n <= r.bytes.size()) {
                return r.bytes.data() + (address - r.base);
            }
        }
        return nullptr;
    }
    static void* write_fn(void* context, uint32_t address, uint32_t length) {
        FakeEngine* self = static_cast<FakeEngine*>(context);
        ++self->writes;
        if (self->write_hook != nullptr) {
            self->write_hook(self, address, length);
        }
        if (self->deny_len != 0 && address < self->deny_base + self->deny_len &&
            static_cast<uint64_t>(address) + length > self->deny_base) {
            return nullptr;
        }
        if (self->loader_only != 0 && address < self->loader_only + 4u &&
            static_cast<uint64_t>(address) + length > self->loader_only) {
            return nullptr;
        }
        return self->writable(address, length);
    }
    static uint32_t protection_fn(void* context, uint32_t) {
        FakeEngine* self = static_cast<FakeEngine*>(context);
        ++self->protection_asked;
        return self->protection_value;
    }
    static const void* view_fn(void* context, uint32_t address, uint32_t length) {
        FakeEngine* self = static_cast<FakeEngine*>(context);
        ++self->views;
        return self->writable(address, length);
    }
};

}  // namespace fakeeng

#endif  // CIV4CEF_TESTS_MINIMAP_FAKE_ENGINE_H

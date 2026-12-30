// tests/minimap/fake_direct.h
//
// Purpose: a fake of the engine routines the direct create calls (modules/minimap/core/direct_create.h), over a fake engine
//          image (fake_engine.h): an allocation that maps objects, a constructor that writes the pixel-buffer object's
//          fields of the engine's layout (docs/minimap-engine-findings.md, "Surface") with the pixel data and the three
//          tables in one block, a texture factory that makes a texture object holding a reference on the buffer, a kind-of
//          test, and a destroy that releases a texture's buffer. Each routine records its call; every object made is
//          tracked, so a test can prove nothing leaked and nothing was destroyed twice. A knob breaks each routine. Every
//          byte is synthetic. Hosted test code, not part of any DLL.
// Authors: Matt Modene (@mattmodene)

#ifndef CIV4CEF_TESTS_MINIMAP_FAKE_DIRECT_H
#define CIV4CEF_TESTS_MINIMAP_FAKE_DIRECT_H

#include <stdint.h>

#include <string>
#include <vector>

#include "modules/minimap/core/direct_create.h"
#include "tests/minimap/fake_buffer.h"
#include "tests/minimap/fake_engine.h"

namespace fakeeng {

struct FakeDirect {
    FakeEngine* fe = nullptr;
    uint32_t    next = 0x04000000u;   // the engine heap: a bump allocator

    // The knobs.
    bool     reserve_ok = true;
    bool     alloc_fails = false;
    bool     wrong_ctor_return = false;
    uint32_t levels = 1, layers = 1, bpp = 4;
    int32_t  w_delta = 0, h_delta = 0;
    bool     no_storage = false;
    uint32_t otab_first = 0;        // the offset table's first entry (the engine's is 0)
    int32_t  otab_last_delta = 0;   // the offset table's last entry is w * h * bpp + this
    bool     wtab_null = false;     // the buffer's width-table pointer (+0x54) is 0
    bool     otab_null = false;     // the buffer's offset-table pointer is 0
    bool     manager_null = false, factory_null = false, kind_null = false;

    // The record.
    std::vector<std::string> log;
    std::vector<uint32_t>    created, destroyed;
    uint32_t                 last_buffer = 0, last_texture = 0, last_w = 0, last_h = 0;
    uint32_t                 manager_addr = 0x05000000u;
    uint32_t                 factory_pixels = 0, factory_manager = 0;

    civ4cef::minimap::DirectCalls calls() {
        return {this, &alloc_fn, &construct_fn, &manager_fn, &factory_fn, &kind_fn, &destroy_fn, &reserve_fn};
    }
    // The buffer last made, as the fill reads it.
    BufferAt at() const {
        BufferAt a;
        a.buffer = last_buffer;
        const uint32_t px = last_w * last_h * bpp;
        a.pixel_bytes = px;
        a.data = data_;
        a.wtab = data_ + round4(px);
        a.htab = a.wtab + 4 * levels;
        a.otab = a.htab + 4 * levels;
        return a;
    }
    uint32_t refcount(uint32_t object) { return fe->get32(object + 4); }
    int times_destroyed(uint32_t object) const {
        int n = 0;
        for (uint32_t d : destroyed) {
            n += d == object ? 1 : 0;
        }
        return n;
    }
    bool nothing_leaked() const {
        for (uint32_t c : created) {
            if (times_destroyed(c) != 1) {
                return false;
            }
        }
        return true;
    }

private:
    uint32_t data_ = 0;
    std::vector<uint32_t> textures_;

    uint32_t make_object(uint32_t bytes) {
        const uint32_t a = next;
        next += (bytes + 0xFFFu) & ~0xFFFu;
        fe->map(a, bytes);
        created.push_back(a);
        return a;
    }
    static FakeDirect* me(void* c) { return static_cast<FakeDirect*>(c); }

    static bool reserve_fn(void* c, uint32_t) {
        me(c)->log.push_back("reserve");
        return me(c)->reserve_ok;
    }
    static uint32_t alloc_fn(void* c, uint32_t bytes) {
        FakeDirect* s = me(c);
        s->log.push_back("alloc " + std::to_string(bytes));
        return s->alloc_fails ? 0u : s->make_object(bytes);
    }
    static uint32_t construct_fn(void* c, uint32_t self, uint32_t w, uint32_t h) {
        FakeDirect* s = me(c);
        s->log.push_back("construct " + std::to_string(w) + "x" + std::to_string(h));
        w = static_cast<uint32_t>(static_cast<int32_t>(w) + s->w_delta);
        h = static_cast<uint32_t>(static_cast<int32_t>(h) + s->h_delta);
        s->last_buffer = self;
        s->last_w = w;
        s->last_h = h;
        const uint32_t px = w * h * s->bpp;
        const uint32_t block = round4(px) + 12 * s->levels + 4 + 32;
        s->data_ = s->next;
        s->next += (block + 0xFFFu) & ~0xFFFu;
        s->fe->map(s->data_, block);  // 0 bytes: the engine's create fills with ones after the constructor
        const uint32_t wtab = s->data_ + round4(px), htab = wtab + 4 * s->levels, otab = htab + 4 * s->levels;
        s->fe->put32(self + 4, 0);  // the constructor leaves the count 0
        s->fe->put32(self + 0x50, s->no_storage ? 0u : s->data_);
        s->fe->put32(self + 0x54, s->wtab_null ? 0u : wtab);
        s->fe->put32(self + 0x58, htab);
        s->fe->put32(self + 0x5c, s->otab_null ? 0u : otab);
        s->fe->put32(self + 0x60, s->levels);
        s->fe->put32(self + 0x64, s->bpp);
        s->fe->put32(self + 0x68, 1);
        s->fe->put32(self + 0x6c, s->layers);
        s->fe->put32(wtab, w);
        s->fe->put32(htab, h);
        s->fe->put32(otab, s->otab_first);
        s->fe->put32(otab + 4, static_cast<uint32_t>(static_cast<int32_t>(px) + s->otab_last_delta));
        return s->wrong_ctor_return ? self + 4 : self;
    }
    static uint32_t manager_fn(void* c) {
        FakeDirect* s = me(c);
        s->log.push_back("manager");
        if (s->manager_null) {
            return 0;
        }
        s->fe->map(s->manager_addr, 0x20);
        return s->manager_addr;
    }
    static uint32_t factory_fn(void* c, uint32_t manager, uint32_t pixels) {
        FakeDirect* s = me(c);
        s->log.push_back("factory");
        s->factory_manager = manager;
        s->factory_pixels = pixels;
        if (s->factory_null) {
            return 0;
        }
        const uint32_t t = s->make_object(0x60);
        s->textures_.push_back(t);
        s->last_texture = t;
        s->fe->put32(t + 0x38, pixels);
        s->fe->put32(pixels + 4, s->fe->get32(pixels + 4) + 1);  // the texture holds a reference on its pixels
        s->fe->at(t + 0x3c, 1)[0] = 1;
        return t;
    }
    static uint32_t kind_fn(void* c, uint32_t object) {
        FakeDirect* s = me(c);
        s->log.push_back("kind");
        return s->kind_null ? 0u : object;
    }
    static void destroy_fn(void* c, uint32_t object) {
        FakeDirect* s = me(c);
        s->log.push_back("destroy");
        s->destroyed.push_back(object);
        for (uint32_t t : s->textures_) {
            if (t == object) {  // a texture lets go of its pixels
                const uint32_t px = s->fe->get32(t + 0x38);
                const uint32_t left = s->fe->get32(px + 4) - 1;
                s->fe->put32(px + 4, left);
                if (left == 0) {
                    s->destroyed.push_back(px);
                }
            }
        }
    }
};

}  // namespace fakeeng

#endif  // CIV4CEF_TESTS_MINIMAP_FAKE_DIRECT_H

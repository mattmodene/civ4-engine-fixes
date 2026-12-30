/* sdk/civml_field.h
 *
 * Purpose: the typed, checked use of `field_info` and `data_symbol` (ABI 1.6; SDK-001 item 11.8, HOOK-004 C5): a shared judge of a
 *          type summary against the kinds, widths and signedness a module accepts, a bind helper for integer-or-enum fields, one
 *          for data symbols, and an unaligned integer load. Header only, plain C, no HostApi entry and no ABI cost (civml_sdk.h
 *          carries the structs and the status). Nothing here allocates, locks or does I/O; the one thing it does is the single
 *          `log` call of a mismatch, made at bind time.
 *
 * USE. A module binds once, in `module_init` or a phase, and reads with a typed load; the hot path makes no host call (HOOK-005
 *      item 4):
 *
 *          static CivmlFieldInfo g_x;
 *          // contexts B and C; needs the `pdb-map` needs bit
 *          if (civml_field_bind_int(api, self, "CvPlot::m_iX", CIVML_SIZE_2 | CIVML_SIZE_4, CIVML_SIGN_ANY, &g_x) != CIVML_OK)
 *              ...stand down (request_disable)...
 *          // on the hot path:
 *          int64_t x = civml_load_int((const uint8_t*)plot + g_x.offset, g_x.type.size, g_x.type.flags & CIVML_TYPE_F_SIGNED);
 *
 * STATUSES. A helper passes the loader's status through unchanged (CIVML_ERR_NOT_FOUND, CIVML_ERR_NO_PDB_MAP, CIVML_ERR_PDB_AGE,
 *      CIVML_ERR_PHASE, ...), and `*out` is written only on CIVML_OK. CIVML_ERR_ARGUMENT is a null `api`, `name` or `out` (the
 *      helper's own check), CIVML_ERR_UNSUPPORTED is a table without the function (a 1.5 loader, `struct_size` too small, or a null
 *      slot), and CIVML_ERR_TYPE_MISMATCH (17) is the helper's own: the entry exists, but its kind, size or signedness is not one
 *      the module accepts. The loader never returns it.
 *
 * WARNING LINE. A mismatch logs exactly one CIVML_LOG_WARN line made of words and type facts only: the name the module asked for,
 *      the kind word, the size in bytes and the signedness word. No offset, address or relative address is ever in it, so a loader
 *      log pasted into an issue publishes no binary-derived number (HOOK-004 C4, CML-002).
 *
 * Authors: Matt Modene (@mattmodene)
 */
#ifndef CIVML_SDK_FIELD_H
#define CIVML_SDK_FIELD_H

#include <stddef.h>
#include <stdint.h>

#include "sdk/civml_sdk.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Every helper is `static inline`; a module that includes the header and uses a subset must not trip -Wunused-function. */
#if defined(__GNUC__) || defined(__clang__)
#  define CIVML_FIELD_FN static inline __attribute__((unused))
#else
#  define CIVML_FIELD_FN static inline
#endif

/* ---- what a module accepts ---- */

/* A mask of accepted kinds: CIVML_KIND_BIT(CIVML_TYPE_INT) | CIVML_KIND_BIT(CIVML_TYPE_ENUM). */
#define CIVML_KIND_BIT(kind) (1u << (kind))

/* A mask of accepted sizes, in bytes. A size outside 1, 2, 4 and 8 is accepted by no mask. */
#define CIVML_SIZE_1 0x1u
#define CIVML_SIZE_2 0x2u
#define CIVML_SIZE_4 0x4u
#define CIVML_SIZE_8 0x8u

/* The signedness rule, judged on the innermost element:
 *   ANY       no rule;
 *   SIGNED    CIVML_TYPE_F_SIGNED is set (a plain char never is);
 *   UNSIGNED  neither CIVML_TYPE_F_SIGNED nor CIVML_TYPE_F_PLAIN_CHAR is set;
 *   PLAIN     CIVML_TYPE_F_PLAIN_CHAR is set: the compiler decides the signedness, so a module that accepts a plain char
 *             says so, and a module that wants a definitely signed or unsigned byte is told this one is neither. */
#define CIVML_SIGN_ANY      0u
#define CIVML_SIGN_SIGNED   1u
#define CIVML_SIGN_UNSIGNED 2u
#define CIVML_SIGN_PLAIN    3u

/* ---- the judge ---- */

/* 1 when the summary is one the module accepts, else 0 (also for a null summary, a kind outside CIVML_TYPE_INT to
 * CIVML_TYPE_OPAQUE, and any argument it cannot read as asked). `kinds` is a mask of CIVML_KIND_BIT, `sizes` a mask of
 * CIVML_SIZE_*, `sign` one of CIVML_SIGN_*.
 *
 * An ARRAY is judged by its innermost element (elem_kind, elem_size and the flags, which are the element's) and is accepted only
 * when `kinds` holds CIVML_KIND_BIT(CIVML_TYPE_ARRAY): the bit says "an array is acceptable", the element's own kind must be in
 * `kinds` as well, and the element's size in `sizes`. Every other kind is judged by its own kind and size. A kind that has no
 * meaningful signedness (bool, float, pointer, record, opaque) is judged by the same rule on its flags, so the rule SIGNED
 * refuses it; a module that accepts such a kind leaves `sign` at CIVML_SIGN_ANY. */
CIVML_FIELD_FN int civml_type_accepts(const CivmlTypeSummary* type, uint32_t kinds, uint32_t sizes, uint32_t sign) {
    uint32_t kind;
    uint32_t size;
    if (type == 0) return 0;
    kind = type->kind;
    size = type->size;
    if (kind < CIVML_TYPE_INT || kind > CIVML_TYPE_OPAQUE) return 0;
    if (kind == CIVML_TYPE_ARRAY) {
        if ((kinds & CIVML_KIND_BIT(CIVML_TYPE_ARRAY)) == 0u) return 0;
        kind = type->elem_kind;
        size = type->elem_size;
        if (kind < CIVML_TYPE_INT || kind > CIVML_TYPE_OPAQUE || kind == CIVML_TYPE_ARRAY) return 0;
    }
    if ((kinds & CIVML_KIND_BIT(kind)) == 0u) return 0;
    if (size != 1u && size != 2u && size != 4u && size != 8u) return 0;
    if ((sizes & size) == 0u) return 0;   /* the mask bits CIVML_SIZE_n are the sizes n themselves */
    switch (sign) {
    case CIVML_SIGN_ANY:      return 1;
    case CIVML_SIGN_SIGNED:   return (type->flags & CIVML_TYPE_F_SIGNED) != 0u;
    case CIVML_SIGN_UNSIGNED: return (type->flags & (CIVML_TYPE_F_SIGNED | CIVML_TYPE_F_PLAIN_CHAR)) == 0u;
    case CIVML_SIGN_PLAIN:    return (type->flags & CIVML_TYPE_F_PLAIN_CHAR) != 0u;
    default:                  return 0;
    }
}

/* ---- the warning line (words and type facts only) ---- */

CIVML_FIELD_FN const char* civml_type_kind_word(uint32_t kind) {
    switch (kind) {
    case CIVML_TYPE_INT:     return "int";
    case CIVML_TYPE_BOOL:    return "bool";
    case CIVML_TYPE_FLOAT:   return "float";
    case CIVML_TYPE_ENUM:    return "enum";
    case CIVML_TYPE_POINTER: return "pointer";
    case CIVML_TYPE_ARRAY:   return "array";
    case CIVML_TYPE_RECORD:  return "record";
    case CIVML_TYPE_OPAQUE:  return "opaque";
    default:                 return "unknown";
    }
}

/* Appends `s` at `*pos` of `buf` (capacity `cap`, one byte kept for the terminator); stops at the capacity. */
CIVML_FIELD_FN void civml_field_put(char* buf, size_t cap, size_t* pos, const char* s) {
    while (*s != '\0' && *pos + 1u < cap) { buf[*pos] = *s; *pos += 1u; ++s; }
    buf[*pos] = '\0';
}

CIVML_FIELD_FN void civml_field_put_uint(char* buf, size_t cap, size_t* pos, uint32_t v) {
    char digits[11];
    unsigned n = 0u;
    char text[12];
    unsigned i;
    do { digits[n++] = (char)('0' + (v % 10u)); v /= 10u; } while (v != 0u && n < sizeof digits);
    for (i = 0u; i < n; ++i) text[i] = digits[n - 1u - i];
    text[n] = '\0';
    civml_field_put(buf, cap, pos, text);
}

/* One WARN line: `field-info type-mismatch name=<name> kind=<word> size=<bytes> signed|unsigned|plain`. The name is the text the
 * module passed (an identifier, never a number from the map); a name over 120 bytes is cut. `what` is "field-info" or "data-symbol". */
CIVML_FIELD_FN void civml_field_warn_mismatch(const CivmlHostApi* api, CivmlModule* self, const char* what, const char* name,
                                              const CivmlTypeSummary* type) {
    char line[256];
    size_t pos = 0u;
    size_t n = 0u;
    char cut[121];
    const char* sign = (type->flags & CIVML_TYPE_F_SIGNED) ? "signed" : ((type->flags & CIVML_TYPE_F_PLAIN_CHAR) ? "plain" : "unsigned");
    if (api == 0 || api->log == 0) return;
    while (name[n] != '\0' && n < sizeof cut - 1u) { cut[n] = name[n]; ++n; }
    cut[n] = '\0';
    line[0] = '\0';
    civml_field_put(line, sizeof line, &pos, what);
    civml_field_put(line, sizeof line, &pos, " type-mismatch name=");
    civml_field_put(line, sizeof line, &pos, cut);
    civml_field_put(line, sizeof line, &pos, " kind=");
    civml_field_put(line, sizeof line, &pos, civml_type_kind_word(type->kind));
    civml_field_put(line, sizeof line, &pos, " size=");
    civml_field_put_uint(line, sizeof line, &pos, type->size);
    civml_field_put(line, sizeof line, &pos, " ");
    civml_field_put(line, sizeof line, &pos, sign);
    api->log(self, CIVML_LOG_WARN, line);
}

/* ---- the binders ---- */

/* Binds an integer or enum field (kinds CIVML_TYPE_INT and CIVML_TYPE_ENUM): calls `field_info`, and on an accepted type copies
 * the answer to `*out` (its `offset` and `type`, `struct_size` set to sizeof) and returns CIVML_OK. `sizes` and `sign` are as for
 * civml_type_accepts, except that CIVML_SIZE_8 is never honoured here: civml_load_int reads 1, 2 and 4 bytes only, so an 8-byte
 * field is refused with CIVML_ERR_TYPE_MISMATCH (and the one WARN line) rather than bound to a field the load would read as 0.
 * Contexts B and C, on the thread of a loader callback; needs the `pdb-map` needs bit. */
CIVML_FIELD_FN CivmlStatus civml_field_bind_int(const CivmlHostApi* api, CivmlModule* self, const char* name, uint32_t sizes,
                                                uint32_t sign, CivmlFieldInfo* out) {
    CivmlFieldInfo info;
    CivmlStatus st;
    if (api == 0 || name == 0 || out == 0) return CIVML_ERR_ARGUMENT;
    if (!CIVML_HAS_FIELD(CivmlHostApi, api, field_info) || api->field_info == 0) return CIVML_ERR_UNSUPPORTED;
    info.struct_size = (uint32_t)sizeof info;
    info.offset = 0u;
    info.type.size = info.type.kind = info.type.flags = info.type.elem_size = info.type.elem_kind = 0u;
    st = api->field_info(self, name, &info);
    if (st != CIVML_OK) return st;
    sizes &= CIVML_SIZE_1 | CIVML_SIZE_2 | CIVML_SIZE_4;   /* the widths civml_load_int reads */
    if (!civml_type_accepts(&info.type, CIVML_KIND_BIT(CIVML_TYPE_INT) | CIVML_KIND_BIT(CIVML_TYPE_ENUM), sizes, sign)) {
        civml_field_warn_mismatch(api, self, "field-info", name, &info.type);
        return CIVML_ERR_TYPE_MISMATCH;
    }
    *out = info;
    out->struct_size = (uint32_t)sizeof info;
    return CIVML_OK;
}

/* Binds a data symbol (an object of the mod DLL, by its undecorated name): calls `data_symbol`, and when the kind is in `kinds`
 * (a mask of CIVML_KIND_BIT) and the size (an array's total) is at least `min_size` bytes, copies the answer to `*out` (the
 * address and the type) and returns CIVML_OK. Otherwise CIVML_ERR_TYPE_MISMATCH and one WARN line. The loader never reads or
 * writes the object: the module does, through `out->address`, and a write is its own engine-data write (SDK-001 11.11). */
CIVML_FIELD_FN CivmlStatus civml_data_bind(const CivmlHostApi* api, CivmlModule* self, const char* name, uint32_t kinds,
                                           uint32_t min_size, CivmlDataInfo* out) {
    CivmlDataInfo info;
    CivmlStatus st;
    uint32_t kind;
    if (api == 0 || name == 0 || out == 0) return CIVML_ERR_ARGUMENT;
    if (!CIVML_HAS_FIELD(CivmlHostApi, api, data_symbol) || api->data_symbol == 0) return CIVML_ERR_UNSUPPORTED;
    info.struct_size = (uint32_t)sizeof info;
    info.address = 0;
    info.type.size = info.type.kind = info.type.flags = info.type.elem_size = info.type.elem_kind = 0u;
    st = api->data_symbol(self, name, &info);
    if (st != CIVML_OK) return st;
    kind = info.type.kind;
    if (kind < CIVML_TYPE_INT || kind > CIVML_TYPE_OPAQUE || (kinds & CIVML_KIND_BIT(kind)) == 0u || info.type.size < min_size) {
        civml_field_warn_mismatch(api, self, "data-symbol", name, &info.type);
        return CIVML_ERR_TYPE_MISMATCH;
    }
    *out = info;
    out->struct_size = (uint32_t)sizeof info;
    return CIVML_OK;
}

/* ---- the load ---- */

/* An unaligned read of a 1-, 2- or 4-byte integer at `p`, little-endian (the target is i686), sign-extended when `is_signed` is
 * non-zero and zero-extended otherwise; 0 for any other `size` (an 8-byte or odd width is not read here). The 64-bit result holds
 * an unsigned 4-byte value exactly. Reads exactly `size` bytes, never more. */
CIVML_FIELD_FN int64_t civml_load_int(const void* p, uint32_t size, uint32_t is_signed) {
    const uint8_t* b = (const uint8_t*)p;
    uint32_t v;
    switch (size) {
    case 1u:
        v = b[0];
        return is_signed ? (int64_t)(int8_t)(uint8_t)v : (int64_t)v;
    case 2u:
        v = (uint32_t)b[0] | ((uint32_t)b[1] << 8);
        return is_signed ? (int64_t)(int16_t)(uint16_t)v : (int64_t)v;
    case 4u:
        v = (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
        return is_signed ? (int64_t)(int32_t)v : (int64_t)v;
    default:
        return 0;
    }
}

#ifdef __cplusplus
} /* extern "C" */
#endif

#endif /* CIVML_SDK_FIELD_H */

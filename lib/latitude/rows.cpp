// lib/latitude/rows.cpp
//
// Purpose: the pure part of the latitude core (lib/latitude/latitude.h): row validation and the band mapping for
//          the two formula kinds. No state, no platform call. Restricted subset.
// Authors: Matt Modene (@mattmodene)

#include "lib/latitude/latitude.h"

namespace civ4cef {
namespace latitude {

Rows evaluate_rows(RowReading bottom, RowReading top, int32_t grid_height) {
    Rows r;
    r.outcome = kWholeNoFunctions;
    r.bottom = -1;
    r.top = -1;

    const bool bottom_ok = bottom.status == CIVML_OK;
    const bool top_ok = top.status == CIVML_OK;
    const bool bottom_absent = bottom.status == CIVML_ERR_NOT_FOUND;
    const bool top_absent = top.status == CIVML_ERR_NOT_FOUND;

    // A call that was refused or raised (neither answered nor "not defined") is a failed read.
    if (!(bottom_ok || bottom_absent) || !(top_ok || top_absent)) {
        r.outcome = kWholeFailed;
        return r;
    }
    if (bottom_absent && top_absent) {
        r.outcome = kWholeNoFunctions;
        return r;
    }
    if (bottom_absent || top_absent) {
        r.outcome = kWholePartial;
        if (bottom_ok) {
            r.bottom = bottom.value;
        }
        if (top_ok) {
            r.top = top.value;
        }
        return r;
    }

    r.bottom = bottom.value;
    r.top = top.value;
    if (r.bottom == -1 && r.top == -1) {
        r.outcome = kWholeDeclared;
        return r;
    }
    if (r.bottom >= 0 && r.bottom < r.top && r.top < grid_height) {
        r.outcome = kBand;
        return r;
    }
    r.outcome = kWholeInvalid;
    return r;
}

const char* outcome_word(RowsOutcome outcome) {
    switch (outcome) {
        case kWholeNoFunctions:
            return "no-functions";
        case kWholeDeclared:
            return "declared-whole";
        case kWholePartial:
            return "partial";
        case kWholeInvalid:
            return "invalid-pair";
        case kWholeFailed:
            return "read-failed";
        case kBand:
            return "band";
        case kWholeWrapped:
            return "wrap-y";
    }
    return "unknown";
}

int32_t band_position(int32_t row, int32_t bottom_row, int32_t top_row) {
    int32_t clamped = row;
    if (clamped < bottom_row) {
        clamped = bottom_row;
    }
    if (clamped > top_row) {
        clamped = top_row;
    }
    return clamped - bottom_row;
}

int32_t signed_minutes(int32_t pos, int32_t rows, int32_t bottom_lat, int32_t top_lat) {
    const int32_t span = top_lat - bottom_lat;
    // The DLL's own order: the product, one truncating division by the rows less one, then the bottom latitude.
    return (pos * span * 60) / (rows - 1) + 60 * bottom_lat;
}

int32_t percent_degrees(int32_t pos, int32_t rows, int32_t bottom_lat, int32_t top_lat) {
    const int32_t span = top_lat - bottom_lat;
    const int32_t percent = (pos * 100) / rows;  // truncates: at most 100 distinct values, the top row stays below 100
    const int32_t degrees = bottom_lat + (percent * span) / 100;
    return degrees < 0 ? -degrees : degrees;     // the stock function returns the absolute value only
}

}  // namespace latitude
}  // namespace civ4cef

/* SPDX-License-Identifier: Apache-2.0 */
#include "arenaplan.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Keep checks active in release builds. */
#define CHECK(expr) do {                                                     \
    if (!(expr)) {                                                           \
        fprintf(stderr, "%s:%d: %s failed\n", __FILE__, __LINE__, #expr);     \
        exit(EXIT_FAILURE);                                                  \
    }                                                                        \
} while (0)

enum { COMPACT = 42, ROW = 40, INVALID = 513 };

/* Frame words are little-endian and may be unaligned. */
static void store(unsigned char *dst, hf_word value) {
    for (unsigned i = 0; i < 8; ++i)
        dst[i] = (unsigned char)(value >> (8 * i));
}

static void row(unsigned char *dst, hf_word size, hf_word alignment,
                hf_word start, hf_word end) {
    store(dst, size);
    store(dst + 8, alignment);
    store(dst + 16, start);
    store(dst + 24, end);
}

static hf_word load(const unsigned char *src) {
    hf_word value = 0;
    for (unsigned i = 0; i < 8; ++i)
        value |= (hf_word)src[i] << (8 * i);
    return value;
}

static hf_word offset(const unsigned char *src) {
    return load(src + 32);
}

static void test_frame(void) {
    unsigned char frame[COMPACT] = {0};
    CHECK(hf_PlanBytes(0) == 0);
    CHECK(hf_PlanBytes(UINT64_MAX) == 0);
    CHECK(hf_Plan(NULL, 0, 0, 0) == 0);
    CHECK(hf_Plan(NULL, 0, 0, UINT64_MAX) > 0);
    CHECK(hf_SetBuffer(frame, COMPACT, 1, 1, 1, 1, 0, 1) == 0);
    CHECK(hf_SetBuffer(frame, COMPACT - 1, 1, 0, 1, 1, 0, 1) == 0);
    CHECK(hf_SetBuffer(frame, COMPACT, 1, 0, 1, 1, 1, 1) == 0);
    CHECK(hf_SetBuffer(frame, COMPACT, 1, 0, 1, 0, 0, 1) == 0);
    CHECK(hf_SetBuffer(frame, COMPACT, 1, 0, INT64_MAX, 3, 0, INT64_MAX) == 1);
    CHECK(hf_Plan(frame, COMPACT, 1, INT64_MAX - 1) == 0);
    CHECK(hf_Plan(frame, COMPACT, 1, INT64_MAX) == 1);
    CHECK(hf_GetOffset(frame, COMPACT, 1, 0) == 0);
    CHECK(hf_GetOffset(frame, COMPACT, 1, 1) == UINT64_MAX);
    CHECK(hf_GetOffset(frame, COMPACT - 1, 1, 0) == UINT64_MAX);
}

static void test_compact(void) {
    unsigned char frame[4 * COMPACT];
    memset(frame, 0xff, sizeof frame);
    /* The last row overlaps all three earlier rows. The smaller blockers
       share bytes with the largest, so alignment pushes the base to 12. */
    row(frame,               10, 1, 0, 1);
    row(frame + COMPACT,      6, 1, 1, 2);
    row(frame + 2 * COMPACT,  3, 1, 1, 2);
    row(frame + 3 * COMPACT,  3, 3, 0, 2);
    CHECK(hf_Place(frame, sizeof frame, 4, 15) == 4);
    CHECK(offset(frame) == 0);
    CHECK(offset(frame + COMPACT) == 0);
    CHECK(offset(frame + 2 * COMPACT) == 6);
    CHECK(offset(frame + 3 * COMPACT) == 12);
    CHECK(hf_Place(frame, sizeof frame, 4, 14) == 3);

    /* First fit needs six bytes here. The exact subset bound is five. */
    row(frame, 3, 1, 0, 1);
    row(frame + COMPACT, 2, 4, 0, 1);
    CHECK(hf_Place(frame, 2 * COMPACT, 2, 5) == 1);
    CHECK(hf_Place(frame, 2 * COMPACT, 2, 6) == 2);
    CHECK(offset(frame + COMPACT) == 4);

    /* The second input is placed first. Rounding its end up to the next
       aligned base and adding five would wrap a 64-bit sum. */
    row(frame, 5, INT64_MAX - 1, 0, 1);
    row(frame + COMPACT, INT64_MAX, 1, 0, 1);
    CHECK(hf_Place(frame, 2 * COMPACT, 2, INT64_MAX) == 0);
    CHECK(hf_Place(frame, COMPACT - 1, 1, 1) == INVALID);
    CHECK(hf_Place(frame, 0, 0, 1) == INVALID);
    CHECK(hf_Place(frame, sizeof frame, 513, 1) == INVALID);
    row(frame, 1, 0, 0, 1);
    CHECK(hf_Place(frame, COMPACT, 1, 1) == INVALID);
    row(frame, 1, 1, 1, 1);
    CHECK(hf_Place(frame, COMPACT, 1, 1) == INVALID);
    row(frame, 1, 1, 0, 1ULL << 63);
    CHECK(hf_Place(frame, COMPACT, 1, 1) == INVALID);
}

/* 632 simultaneous rows have 199396 overlaps. The 633rd crosses the
   200000-edge limit, so PlaceSparse must prepare the sweep event tables.
   Later batches start exactly when their predecessors release the pool. */
static void test_batch(size_t count) {
    const size_t stride = count <= 512 ? COMPACT : ROW;
    const size_t length = stride == COMPACT ? count * stride : (size_t)hf_FrameBytes(count);
    const size_t peak = count < 633 ? count : 633;
    CHECK(hf_PlanBytes(count) == length);
    CHECK(length >= count * stride && length < SIZE_MAX);
    unsigned char *frame = malloc(length + 1);
    CHECK(frame != NULL);
    memset(frame, 0xff, length + 1);
    for (size_t i = 0; i < count; ++i)
        CHECK(hf_SetBuffer(frame, length, count, i, 1, 1, i / peak, i / peak + 1) == 1);

    if (stride == ROW) {
        const hf_word invalid = hf_Dense(count) + 1;
        CHECK(hf_PlaceSparse(frame, length - 1, count, peak) == invalid);
        CHECK(hf_SweepRows(frame, length, count, peak) == invalid);
        store(frame, 0);
        CHECK(hf_PlaceSparse(frame, length, count, peak) == invalid);
        store(frame, 1);
    }

    for (size_t capacity = peak - 1; capacity <= peak; ++capacity) {
        store(frame + 32, UINT64_MAX);
        hf_word status = stride == COMPACT
            ? hf_Place(frame, length, count, capacity)
            : hf_PlaceSparse(frame, length, count, capacity);
        if (count >= 633) {
            CHECK(status == hf_Dense(count));
            CHECK(hf_SweepRows(frame, length - 1, count, capacity) == status + 1);
            /* Even unused late rows must be validated before writes. */
            unsigned char *last = frame + (count - 1) * stride;
            store(last, 0);
            CHECK(hf_SweepRows(frame, length, count, capacity) == status + 1);
            CHECK(offset(frame) == UINT64_MAX);
            store(last, 1);
            status = hf_SweepRows(frame, length, count, capacity);
        }
        CHECK(status == (capacity < peak ? peak - 1 : count));
        CHECK(frame[length] == 0xff);
    }
    for (size_t i = 0; i < count; ++i)
        CHECK(offset(frame + i * stride) == i % peak);
    CHECK(hf_Plan(frame, length, count, peak) == count);
    for (size_t i = 0; i < count; ++i)
        CHECK(hf_GetOffset(frame, length, count, i) == i % peak);
    free(frame);
}

static void test_subset(void) {
    /* Two (size, alignment) pairs followed by four 128-bit subset ends. */
    unsigned char frame[16 * (2 + 4)];
    memset(frame, 0xff, sizeof frame);
    store(frame, 3);
    store(frame + 8, 1);
    store(frame + 16, 2);
    store(frame + 24, 0);
    CHECK(hf_SubsetBound(frame, sizeof frame, 2, 0) == 0);
    CHECK(load(frame + 32) == UINT64_MAX);
    store(frame + 24, 4);
    CHECK(hf_SubsetBound(frame, sizeof frame - 1, 2, 0) == 0);
    CHECK(hf_SubsetBound(frame, sizeof frame, 2, 0) == 4);
    CHECK(load(frame + 32) == 0);
    CHECK(load(frame + 48) == 3);
    CHECK(load(frame + 64) == 2);
    CHECK(load(frame + 80) == 5 && load(frame + 88) == 0);

    /* One item after a reserved interval. Its end carries into word two. */
    store(frame, 2);
    store(frame + 8, 3);
    store(frame + 16, 0);
    store(frame + 24, UINT64_MAX - 1);
    CHECK(hf_SubsetBound(frame, 16 * (2 + 2), 1, 1) == 2);
    CHECK(load(frame + 48) == 1 && load(frame + 56) == 1);
}

static void test_finite(void) {
    /* One family, no arcs, two (pool, offset) choices at word 136 and
       24 workspace words for the two levels of the search stack. */
    unsigned char frame[8 * (136 + 4 + 24)] = {0};
    store(frame + 8 * 132, 1);
    store(frame + 8 * 133, 2);
    store(frame + 8 * 134, 137);
    store(frame + 8 * 139, 1);
    CHECK(hf_FiniteSearch(frame, sizeof frame, 1, 2) == 0);
    store(frame + 8 * 134, 136);
    CHECK(hf_FiniteSearch(frame, sizeof frame - 1, 1, 2) == 0);
    CHECK(hf_FiniteSearch(frame, sizeof frame, 1, 0) == 0);
    CHECK(hf_FiniteSearch(frame, sizeof frame, 1, 1) == 1);
    CHECK(load(frame + 8) == 1);
    CHECK(hf_FiniteSearch(frame, sizeof frame, 1, 2) == 2);
    CHECK(load(frame + 8) == 2 && load(frame + 8 * 4) == 0);
}

int main(void) {
    CHECK(hf_FrameBytes(16384) == 2583040);
    CHECK(hf_FrameBytes(16385) == 80 * 16385 + 3200000);
    CHECK(hf_FrameBytes(100000) == 112 * 100000 + 131088);
    CHECK(hf_FrameBytes(UINT64_MAX) == UINT64_MAX);
    test_frame();
    test_compact();
    test_batch(512);
    test_batch(513);
    test_batch(632);
    test_batch(633);
    test_batch(16384);
    test_batch(16385);
    test_subset();
    test_finite();
    return EXIT_SUCCESS;
}

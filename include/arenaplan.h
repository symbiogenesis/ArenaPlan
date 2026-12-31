/* SPDX-License-Identifier: Apache-2.0 */
#ifndef ARENAPLAN_H
#define ARENAPLAN_H

#ifdef __cplusplus
extern "C" {
#endif

/* Fixed-width ABI shared with the generated HoldFast span exports. */
typedef unsigned long long hf_word;

/* Allocate exactly this many bytes. Zero means empty or too large. */
hf_word hf_PlanBytes(hf_word count);
/* Set each row once before planning. One means success. Lifetimes are [start, end). */
hf_word hf_SetBuffer(unsigned char *frame, hf_word length, hf_word count, hf_word row,
                     hf_word size, hf_word alignment, hf_word start, hf_word end);
/* Read offsets in input order only after hf_Plan returns count. */
hf_word hf_GetOffset(unsigned char *frame, hf_word length, hf_word count, hf_word row);

/* Low-level frame operations. SweepRows consumes the event tables from PlaceSparse. */
hf_word hf_FrameBytes(hf_word count);
hf_word hf_Dense(hf_word count);
hf_word hf_Place(unsigned char *frame, hf_word length, hf_word count, hf_word capacity);
hf_word hf_PlaceSparse(unsigned char *frame, hf_word length, hf_word count, hf_word capacity);
hf_word hf_SweepRows(unsigned char *frame, hf_word length, hf_word count, hf_word capacity);
hf_word hf_SubsetBound(unsigned char *frame, hf_word length, hf_word free_count, hf_word blocks);
hf_word hf_FiniteSearch(unsigned char *frame, hf_word length, hf_word families, hf_word budget);

/* For a representable batch, return count on success, a failed row below
   count on exhaustion, or a value above count on invalid input. */
static inline hf_word hf_Plan(unsigned char *frame, hf_word length, hf_word count, hf_word capacity) {
    if (count == 0)
        return length == 0 && capacity <= 0x7fffffffffffffffULL ? 0 : 1;
    if (count <= 512)
        return hf_Place(frame, length, count, capacity);
    hf_word status = hf_PlaceSparse(frame, length, count, capacity);
    if (status == hf_Dense(count))
        return hf_SweepRows(frame, length, count, capacity);
    return status;
}

#ifdef __cplusplus
}
#endif
#endif

/* SPDX-License-Identifier: Apache-2.0 */
#ifndef ARENAPLAN_HOLDFAST_H
#define ARENAPLAN_HOLDFAST_H

/* Fixed-width ABI shared with the generated HoldFast span exports. */
typedef unsigned long long hf_word;
hf_word hf_FrameBytes(hf_word count);
hf_word hf_Dense(hf_word count);
hf_word hf_Place(unsigned char *frame, hf_word length, hf_word count, hf_word capacity);
hf_word hf_PlaceSparse(unsigned char *frame, hf_word length, hf_word count, hf_word capacity);
hf_word hf_SweepRows(unsigned char *frame, hf_word length, hf_word count, hf_word capacity);

#endif

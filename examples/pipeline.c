/* SPDX-License-Identifier: Apache-2.0 */
#include "arenaplan.h"
#include <stdio.h>
#include <stdlib.h>

int main(void) {
    const hf_word count = 3, capacity = 7;
    const hf_word length = hf_PlanBytes(count);
    unsigned char *frame = malloc(length);
    if (!frame) return EXIT_FAILURE;

    /* Each row gives size, alignment, start and exclusive end. */
    if (hf_SetBuffer(frame, length, count, 0, 4, 1, 0, 2) != 1 ||
        hf_SetBuffer(frame, length, count, 1, 3, 1, 1, 3) != 1 ||
        hf_SetBuffer(frame, length, count, 2, 2, 1, 2, 4) != 1 ||
        hf_Plan(frame, length, count, capacity) != count) {
        free(frame);
        return EXIT_FAILURE;
    }
    printf("decode=%llu filter=%llu encode=%llu\n",
           hf_GetOffset(frame, length, count, 0),
           hf_GetOffset(frame, length, count, 1),
           hf_GetOffset(frame, length, count, 2));
    free(frame);
    return EXIT_SUCCESS;
}

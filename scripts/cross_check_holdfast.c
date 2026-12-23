// SPDX-License-Identifier: Apache-2.0
// Exercise the generated C consumer only after HoldFast accepts the layout.
#include <inttypes.h>
#include <stdio.h>
#include "plan.h"

static hf_arena arena;

int main(void) {
    for (uint64_t i = 0; i < HF_AP_COUNT; ++i) {
        uint64_t slot, offset, size, start, end;
        if (scanf("%" SCNu64 "%" SCNu64 "%" SCNu64 "%" SCNu64 "%" SCNu64,
                  &slot, &offset, &size, &start, &end) != 5) return 1;
        uint64_t ticket = hf_arena_acquire(&arena, slot, start);
        if (!ticket || hf_ap_position(&arena, ticket, 0) != offset ||
            hf_ap_position(&arena, ticket, size - 1) != offset + size - 1 ||
            hf_arena_read(&arena, ticket, size) != -1 ||
            !hf_arena_write(&arena, ticket, 0, 42) ||
            hf_arena_read(&arena, ticket, 0) != 42) return 2;
        if (!hf_arena_release(&arena, ticket) ||
            hf_arena_read(&arena, ticket, 0) != -1 ||
            hf_arena_acquire(&arena, slot, end)) return 3;
    }
    return 0;
}

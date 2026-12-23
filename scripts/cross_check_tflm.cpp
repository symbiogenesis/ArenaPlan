// SPDX-License-Identifier: Apache-2.0
#include <iostream>
#include <vector>
#include "tflm_checked_plan.h"

int main() {
    int count, height, alignment, preserve;
    if (!(std::cin >> count >> height >> alignment >> preserve) || count < 1) return 1;
    std::vector<arenaplan::BufferPlan> rows(count);
    for (auto& r : rows) {
        if (!(std::cin >> r.size >> r.first >> r.last >> r.offset)) return 2;
    }
    arenaplan::CheckedOfflinePlanner planner(rows.data(), count, height, alignment, preserve);
    if (!planner.valid_plan()) {
        std::cout << "rejected\n";
        return 0;
    }
    tflite::MicroMemoryPlanner& api = planner;
    if (api.Init(nullptr, 0) != kTfLiteOk) return 3;
    for (const auto& r : rows) {
        if (api.AddBuffer(r.size, r.first, r.last, r.offset) != kTfLiteOk) return 4;
    }
    for (int i = 0; i < count; ++i) {
        int offset = -1;
        if (api.GetOffsetForBuffer(i, &offset) != kTfLiteOk ||
            offset != rows[i].offset) return 5;
    }
    if (!planner.ready() || api.GetMaximumMemorySize() != static_cast<size_t>(height)) return 6;
    std::cout << "accepted\n";
}

// SPDX-License-Identifier: Apache-2.0
// Host-only stdin/stdout driver for the pinned TFLite Micro greedy planner.
#include <climits>
#include <iostream>
#include <vector>

#include "tensorflow/lite/micro/memory_planner/greedy_memory_planner.h"

int main() {
  int count, alignment;
  if (!(std::cin >> count >> alignment) || count < 1 || count > 4096 ||
      alignment < 1) return 2;
  using tflite::micro::GreedyMemoryPlanner;
  std::vector<unsigned char> scratch(count * GreedyMemoryPlanner::per_buffer_size());
  GreedyMemoryPlanner planner;
  if (planner.Init(scratch.data(), static_cast<int>(scratch.size())) != kTfLiteOk)
    return 1;
  int total = 0;
  for (int i = 0; i < count; ++i) {
    int size, first, last;
    if (!(std::cin >> size >> first >> last) || size <= 0 ||
        size % alignment || size > INT_MAX - total || first < 0 || first > last)
      return 2;
    total += size;
    if (planner.AddBuffer(size, first, last) != kTfLiteOk) return 1;
  }
  if (planner.GetBufferCount() != count) return 1;
  std::cout << planner.GetMaximumMemorySize();
  for (int i = 0; i < count; ++i) {
    int offset;
    if (planner.GetOffsetForBuffer(i, &offset) != kTfLiteOk) return 1;
    std::cout << ' ' << offset;
  }
  std::cout << '\n';
}

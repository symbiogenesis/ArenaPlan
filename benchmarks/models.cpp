// SPDX-License-Identifier: Apache-2.0
// Host-only trace and replay fixture for the pinned TFLite Micro models.
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <iterator>
#include <vector>

#include "arenaplan/native/tflm_checked_plan.h"
#include "tensorflow/lite/micro/memory_planner/greedy_memory_planner.h"
#include "tensorflow/lite/micro/micro_arena_constants.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"

namespace {
// CommitPlan reads the offsets before the interpreter reuses planner scratch.
// Copy them here while the greedy planner's backing is still valid.
class Recorder final : public tflite::MicroMemoryPlanner {
 public:
  TfLiteStatus Init(unsigned char* scratch, int size) override {
    rows.clear();
    return greedy.Init(scratch, size);
  }

  size_t GetMaximumMemorySize() override { return greedy.GetMaximumMemorySize(); }
  int GetBufferCount() override { return greedy.GetBufferCount(); }
  bool preserves_all_tensors() const override { return greedy.preserves_all_tensors(); }

  TfLiteStatus AddBuffer(int size, int first, int last) override {
    if (greedy.AddBuffer(size, first, last) != kTfLiteOk)
      return kTfLiteError;
    rows.push_back({size, first, last, -1});
    return kTfLiteOk;
  }

  // The four fixtures use online planning only. Never drop a fixed address.
  TfLiteStatus AddBuffer(int, int, int, int) override { return kTfLiteError; }

  TfLiteStatus GetOffsetForBuffer(int i, int* offset) override {
    if (greedy.GetOffsetForBuffer(i, offset) != kTfLiteOk)
      return kTfLiteError;
    rows[i].offset = *offset;
    return kTfLiteOk;
  }

  std::vector<arenaplan::BufferPlan> rows;

 private:
  tflite::micro::GreedyMemoryPlanner greedy;
};

constexpr int kAlignment = tflite::MicroArenaBufferAlignment();
alignas(kAlignment) uint8_t arena[1024 * 1024];

bool Run(const tflite::Model* model, tflite::MicroMemoryPlanner* planner) {
  tflite::MicroMutableOpResolver<6> ops;
  if (ops.AddFullyConnected() != kTfLiteOk || ops.AddReshape() != kTfLiteOk ||
      ops.AddDepthwiseConv2D() != kTfLiteOk || ops.AddSoftmax() != kTfLiteOk ||
      ops.AddAveragePool2D() != kTfLiteOk || ops.AddConv2D() != kTfLiteOk)
    return false;
  auto* allocator = tflite::MicroAllocator::Create(arena, sizeof(arena), planner);
  if (!allocator) return false;
  tflite::MicroInterpreter interpreter(model, ops, allocator);
  if (interpreter.AllocateTensors() != kTfLiteOk ||
      interpreter.inputs_size() != 1 || interpreter.outputs_size() != 1)
    return false;
  TfLiteTensor* input = interpreter.input(0);
  TfLiteTensor* output = interpreter.output(0);
  if (!input || !output || !input->bytes || !output->bytes) return false;
  const float angles[] = {0, 1, 3, 5};
  for (int trial = 0; trial < 4; ++trial) {
    if (input->type == kTfLiteFloat32 && input->bytes == sizeof(float)) {
      input->data.f[0] = angles[trial];
    } else if (input->type == kTfLiteInt8) {
      for (size_t i = 0; i < input->bytes; ++i)
        input->data.int8[i] = static_cast<int>((i * 17 + trial * 64) % 256) - 128;
    } else {
      return false;
    }
    if (interpreter.Invoke() != kTfLiteOk) return false;
    std::printf("AP output ");
    for (size_t i = 0; i < output->bytes; ++i)
      std::printf("%02x", static_cast<unsigned char>(output->data.raw[i]));
    std::printf("\n");
  }
  return true;
}
}  // namespace

int main(int argc, char** argv) {
  if (argc != 2 && (argc != 3 || std::strcmp(argv[2], "--replay") != 0)) return 2;
  std::ifstream file(argv[1], std::ios::binary);
  std::vector<char> data((std::istreambuf_iterator<char>(file)), {});
  flatbuffers::Verifier verifier(reinterpret_cast<const uint8_t*>(data.data()), data.size());
  if (data.empty() || !tflite::VerifyModelBuffer(verifier)) return 2;
  const auto* model = tflite::GetModel(data.data());
  if (model->version() != TFLITE_SCHEMA_VERSION) return 2;
  if (argc == 2) {
    Recorder planner;
    if (!Run(model, &planner)) return 1;
    std::printf("AP alignment %d\n", kAlignment);
    for (const auto& row : planner.rows)
      std::printf("AP row %d %d %d %d\n", row.size, row.first, row.last, row.offset);
    return 0;
  }
  int extent, count;
  if (!(std::cin >> extent >> count) || extent < 0 || extent > static_cast<int>(sizeof(arena)) ||
      count <= 0 || count > 1024) return 2;
  std::vector<arenaplan::BufferPlan> rows(count);
  for (auto& row : rows)
    if (!(std::cin >> row.size >> row.first >> row.last >> row.offset)) return 2;
  arenaplan::CheckedOfflinePlanner planner(rows.data(), count, extent, kAlignment);
  return planner.valid_plan() && Run(model, &planner) && planner.ready() ? 0 : 1;
}

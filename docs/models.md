# TFLite Micro model traces

Four upstream models ran on the host with TFLite Micro's
`GreedyMemoryPlanner` and again through ArenaPlan's
[`CheckedOfflinePlanner`](../arenaplan/native/tflm_checked_plan.h).
Each pair ran the same four deterministic inputs. The output tensors
matched byte for byte in all 16 pairs.

| Model and captured trace | Buffers | Greedy bytes | Replayed bytes | Offsets changed | Output bytes compared |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Hello world, float](../benchmarks/models/hello_world_float.json) | 4 | 128 | 128 | 0 | 16 |
| [Hello world, int8](../benchmarks/models/hello_world_int8.json) | 4 | 32 | 32 | 4 | 4 |
| [Micro speech, quantized](../benchmarks/models/micro_speech_quantized.json) | 5 | 5,968 | 5,968 | 0 | 16 |
| [Person detection](../benchmarks/models/person_detect.json) | 32 | 55,296 | 55,296 | 6 | 8 |

The numbers cover the planned arena head. Persistent metadata, temporary
allocator scratch and the host harness have separate costs. The interpreter
gets a 1 MiB aligned arena in both runs. The traces assume synchronous
inference using the supplied kernel lifetimes. These runs compare outputs
on selected inputs. They establish neither model accuracy nor equivalence
for every input or target.

## Reproduce the traces

Use a Linux host with Python 3.12+, GNU Make, G++, Git, curl and tar.
The recorded build used Ubuntu 26.04 under WSL, AArch64 and G++ 15.2.0.
Run from the ArenaPlan checkout. Upstream Make downloads the third-party
sources declared by this revision. The model files stay in the temporary
build directory.

```sh
TFLM=$(mktemp -d)
PIN=4eaa491c1c8dedd9a3baf421968afd0d5b82f6aa
curl -fLsS "https://codeload.github.com/tensorflow/tflite-micro/tar.gz/$PIN" -o "$TFLM/source.tar.gz"
echo "ff51b6d44684706cfecd41672817e1c8ab77c2c64d04769e5f27b9140e5bcf32  $TFLM/source.tar.gz" | sha256sum -c -
tar xf "$TFLM/source.tar.gz" --strip-components=1 --no-same-owner -C "$TFLM"
make -C "$TFLM" -j8 -f tensorflow/lite/micro/tools/make/Makefile microlite
python3 -m benchmarks.models --tflm-root "$TFLM" --library "$TFLM/gen/linux_$(uname -m)_default_gcc/lib/libtensorflow-microlite.a"
```

Use `--output DIR` to write a separate set of JSON files. The default
updates the four files under `benchmarks/models/`. The
[generator](../benchmarks/models.py) checks each model's SHA-256 plus
the [pinned interface headers and license](../arenaplan/native/interfaces.json).
It trusts the supplied build and host toolchain. Floating-point output
bytes can differ across hosts. Each comparison uses a single build for
both executions. The [offline tests](../tests/test_models.py) inspect
the retained layouts, output records and lifetime conversion.

## How the trace is collected

The [C++ recorder](../benchmarks/models.cpp) delegates planning to the
upstream greedy implementation. It captures every online `AddBuffer` in
call order and copies offsets as the allocator commits the plan. Buffer
IDs are planner indices. The allocator has already rounded sizes to
16-byte alignment. An inclusive first and last use becomes
`[first, last + 1)`. The original extent sets the portable pool capacity.
The recorder refuses offline offsets.

The generator checks the original layout, calls `plan` with a budget of
1,000 and independently verifies the selected result. It converts the
selected offsets back to planner order and inclusive time bounds. A fresh
interpreter uses the checked offline consumer, which verifies the request
sequence against the plan during allocation. Float inputs are angles
0, 1, 3 and 5 radians. For int8 tensors the input at byte index `i` on
trial `t` is `((17*i + 64*t) mod 256) - 128`, for `t` from 0 to 3.
Each retained trace includes the original layout, selected placement,
both sets of raw outputs, input recipe and source URL.

The models come from the
[pinned TensorFlow Lite Micro repository](https://github.com/tensorflow/tflite-micro/tree/4eaa491c1c8dedd9a3baf421968afd0d5b82f6aa/tensorflow/lite/micro)
under its [Apache-2.0 license](https://github.com/tensorflow/tflite-micro/blob/4eaa491c1c8dedd9a3baf421968afd0d5b82f6aa/LICENSE).
ArenaPlan distributes the trace data and extraction code under Apache-2.0.
The model binaries are retrieved separately during reproduction.

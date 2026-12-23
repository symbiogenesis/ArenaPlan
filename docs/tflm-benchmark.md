# TFLite Micro greedy comparison

The [C++ driver](../benchmarks/tflm_run.cpp) calls TFLite Micro's
`GreedyMemoryPlanner` directly. The [Python bridge](../benchmarks/tflm_run.py)
converts half-open lifetimes to inclusive first and last uses, sends rows
in input order and checks the returned offsets and height against the
original instance. It passes sizes unchanged.

## Build and run

Follow the [model trace instructions](models.md#reproduce-the-traces)
to build `libtensorflow-microlite.a` from revision
`4eaa491c1c8dedd9a3baf421968afd0d5b82f6aa`. Use the same tree and
target directory to build the benchmark. From the ArenaPlan root on
ARM64 Linux, with `tree` set to the TFLite Micro checkout, run

```sh
mkdir -p build/integration
c++ -std=c++17 -O2 -DTF_LITE_STATIC_MEMORY -fno-rtti -fno-exceptions \
  -I"$tree" benchmarks/tflm_run.cpp \
  "$tree/gen/linux_aarch64_default_gcc/lib/libtensorflow-microlite.a" \
  -o build/integration/tflm
python - <<'PY'
import json
from pathlib import Path
from arenaplan import parse_instance, pool_heights
from benchmarks.tflm_run import candidate

instance = parse_instance(json.loads(Path("examples/instance.json").read_bytes()))
rows = candidate(instance, Path("build/integration/tflm"))
print(rows, pool_heights(instance, rows))
PY
```

On 2026-12-22 in WSL with GCC 15.2.0 the pipeline returned offsets
`0, 4, 0` with a checked height of **7 bytes**. The driver SHA-256 was
`439ee0f930918c97bd02893651008888333add8b329e8a659a5ff49c1d16dcc5`.
The upstream `greedy_memory_planner.cc` SHA-256 was
`69657905f4def9504acc81f53f16463f9fc5a16ad841c1f39015ae29803d5b32`.

## Comparable inputs

Use one unreserved pool with 1 through 4,096 positive buffers. Each
buffer needs one interval, the same alignment and a size already padded
to that alignment. Last uses and aggregate size must fit signed 32-bit
integers. Fixed offsets, explicit edges and aliases are outside this
online comparison. The executable has a five-second timeout. A proposal
that exceeds the declared capacity fails the independent check.

The driver allocates temporary host scratch using the pinned planner's
`per_buffer_size()`. The compared height covers the planned buffer region.
It excludes planner scratch, interpreter metadata and other runtime costs.
The [offline tests](../tests/test_tflm_run.py) exercise the protocol and
unsupported shapes. See the [model traces](models.md) for runtime checks.

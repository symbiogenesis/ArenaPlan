# ArenaPlan

ArenaPlan is a **static memory planner** for buffers with known sizes and
lifetimes. It assigns each buffer a fixed byte offset so buffers used at
different times can share memory. Your program allocates the memory and
uses the offsets without needing Python.

## Benchmarks

ArenaPlan found and verified the smallest possible layout for **all 18
single-pool inputs**. On ARM64 Linux under WSL, median planning time was
**5.29 ms** on the 11 [MiniMalloc cases A–K](docs/benchmarks.md#minimalloc-challenging-suite)
and **0.26 ms** on the [seven small traces](docs/benchmarks.md#seven-smaller-traces).

| Planner | Fits 1 MiB (A–K) | Optimal (A–K) | Median (A–K) | Optimal (small) | Median (small) |
| --- | ---: | ---: | ---: | ---: | ---: |
| ArenaPlan | 11/11 | 11/11 | 5.29 ms | 7/7 | 0.26 ms |
| MiniMalloc minimize | 8/11 | 8/11 | 2,497.95 ms | 7/7 | 2.19 ms |
| MiniMalloc fit | 11/11 | 8/11 | 1,695.00 ms | 7/7 | 1.96 ms |
| TFLite Micro | 0/11 | 0/11 | 12.73 ms | 7/7 | 5.95 ms |
| ExecuTorch | 0/11 | 0/11 | 18.45 ms | 6/7 | 1.47 ms |
| idealloc | 0/33 | 0/33 | 15.06 ms | 21/21 | 9.28 ms |

[Native HoldFast](docs/search.md#native-first-fit) now runs interval first
fit by default. In [ten paired rounds](docs/benchmarks.md#native-first-fit),
median first-fit time fell on all 18 inputs, and median time for the full
plan fell on 14. The table above includes the full search and placement
check. [Contour packing](docs/search.md#automatic-interval-packing) produced
all 11 A–K layouts.

**Optimal** counts runs that matched the peak number of bytes needed at
once. Each planner ran once per input in a fresh process, except idealloc,
which ran three times. Medians include failed attempts and imports made
during planning.

[Full results and methodology](docs/benchmarks.md#scorecard)

## Quick start

Use **64-bit CPython 3.15 or newer**. Platform wheels include the native
extension. From a source checkout, build it once with a C11 compiler and
Python development headers, then run the [example pipeline](examples/instance.json).
Neither a HoldFast checkout nor a compiler is needed at runtime.

```sh
python -m pip install -e .
python -m arenaplan solve --instance examples/instance.json --certify
```

ArenaPlan reports `checked optimal` at **7 bytes**. Giving each buffer
its own space would take 9 bytes.

`solve` automatically selects [search strategies](docs/search.md) for
the supplied constraints and work budget. It checks candidate layouts
before accepting them. Add `--certify` to request a proof of minimum
bytes. A `checked feasible` result fits but may have room to shrink.

| Buffer | Size | Active ticks | Byte offset |
| --- | ---: | --- | ---: |
| `decode` | 4 bytes | 0, 1 | 0 |
| `filter` | 3 bytes | 1, 2 | 4 |
| `encode` | 2 bytes | 2, 3 | 0 |

At tick 1, `decode` and `filter` need all 7 bytes at once. At tick 2,
`decode` has finished, so `encode` can reuse its first 2 bytes.
If `decode` runs one tick longer, both buffers need those bytes at once.

Add `--json` to get each buffer's pool and offset in the `placement` array.
The editable install also provides the `arenaplan` command.

## Improve an existing layout

Pass your current offsets as the [baseline](examples/baseline.json).
With `--auto`, ArenaPlan checks the baseline, then looks for a smaller
layout. By default, no memory pool can grow.

```sh
python -m arenaplan plan --instance examples/instance.json --baseline examples/baseline.json --auto
```

### Python API

```python
import json
from pathlib import Path

import arenaplan as ap

examples = Path("examples")
instance = ap.parse_instance(json.loads((examples / "instance.json").read_bytes()))
baseline = json.loads((examples / "baseline.json").read_bytes())
result = ap.plan(instance, baseline, auto=True)
print(result["placement"])
```

ArenaPlan can only check the constraints you supply. Include every read
and write in each buffer's lifetime, even if a device finishes the work
after your code returns.

## Documentation

- [Input format](docs/planning.md#input-format) and [verification](docs/planning.md#certification-and-replay)
- [Pool limits](docs/planning.md#when-a-pool-may-grow) and [buffer lifetimes](docs/contracts.md)
- [HoldFast first fit](docs/search.md#holdfast-first-fit) and [placement cross-checks](docs/cross-check.md)
- [Multi-pool bounds](docs/pool-bounds.md), [large intervals](docs/large-intervals.md) and [reuse costs](docs/reuse.md)
- [SAT certificates](docs/certificates.md) and [reproducible stress cases](docs/stress.md)
- [Interactive viewer](docs/viewer.md) and [planner integrations](docs/adapters.md)
- [Contributing](CONTRIBUTING.md) and [changelog](CHANGELOG.md)

ArenaPlan grew out of [FreeHold](https://github.com/symbiogenesis/FreeHold).
Code, data and proofs use [Apache 2.0](LICENSE.md). Documentation uses
[CC BY 4.0](LICENSE-docs.md). See [NOTICE](NOTICE) for attribution.

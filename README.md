# ArenaPlan

ArenaPlan is a **static memory planner** for buffers with known sizes and
lifetimes. It assigns each buffer a fixed byte offset so buffers used at
different times can share memory. Your program allocates the memory and
uses the offsets without needing Python.

## Benchmarks

ArenaPlan found and verified the smallest possible layout for **all 18
single-pool inputs**. Median planning time was **5.46 ms** on the 11
[MiniMalloc cases A–K](docs/benchmarks.md#minimalloc-challenging-suite)
and **0.40 ms** on the [seven small traces](docs/benchmarks.md#seven-smaller-traces).

| Planner | Fits 1 MiB (A–K) | Optimal (A–K) | Median (A–K) | Optimal (small) | Median (small) |
| --- | ---: | ---: | ---: | ---: | ---: |
| ArenaPlan | 11/11 | 11/11 | 5.46 ms | 7/7 | 0.40 ms |
| MiniMalloc minimize | 8/11 | 8/11 | 2,282.67 ms | 7/7 | 1.57 ms |
| MiniMalloc fit | 11/11 | 8/11 | 1,624.68 ms | 7/7 | 2.28 ms |
| TFLite Micro | 0/11 | 0/11 | 10.20 ms | 7/7 | 5.01 ms |
| ExecuTorch | 0/11 | 0/11 | 14.26 ms | 6/7 | 0.69 ms |
| idealloc | 0/33 | 0/33 | 19.01 ms | 21/21 | 12.25 ms |

**Optimal** counts runs that matched the peak number of bytes needed at
once. Each planner ran once per input in a fresh process, except idealloc,
which ran three times. Medians include failed attempts and imports made
during planning.

[Full results and methodology](docs/benchmarks.md#scorecard)

## Quick start

ArenaPlan requires **Python 3.15 or newer**. Run the
[example pipeline](examples/instance.json) from the repository root.
No extra packages are required.

```sh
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
To install the library and the `arenaplan` command, run `python -m pip install .`.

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

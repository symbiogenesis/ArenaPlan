# ArenaPlan

ArenaPlan is a **static memory planner** for buffers with known sizes and
lifetimes. It assigns each buffer a fixed byte offset so buffers used at
different times can share memory. Your program allocates the memory and
uses the offsets without needing Python.

## Quick start

Run the [example pipeline](examples/instance.json) from the repository
root with Python 3.12 or later. No extra packages are required.

```sh
python -m arenaplan solve --instance examples/instance.json --certify
```

ArenaPlan reports `checked optimal` at **7 bytes**. Giving each buffer
its own space would take 9 bytes.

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

## Benchmarks

ArenaPlan found and verified the smallest possible layout on all 18
single-pool inputs. Median planning time was **5.67 ms** on the 11
[MiniMalloc cases A–K](https://github.com/google/minimalloc/tree/9f5cf810fec4494df473c23cffd0567989e81b69/benchmarks/challenging)
and **0.30 ms** on the [seven smaller examples](benchmarks/results.md).

<details>
<summary>Compare memory use and planning time across planners</summary>

### Memory needed on the target

**Minimum** means the layout matches the peak number of bytes needed
at once. **Arena** shows the smallest and largest layouts returned,
including those over 1 MiB. Each planner ran once per input and
configuration, except idealloc, which ran three times.

| Planner | 7 traces at minimum | A–K fit in 1 MiB | A–K at minimum | A–K arena (KiB) |
| --- | ---: | ---: | ---: | ---: |
| ArenaPlan | 7/7 | 11/11 | 11/11 | 963–1,024 |
| MiniMalloc minimize | 7/7 | 8/11 | 8/11 | 1,015–1,024 |
| MiniMalloc fit | 7/7 | 11/11 | 8/11 | 1,023–1,024 |
| TFLite Micro | 7/7 | 0/11 | 0/11 | 1,268–1,444 |
| ExecuTorch | 6/7 | 0/11 | 0/11 | 1,305–1,855 |
| idealloc | 21/21 | 0/33 | 0/33 | 1,261–1,444 |

### Planning cost

Wall time includes every attempt, even when a planner returned no
usable layout. Worker and child columns show peak resident memory.
These peaks can occur at different times, so don't add them together.

Each planner [counts work differently](docs/benchmarks.md#reading-the-scorecard).
Work shows the median count, with the maximum in parentheses when
counts vary.

#### MiniMalloc challenging suite A–K (154–454 buffers)

| Planner | Median (ms) | Max (ms) | Worker (MiB) | Child (MiB) | Work |
| --- | ---: | ---: | ---: | ---: | ---: |
| ArenaPlan | 5.67 | 637.56 | 22.5 | — | 144 (93,725) steps |
| MiniMalloc minimize | 2,313.53 | 5,001.43 | 33.0 | — | 15,434 (317,972) backtracks |
| MiniMalloc fit | 1,724.65 | 2,837.42 | 34.9 | — | 13,006 (153,368) backtracks |
| TFLite Micro | 11.44 | 15.03 | 23.2 | 22.8 | 296 (454) placements |
| ExecuTorch | 14.66 | 32.38 | 480.3 | 175.0 | 296 (454) placements |
| idealloc | 13.29 | 20.26 | 25.6 | 25.0 | 1 iteration |

#### Seven smaller traces (3–32 buffers)

| Planner | Median (ms) | Max (ms) | Worker (MiB) | Child (MiB) | Work |
| --- | ---: | ---: | ---: | ---: | ---: |
| ArenaPlan | 0.30 | 0.81 | 21.7 | — | 1 step |
| MiniMalloc minimize | 3.22 | 4.04 | 30.2 | — | 8 (15) backtracks |
| MiniMalloc fit | 2.84 | 6.36 | 29.8 | — | 0 backtracks |
| TFLite Micro | 8.71 | 10.08 | 22.5 | 22.3 | 5 (32) placements |
| ExecuTorch | 0.73 | 1.95 | 476.2 | 174.5 | 5 (32) placements |
| idealloc | 7.76 | 20.69 | 24.8 | 24.2 | 1 iteration |

</details>

See [benchmark methods and results](docs/benchmarks.md) for the test
hardware, individual runs and instructions to reproduce the comparison.

## Documentation

- [Input format](docs/planning.md#input-format) and [verification](docs/planning.md#certification-and-replay)
- [Pool limits](docs/planning.md#when-a-pool-may-grow) and [buffer lifetimes](docs/contracts.md)
- [Interactive viewer](docs/viewer.md) and [planner integrations](docs/adapters.md)
- [Contributing](CONTRIBUTING.md) and [changelog](CHANGELOG.md)

ArenaPlan grew out of [FreeHold](https://github.com/symbiogenesis/FreeHold).
Code, data and proofs use [Apache 2.0](LICENSE.md). Documentation uses
[CC BY 4.0](LICENSE-docs.md). See [NOTICE](NOTICE) for attribution.

# ArenaPlan

ArenaPlan is a static memory planner written in [HoldFast](https://github.com/symbiogenesis/HoldFast).
Given buffer sizes, alignments and lifetimes, it assigns byte offsets in
one memory pool. Your program owns the pool and uses the offsets to access
each buffer.

## Example

A three-stage pipeline needs seven bytes of storage.

| Buffer | Size | Lifetime | Offset |
| --- | ---: | --- | ---: |
| decode | 4 | [0, 2) | 0 |
| filter | 3 | [1, 3) | 4 |
| encode | 2 | [2, 4) | 0 |

At tick 1, decode and filter need all seven bytes. At tick 2, decode has
finished, so encode can reuse its first two bytes. Each lifetime includes
the start tick and excludes the end tick. Include any work that continues
after a function returns, such as a device reading the buffer.

## Build and test

Use CMake 3.18 or later and a 64-bit C11 compiler. The repository includes
the C files generated from the [HoldFast sources](src/).

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure
```

The build produces the `arenaplan` static library. The tests run the
[pipeline example](examples/pipeline.c) and exercise all four kernels.

## Plan a batch

Include [arenaplan.h](include/arenaplan.h) and link against `arenaplan`.

1. Allocate a scratch buffer of `hf_PlanBytes(count)` bytes. Zero means
   the batch is empty or too large to represent.
2. Call `hf_SetBuffer` for each input row. Pass the size and alignment in
   bytes, followed by the start and end ticks. Check that each call returns
   one. Size and alignment must be positive. All inputs must fit in the
   range 0 through 2⁶³ − 1, and each end must be greater than its start.
3. Call `hf_Plan` with the pool capacity. A return value equal to the
   buffer count means success. A smaller value identifies the first row
   the planner could not place. A larger value indicates invalid input.
4. On success, read each offset with `hf_GetOffset` in input order, then
   release the scratch buffer.

The planner uses first fit in decreasing size order. For large batches
with more than 200,000 overlapping pairs, it switches to a time sweep.
A failed attempt leaves feasibility open. The planner does not certify
that a layout is optimal.

The library also exposes [subset packing](src/subset.hf) and
[finite-domain search](src/finite.hf) for callers that provide their own
search frames. [Native tests](tests/native.c) show both formats.

## Python binding

On 64-bit CPython 3.15 or later, install from a checkout with
`python -m pip install .`. A platform wheel already contains the compiled
module and has no runtime dependencies.

```python
import arenaplan

buffers = [(4, 1, 0, 2), (3, 1, 1, 3), (2, 1, 2, 4)]
assert arenaplan.place(buffers, capacity=7) == (0, 4, 0)
assert arenaplan.place(buffers, capacity=6) is None
```

Each tuple holds `(size, alignment, start, end)`. The binding calls
`hf_Plan` and returns offsets in input order, or `None` if the planner
cannot place a buffer. Invalid input raises an exception.

## Development

See [Contributing](CONTRIBUTING.md) for source generation and proof replay,
and the [changelog](CHANGELOG.md) for API changes. The
[HoldFast integration test](tests/placement.hf) shows how to derive
lifetimes from [device events](tests/lifetimes.hf) and independently
check the offsets returned by the Python binding.

ArenaPlan grew out of [FreeHold](https://github.com/symbiogenesis/FreeHold).
Code and proofs use [Apache 2.0](LICENSE.md). Documentation uses
[CC BY 4.0](LICENSE-docs.md). See [NOTICE](NOTICE) for attribution.

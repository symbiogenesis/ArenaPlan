# Optional SuperMalloc adapter

Use a separate Python 3.12–3.14 environment with a compatible
[OmniMalloc 1.0.0](https://pypi.org/project/omnimalloc/1.0.0/) wheel.

The reviewed release is Apache-2.0, published from
[commit 1034107](https://github.com/fpedd/omnimalloc/tree/1034107e63919c09701f9490f6de679ee613d567).
The runner checks the [Python search policy](https://github.com/fpedd/omnimalloc/blob/1034107e63919c09701f9490f6de679ee613d567/src/python/omnimalloc/allocators/supermalloc.py)
digest and records the platform-specific extension digest. Use only trusted
packages. For reproduction, the CPython 3.14 Linux ARM64 wheel used to
generate the fixture had SHA-256
`82093bee35a1ab590421a664fdd4b190dc7df875f46c554c7e42f47a28c9a051`.

## Use as a candidate

Use the installed adapter with either `ap.solve` or `ap.plan`. For a
parsed `instance`, the following tries SuperMalloc before the built-in
automatic strategies.

```python
from functools import partial

import arenaplan as ap
from arenaplan.supermalloc import candidate

native = partial(candidate, threads=6, seconds=5)
result = ap.solve(instance, candidates=[native], auto=True, certify=True)
```

The callback checks the original capacity and
accepts one unreserved pool of movable positive single-interval buffers
without aliases or extra conflicts. Every size must be divisible by each
alignment. The adapter divides sizes by the least common multiple of the
alignments and multiplies returned offsets by that unit. It never rounds a
size or changes lifetime endpoints. The callback runs synchronously in the
caller and has only SuperMalloc's internal timeout. Explicit candidates
run even at zero built-in search budget. Pass 1–256 threads and 1–3,600
whole seconds. Use a trusted installation of the native package.

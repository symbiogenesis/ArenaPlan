# Replaying the MiniMalloc integration

[The optional driver](../benchmarks/minimalloc_run.py) uses the upstream
Python extension and the ordinary [ArenaPlan adapter](adapters.md#minimalloc).
Build the pinned source with its exact submodules in an isolated Linux
environment with a C++20 compiler. Run these commands from the ArenaPlan
source root with a fresh build directory.

```sh
git clone https://github.com/google/minimalloc.git build/minimalloc-src
git -C build/minimalloc-src checkout --detach 9f5cf810fec4494df473c23cffd0567989e81b69
git -C build/minimalloc-src submodule update --init --recursive
uv venv --python 3.15.3 build/minimalloc/env
. build/minimalloc/env/bin/activate
uv pip install cmake==3.31.10 ninja==1.13.2 pybind11==3.1.0 scikit-build-core==1.2.1
uv pip install --no-build-isolation ./build/minimalloc-src
python -m benchmarks.minimalloc_run
```

The integration runs a small deterministic program using each layout
of the [three-stage pipeline](../examples/instance.json). Decode writes
four bytes, the filter computes three first differences, then encode
adds adjacent differences. The driver checks each solver result using
both upstream `validate` and ArenaPlan's original buffer constraints.
It verifies outputs against the expected bytes and reports the native
extension digest for run identification. The operator supplies the
trusted installation. The extension's package version alone cannot
identify the pinned source revision.

## Recorded run

On 2026-12-22 under ARM64 Linux in WSL, GCC 15.2.0 and the versions
above built the unmodified source archives. The pinned Abseil revision
was `b75a3ff4afda9654649328e25555181759d7ad69` and GoogleTest was
`391ce627def20c1e8a54d10b12949b15086473dd`. The MiniMalloc archive SHA-256
was `821361a9902fccc44ba9a26290e5cf85a29a0ad5b7b2cc227476599d0293bbc4`.
The resulting extension SHA-256 was
`d725e70cbab5d0852e3e222844468f3b10df66270f65060426c61549725c4e35`.

| Path | Decode, filter, encode offsets | Height | Output bytes |
| --- | --- | ---: | --- |
| Supplied separate layout | 0, 4, 7 | 9 | 5, 7 |
| MiniMalloc ordinary solver | 0, 4, 0 | 7 | 5, 7 |
| ArenaPlan adapter with 1,000 search units | 0, 4, 0 | 7 | 5, 7 |
| MiniMalloc with capacity minimization | 0, 4, 0 | 7 | 5, 7 |

The benchmark entry point `candidate(instance)` returns the native
solver's placement with capacity minimization enabled. Each solver
has a five-second timeout. The binding can return no solution without
distinguishing timeout from failure. No optimality or infeasibility
claim follows from a native return value. The benchmark admits one
unreserved pool with positive sizes and nonempty lifetimes. It preserves
alignment, fixed offsets and inactive gaps. It declines aliases, explicit
edges, and quantities or aggregate sizes outside its 31-bit input range.
The [offline tests](../tests/test_minimalloc_run.py) exercise these
translation and validation paths without loading the binding.

# Contributing to ArenaPlan

Run the [native build and tests](README.md#build-and-test) from a clean checkout.
For a local install, run `cmake --install build --config Release --prefix build/install`.

## Repository layout

| Path | Contents |
| --- | --- |
| [src/](src/) | HoldFast kernels and mathematical definitions |
| [proofs/](proofs/) | HoldFast laws and memory planner models |
| [tests/](tests/) | Native regression tests and HoldFast clients |
| [bindings/python/](bindings/python/) | CPython extension for interval placement |
| [include/](include/) | Public C header |
| [generated/](generated/) | C kernels, shared runtime and offline Python checks |
| [tools/](tools/) | Compiler pin, HoldFast build tools and Python launchers |

Make planner changes in `src/`. Include a test for the intended result and
one for a boundary or invalid input. Regenerate the C files when a kernel
changes. CMake compares the source hash against the one in each generated
file and stops when they differ. [The generator](tools/generate.hf) reads
the public HoldFast signatures and span permissions and checks the export
names against [the C header](include/arenaplan.h). The scalar helpers
`Advance` and `Fits` stay available to HoldFast callers only.

## Build a Python distribution

Use 64-bit CPython 3.15 or later and a C11 compiler with Python development
headers. The wheel contains a single compiled extension. The source archive
also includes the HoldFast sources, generated C, proofs and tests.

```sh
uv build --out-dir build/dist
uv run --no-project --isolated --with ./build/dist/arenaplan-*.whl python -I tests/binding.py
```

## Regenerate and verify

Use Linux or WSL, Python 3.15.3, uv 0.14.0, Git and the opam switches in
the [proof workflow](.github/workflows/validate.yml). The Python launchers
check the [HoldFast pin](tools/holdfast-revision) and require a clean
compiler tree under `tools/`. HoldFast prepares its pinned CheriAsm
dependency from a local checkout or fetch it if needed. For offline work,
set `CHERIASM_REPO` to a local Git clone and `CHERIASM_OFFLINE=1`.

```sh
git clone https://github.com/symbiogenesis/HoldFast build/HoldFast
hf=build/HoldFast
git -C "$hf" checkout --detach "$(cat tools/holdfast-revision)"
export OPAMROOT="$(opam var root)"
export VOS_BUILD_ROOT="$HOME/.cache/arenaplan"
run_hf() { uv run --project "$hf/tools" --locked --no-default-groups python -B "$@"; }
run_hf tools/generate.py "$hf" --write
run_hf tools/generate.py "$hf"
cmake -S . -B build/extension -DSKBUILD=ON -DCMAKE_BUILD_TYPE=Release \
  -DPython_EXECUTABLE="$(run_hf -c 'import sys; print(sys.executable)')"
cmake --build build/extension --target arenaplan_python
run_hf tools/proofs.py "$hf" --extension build/extension
```

Use a persistent Linux filesystem for `VOS_BUILD_ROOT`. The generation
check compares source and output hashes against compiler receipts, then
compares all generated files byte for byte. It normalizes word sizes for
64-bit Windows and shares the runtime across the four kernels. Omit
`--write` to check the current files without updating them.

Edit [binding cases](tests/binding.hf) and [release checks](tools/release.hf)
in HoldFast. Regenerate after changing either source or the compiler pin.
The generator uses HoldFast's hosted surface emitter to produce standalone
Python scripts for runners without HoldFast. Neither script goes into the
wheel. The [kernel inventory](tools/kernels.hf), generation and
[proof driver](tools/proofs.hf) use the same emitter at launch. Hosted
code runs with Python semantics and access to the supplied host APIs.
Use trusted sources only.

Proof replay checks the scan, search and credit laws, five planner models,
concrete placement, query and resource cases, and the translated native
entry points. Rocq audits the declarations for assumptions. With
`--extension`, the [integration test](tests/placement.hf) also extracts
[device lifetimes](tests/lifetimes.hf), plans them with the specified
extension and checks the offsets with HoldFast's independent placement
checker. Omit that option to replay the proofs without building the
extension. Manual and tag workflows run all these checks. The proofs
do not cover hosted execution, C compilation or global optimality.

## Publish to PyPI

Set the version in [pyproject.toml](pyproject.toml), replace the first
changelog heading with `## X.Y.Z (YYYY-MM-DD)`, and tag that commit
`vX.Y.Z`. Configure the `pypi` environment and PyPI trusted publisher for
`symbiogenesis/ArenaPlan` and `validate.yml`.

The workflow builds a single source archive and uses it to build the
Linux, Windows and macOS wheels. Each runner tests its installed wheel.
Publishing requires a manual **Validate ArenaPlan** run on the version
tag with **publish** selected. After the native tests and proof replay
pass, the publish job uploads those artifacts. A final job installs
and tests the published Linux wheel.

Code and proofs are Apache-2.0. Documentation is CC BY 4.0. Record the
origin and license of any imported material in [NOTICE](NOTICE).

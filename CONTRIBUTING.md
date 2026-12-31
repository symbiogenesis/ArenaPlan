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
| [generated/](generated/) | Reproducible C output and shared runtime |
| [tools/](tools/) | Compiler pin, regeneration and proof replay |

Make planner changes in `src/`. Include a test for the intended result and
one for a boundary or invalid input. Regenerate the C files when a kernel
changes. CMake compares the source hash against the one in each generated
file and stops when they differ. Keep the public header and the exports in
`tools/generate.py` in sync.

## Build a Python distribution

Use 64-bit CPython 3.15 or later and a C11 compiler with Python development
headers. The wheel contains a single compiled extension. The source archive
also includes the HoldFast sources, generated C, proofs and tests.

```sh
uv build --out-dir build/dist
uv run --no-project --isolated --with ./build/dist/arenaplan-*.whl python -I tests/binding.py
```

## Regenerate and verify

Only compiler and proof work needs a HoldFast checkout. Use Linux or WSL,
uv, Git and the opam switches in the [proof workflow](.github/workflows/validate.yml).
The compiler is Python-hosted. Its tools prepare the pinned CheriAsm
dependency from a local checkout or fetch it if needed. For offline work,
set `CHERIASM_REPO` to a local Git clone and `CHERIASM_OFFLINE=1`.

```sh
git clone https://github.com/symbiogenesis/HoldFast build/HoldFast
hf=build/HoldFast
git -C "$hf" checkout --detach "$(cat tools/holdfast-revision)"
export OPAMROOT="$(opam var root)"
export VOS_BUILD_ROOT="$HOME/.cache/arenaplan"
uv run --project "$hf/tools" --locked --no-dev python -B tools/generate.py "$hf" --write
uv run --project "$hf/tools" --locked --no-dev python -B tools/generate.py "$hf"
uv run --project "$hf/tools" --locked --no-dev python -B tools/proofs.py "$hf"
```

Use a persistent Linux filesystem for `VOS_BUILD_ROOT`. The generation
check compares source and output hashes against compiler receipts, then
compares all generated files byte for byte. It normalizes word sizes for
64-bit Windows and shares the runtime across the four kernels.

Proof replay checks the scan, search and credit laws, five planner models,
concrete placement, query and resource cases, and the translated native
entry points. Rocq audits the declarations for assumptions. These proofs
do not cover the C compiler or establish optimality for every placement.
The manual and tag workflows run both regeneration checks and proof replay.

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

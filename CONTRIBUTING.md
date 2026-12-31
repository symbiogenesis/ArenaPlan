# Contributing to ArenaPlan

## Build the native extension

Use 64-bit CPython 3.15 or newer with development headers and a C11 compiler.
Activate a virtual environment in the checkout, then install in editable
mode so the command line and tests can import the native extension from
the repository root. Repeat the install after changing native sources.

```sh
python -m pip install -e .
python -m arenaplan demo
python -m unittest discover -v
```

Source builds use the checked-in HoldFast lowering. They need no
HoldFast checkout. With the [build backend](pyproject.toml) already
installed, use `python -m pip install --no-index --no-build-isolation -e .`
for an offline build. The installed planner needs no compiler.

Run a focused test while developing, such as
`python -m unittest -v tests.test_core`. Leave one full run for the
integrated change. The Linux process-limit test reports a skip when
`prlimit` is unavailable. Install `jsonschema==4.26.0` for optional
Draft 2020-12 checks. Network downloads and framework builds are
separate from the offline suite.

## Include evidence with a change

* **Planning and replay**. Supply a small reproducer, the expected placement
  or finding and a regression test. Separate the baseline, componentwise
  limits and objective. Compare pruning with independent finite replay.
  Exercise deterministic work limits, timeout or failure and preservation
  of a checked incumbent. Include a malformed claim when changing a format.
* **Adapters**. Record the reviewed upstream revision, license, input
  assumptions and exact conversion of endpoints, alignment and reservations.
  Test an unsupported shape and a corrupt proposal with offline fixtures.
  When an integration is available, include the tool identity, command,
  original layout, checked result and runtime output comparison. Label
  fixture, interface and actual execution results separately.
* **Measurements**. Keep reproducible inputs or extraction steps, hardware,
  tool versions, limits, timing boundaries and raw results. Repeat stochastic
  runs. Report unknown gaps and refusals.
* **Proofs**. State the theorem, assumptions and trusted translations.
  Include a counterexample to a stronger interpretation. Regenerate inputs
  and replay the affected models. Keep generated proof objects in `build/`.

Keep [the source inventory](arenaplan/cli.py) current when adding packaged
files. Update [the changelog](CHANGELOG.md) for user-visible changes and
link the relevant guide to its validation evidence. Keep new code, data
and proofs under Apache-2.0 and documentation under CC BY 4.0. Preserve
third-party notices and describe any imported material in [NOTICE](NOTICE).

## Optional integrations

| Check | Requirements and instructions |
| --- | --- |
| HoldFast models | Run [kernel replay](docs/contracts.md#replay-the-holdfast-models) with the pinned compiler and Rocq 9.3.1. See [placement](docs/placement-proof.md) and [query](docs/query-proof.md) for custom clients. |
| TFLite Micro | `python -m arenaplan demo-tflm --json` requires C++17 and HTTPS access to the [pinned headers](arenaplan/native/interfaces.json). For inference, follow the [Linux model build](docs/models.md). |
| idealloc | Build the [pinned bridge](docs/adapters.md#idealloc) with Rust and Cargo. Pass the reviewed executable digest to the adapter. |
| SuperMalloc | Follow the [OmniMalloc guide](docs/omnimalloc.md#include-supermalloc) to build 1.0.0 for Python 3.15. The retained layouts replay offline. |
| PyPTO and dsa-solver | Follow the [pinned corpus and C++17 build instructions](docs/pypto.md). The driver accepts a reviewed executable digest. |
| MiniMalloc and ExecuTorch | Follow the [MiniMalloc build](docs/minimalloc.md) or the [ExecuTorch CPU export](docs/benchmarks.md#reproduce-the-measurements) on Linux ARM64 with ExecuTorch 1.7.0 and PyTorch 2.16.0 CPU. See [interface pins and supported subsets](docs/adapters.md). |
| LRAT | Follow the [certificate guide](docs/certificates.md) with Linux `prlimit`, CaDiCaL and a compatible `lrat_isa` checker. Keep the proof, query and receipt together. |

The validation workflow builds one source archive. Its Linux, Windows
and macOS jobs build platform wheels from that archive, run the offline
suite and exercise clean installs of both formats on each Python version
listed in the package classifiers. Add a classifier
when adding a supported minor. The native integration and Rocq jobs
show as skipped on ordinary pushes and pull requests. Run **Validate
ArenaPlan** manually to include them, or use a version tag. These jobs
need network access. A failed tool installation or failed replay fails
the enabled job.

## Check a release

With uv 0.14.0 on PATH, run the following in a clean checkout. Add
`--offline` when uv has cached the build dependencies.

```sh
python scripts/check_release.py --build
```

The [release check](scripts/check_release.py) inspects both `dist/` archives
against this checkout, including licenses, notices, native sources and
proofs. It prints their SHA-256 hashes, then installs each archive into
its own temporary environment. From outside the checkout it exercises
the console command, the 28 to 16 MiB demo and the 9 to 7 byte pipeline,
then replays the saved optimum with `python -m arenaplan`.

## Publish a release

Configure the [GitHub deployment environment](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)
named `pypi` for version tags. On PyPI, register a
[trusted publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
for `arenaplan` with owner `symbiogenesis`, repository `ArenaPlan`, workflow
`validate.yml` and environment `pypi`.

1. Match the project version to the first changelog heading, written as
   `## X.Y.Z (YYYY-MM-DD)`. Push the `vX.Y.Z` tag to run validation.
   Tag pushes alone never publish.
2. Once approved, run **Validate ArenaPlan** on that tag with **publish**
   enabled. The [workflow](.github/workflows/validate.yml) collects the
   tested source archive and platform wheels, including audited manylinux
   wheels. It runs all platform, native and proof checks. The
   upload job waits for those checks and any environment review. Only this
   job can request a publishing identity. It downloads the tested artifact
   by ID and publishes without a checkout or rebuild.
3. Keep the tag, run link, `distributions` artifact and hashes together.
   The final job checks every file hash on PyPI, installs the exact
   version with the reviewed wheel hashes and repeats the examples. To repeat
   this step locally, download the artifact into `dist/` in a clean checkout
   of the tag and run `python scripts/check_release.py --published`.

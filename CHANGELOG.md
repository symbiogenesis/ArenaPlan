# ArenaPlan changelog

## Unreleased

* The planner is now a HoldFast library with a [C interface](include/arenaplan.h).
  The interval API accepts one pool and one half-open lifetime per buffer.
  Subset packing and finite-domain search have separate low-level entry points.
* The old Python solver, JSON command line, certificate generators, viewer,
  comparison tools and framework adapters have been retired. Existing clients
  need to migrate to the [batch API](README.md#plan-a-batch).
* The PyPI package now exposes [`arenaplan.place`](README.md#python-binding)
  through a single compiled extension with no Python planner.
* HoldFast test cases and proof replay are independent of the former solver.
* HoldFast now drives code generation, proof replay, wheel tests and
  release validation. A new integration test checks buffer reuse after
  a cancelled transfer releases its memory.

## 0.1.0 (2026-12-22)

* The initial Python release included the library, CLI, placement and
  optimization checks, optional adapters and layout viewer. See the
  [0.1.0 sources](https://github.com/symbiogenesis/ArenaPlan/tree/v0.1.0)
  for the original documentation.

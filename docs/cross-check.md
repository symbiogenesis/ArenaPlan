# Placement cross-checks

The [shared cases](../examples/cross-check/shared.json) pair each instance
with named accepted and rejected placement arrays. The
[driver](../scripts/cross_check.py) also generates device cases from
[the service contract](contracts.md#observe-a-delayed-completion) with
one worker. It uses the normal path's acquire-to-barrier intervals and
keeps every extracted all-path conflict. Delaying completion until after
the second acquisition makes reuse invalid even after lexical release.

## Reproduce

Run `python -m scripts.cross_check` from the source root for the Python
decisions alone. Optional implementations are marked `skipped`. The
[offline tests](../tests/test_cross_check.py) also check translation of
half-open times and explicit conflicts, pin refusal, and disagreement reports.

For the full comparison, prepare a trusted sibling HoldFast checkout with
[its native prerequisites](https://github.com/symbiogenesis/HoldFast/blob/a7cd49ece2734487e173a14385176514de86bf53/tools/README.md#native-tooling),
the pinned parser and Rocq switches, C11 and C++17 compilers, and a
TFLite Micro tree containing the license and two headers named in
[the pin manifest](../arenaplan/native/interfaces.json). The driver
checks their digests before compiling. From Linux or WSL with HoldFast's
locked dependencies already cached, run

```sh
uv run --offline --isolated --no-dev --frozen --project ../HoldFast/tools \
  python3 -B -m scripts.cross_check --holdfast ../HoldFast --replay \
  --tflm /path/to/tflite-micro > cross-check.json
```

For the [expanded comparison](#holdfast-expansion-fixtures), add
`--require-expanded` and set `HOLDFAST_NO_CACHE=1` for fresh kernel replay.
This option requires a HoldFast checkout advertising `EXPANDED_PLACEMENT`,
checks both copies of the fixtures byte for byte and fails if a case
would be skipped. Without the option, the driver detects the checkout's
capability and reports unsupported shapes separately.

Inspect the exit code and the report together. Differences from expected
decisions or failures to consume accepted HoldFast layouts produce exit
code 1 and include the full instance and placement under `disagreements`
for regression replay. An unavailable requested tool or build failure
stops the run. Unsupported shapes are identified before invoking a checker.

## Recorded comparison

On 2026-12-22 in WSL on ARM64, Python 3.15.3 and GCC/G++ 15.2.0 ran the
comparison at HoldFast revision `b15737dd86dd8705ce953c5b1d10ac77550c152f`
and TFLite Micro revision `4eaa491c1c8dedd9a3baf421968afd0d5b82f6aa`.
HoldFast's `Checker.replay()` succeeded under its normal proof cache
policy and again with the cache disabled. The original checker covered
14 decisions. The local HoldFast integration at
`62731afea0e5094378d2e0432dd896bb4e7f14b2` added the last seven.
The [expanded run](../examples/cross-check/report.json) used the same
TFLite Micro revision and fresh Rocq replay. ArenaPlan and HoldFast both
accepted 10 placements and rejected 11. All supported native decisions
agreed.

| Case group | Python accepted / rejected | HoldFast accepted / rejected | TFLite Micro accepted / rejected | HoldFast C layouts consumed |
| --- | --- | --- | --- | ---: |
| Adjacent, negative, misaligned and overrun offsets | 1 / 3 | 1 / 3 | 1 / 3 | 1 |
| Extended endpoint | 1 / 1 | 1 / 1 | 1 / 1 | 1 |
| Explicit conflict | 1 / 1 | 1 / 1 | 1 / 1 | 1 |
| View displacement and live view | 1 / 2 | 1 / 2 | unsupported | 1 |
| Drained and late device work | 2 / 1 | 2 / 1 | 2 / 1 | 2 |
| Expanded inputs | 4 / 3 | 4 / 3 | unsupported | 0 |

The [HoldFast probe](../tests/holdfast/consumer.hf) exercises the generated
consumer only after HoldFast accepts a layout. It checks byte positions,
read/write access, bounds, stale tickets, duplicate release and refusal at the exclusive
endpoint. The [C++ probe](../scripts/cross_check_tflm.cpp) instantiates
ArenaPlan's `CheckedOfflinePlanner` against the pinned MicroMemoryPlanner
interface. The driver converts end ticks to inclusive last uses, limits
the reported height to capacity, and uses preserve-all mode only for a
complete explicit conflict graph. It declines aliases, partial conflict
graphs, fixed offsets and nonuniform alignments. The probes exercise host
consumers. They do not establish actual device completion, a model's
runtime output, or verification of the translation code.

## HoldFast expansion fixtures

[Seven additional cases](../examples/cross-check/expanded.json) cover
two pools, boundary contact with reserved bytes, and reuse in a gap
between two intervals. Each group contains an `instance` object and two
maps from case names to ordinary placement arrays, `accepted` and
`rejected`. HoldFast's local copy is `examples/arena_placement_expanded.json`.
These synthetic fixtures use Apache-2.0.

The local HoldFast checkout includes checker and proof commit `fc54ba0d`
and fixture commit `7c3ee7c3`. They have not been pushed to HoldFast.
The original public pin above reports all seven as unsupported. The
expanded checker accepts 1–64 pools and 1–64 positive-sized buffers,
with at least one lifetime per buffer. It allows up to 64 lifetime
intervals and 64 reserved spans in total, counted before merging.

HoldFast's `tools/rocq/arena_placement.v` checks the translated predicates
for valid reservations, exclusion of reserved bytes and comparisons of
every pair of lifetimes across pools. Decoding, iteration and execution of
those predicates remain trusted. Both the generated C consumer and the
TFLite Micro probe still require one unreserved pool and one interval per
buffer. The driver never issues a truncated layout to either consumer.

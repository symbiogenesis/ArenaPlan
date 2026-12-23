# JSON formats and migration

ArenaPlan uses JSON Schema Draft 2020-12. Each schema has a versioned
`$id` and local references so validators can run offline.

| Format | Current version | How to identify it |
| --- | --- | --- |
| [Instance](../schemas/instance.schema.json) | 1 | Object with `name`, `pools` and `buffers` |
| [Placement](../schemas/placement.schema.json) | 1 | Array of `id`, `pool` and `offset` rows |
| [Planning result](../schemas/evidence.schema.json) | 2 | Object with `placement` and `evidence`, where `evidence.claim_version` is `arenaplan-claim-v2` |

Existing instance and placement files need no changes. Keep the version
in the schema identifier for those two formats. Additional fields are
refused in input objects and placement rows, including a version property.
The result schema covers core planner output, including unknown outcomes.
It allows extra diagnostic fields such as candidate histories and source
hashes. CLI error messages, native certificates, contract reports and the
output of the `verify` command use separate envelopes.

## What the checker adds

Use [the input rules](planning.md#input-format) and
`parse_instance` to resolve IDs, check interval endpoints and enforce view
constraints. Run `check_placement` against that instance to check coverage
and legality. Preserve integer precision through 2⁶³ − 1. JSON Schema
accepts the mathematical integer `1.0`. ArenaPlan requires the JSON integer
token `1` for quantities and rejects `1.0`, `1e0` and `true`. Use the CLI
or a decoder that rejects duplicate object keys.

Only `verify_evidence` checks a result against a specific instance. It
recomputes the digest, pool heights and objective limits and independently
checks exact claims. No check authenticates the producer. Use the
**outer** `evidence.objective.mode` to interpret a checked claim.

| Mode | Pool limits | Baseline fields |
| --- | --- | --- |
| `baseline` | Heights of the rechecked baseline | Requires `baseline_placement`, `baseline_pool_heights` and `non_regression` together |
| `total-only` | Full capacities | Same three fields, with an explicit waiver of per-pool protection. A pool can grow only if the sum strictly decreases |
| `global` | Every pool's full capacity | Forbidden |
| `limited` | One explicit integer ceiling per pool within capacity | Forbidden |

A checked infeasibility report has null placement and heights. A checked
feasible or optimal report has a placement array and exactly one height
per declared pool. An optional `certification` records a separate attempt
under the same numeric limits. A cutoff can leave the outer placement
checked feasible while the exact claim stays unknown.

The `independent-demand-lower-bound` method carries the buffer IDs,
tick (or null for a clique), reserved byte count and bound for each
witness. A null pool means the witness bounds the total.
`independent-demand-overflow` carries exactly one such witness for
infeasibility. Its bound must strictly exceed the corresponding ceiling.
The checker validates the supplied witnesses directly. See the
[proof rules](planning.md#certification-and-replay). The current checker
still replays earlier Cartesian claims using their original method.
Older v2 readers may refuse the demand methods or the `total-only` mode.

## Replay an older result

The reader accepts legacy `portable-memory-checker-v1` evidence without
`claim_version` or `objective.mode` under the same placement model. Old
`plan` and successful `solve` reports used a retained baseline. Replay
requires all three baseline fields when those fields or the legacy
planner's search markers are present. Standalone reports use `global`
when the stored limits equal capacities and `limited` otherwise. Replay
preserves those limits even if a current solver would search more widely.
Other checker, claim or model versions return `unsupported`. Malformed
reports or replay cutoffs cannot establish a checked optimum.

Keep the original report for provenance. To produce a v2 result from a
successful replay, save the original placement alongside the new receipt.
This deliberately leaves out the old search history.

```python
import json
from pathlib import Path
import arenaplan as ap
from arenaplan.cli import read_json

instance = ap.parse_instance(read_json(Path("instance.json"), {}))
old = read_json(Path("old-result.json"), {})
receipt = ap.verify_evidence(instance, old)
if receipt["status"] not in {"checked feasible", "checked optimal", "checked infeasible"}:
    raise ValueError(receipt)
new = {"placement": old["placement"], "evidence": receipt}
Path("result-v2.json").write_text(json.dumps(new, indent=2), encoding="utf-8")
```

Run `python -m unittest tests.test_schemas` to check identifiers and the
migration path. With the optional `jsonschema` package installed, the same
command also checks the schemas and exercises accepted and rejected
documents with a Draft 2020-12 validator.

# Contracts and resource budgets

An interval should end when the next user can safely overwrite the bytes.
That can be much later than the point where a local variable goes out of scope.
ArenaPlan can derive conflicts by exploring bounded sequences of events you
provide.

## Observe a delayed completion

```python
from arenaplan import check_placement, parse_instance
from arenaplan.contracts import demo_contract, extract_contract
from arenaplan.resources import demo_resources

layout = demo_resources()["placement"]
for late in (False, True):
    report = extract_contract(demo_contract(late_completion=late))
    instance = parse_instance(report["instance"])
    print(late, check_placement(instance, layout))
```

The ordinary contract allows the two phases of each worker to share
storage. In the late variant, the second phase starts before the first
device operation finishes. The same layout now fails with overlap findings.

Use `python -m arenaplan contracts --json` for a complete extraction report
or pass `--contract FILE` to analyze your own. The report's `instance` field
is valid input to `parse_instance`. `evidence.local_conflict_witnesses`
records where the simultaneous uses occurred.

## Model a bounded request

Start with the [example constructor](../arenaplan/contracts.py) and edit
its returned data. `slots` is the maximum number of simultaneous requests.
Each slot gets distinct buffer identities. All pairs across slots conflict.
Within a slot the extractor unions conflicts over all declared branches
and bounded repetitions. Expansion limits fail the extraction before a
partial graph can be returned.

An `acquire` opens a lease. `retain` and `drop` track additional holders.
Device submission and completion events use matching tokens. A typical
release sequence is `release`, `revoke`, `complete` for any remaining device
work, `sweep`, `scrub` and `barrier`. The barrier closes the lease. Every
normal, exception, cancellation or timeout path must drain its leases
before the terminal `finish` event.

## Check physical backing and deadlines

```sh
python -m arenaplan resources --json
python -m arenaplan resource-proof --json
```

With no file, both commands use `demo_resources()`. The four workers
need 16 MiB of scratch and 64 bytes of overhead. Each release can take up
to 11 synthetic ticks. The Python helper still accepts `compact=True`
for small fixtures.

The `resource-proof` action emits `holdfast_source` for replay and retains
`rocq_source` for consumers of the original format. Both come from one
fresh analysis and carry the input and report hashes. The library exposes
`arenaplan.resources.emit_holdfast_certificate(raw)` and keeps
`emit_resource_certificate(raw)` for the original format. A refused
contract yields neither certificate. Generation alone leaves kernel
checking to the [replay step](#replay-the-holdfast-models).

Pass a JSON file with `--resource-budget FILE` to either command.
[demo_resources](../arenaplan/resources.py) gives the complete input shape.
It combines a contract and placement with per-pool `reserved_bytes` and
`overhead_bytes`, a `time_unit`, `step_bounds` for each operation, and a
`reuse_deadline`. The checker counts occupied bytes across simultaneous
slots and checks the positioned span plus overhead. Elapsed time includes
the release request through the end of the reuse barrier. The caller
supplies time bounds that already account for scheduling and device delays.

## Rocq models

[HoldFast credit operations](../arenaplan/holdfast/credit.hf) compute
the minimum incoming balance, the result of a forward step, deadline
acceptance and both budget findings. [Their laws](../arenaplan/proofs/Credit.hf)
include an exact single-step criterion. Given a required balance for the
remaining trace, meeting the computed entry requirement is equivalent
to successfully completing this step with at least that balance left.
The [HoldFast replay](search.md#first-fit-proof) checks these properties
over arbitrary naturals. The separate trace model below covers sequences
of events. Its correspondence to the host loops remains open.

[MemoryPlannerContracts.hf](../arenaplan/proofs/MemoryPlannerContracts.hf)
models separation, reuse barriers and candidate selection.
[The placement decision](placement-proof.md) covers every constraint of
the normalized model and can replay individual Python checks.
[MemoryPlannerResources.hf](../arenaplan/proofs/MemoryPlannerResources.hf)
models credit and duration bounds with Rocq's binary natural numbers
(`N`). The generated source checks each trace's minimum credit and final
balance, the sum of slot credits and overhead, the positioned span plus
overhead and each release-to-reuse deadline. Amounts retain their original
units. Regenerate older unary proof files from the same resource input
before using this model. The JSON resource contract is unchanged.
[MemoryPlannerCertificates.hf](../arenaplan/proofs/MemoryPlannerCertificates.hf)
relates finite constrained selections to Boolean formulas. The separate
[query check](query-proof.md) validates concrete small DIMACS queries.
Native LRAT replay uses an external checker. The requirement IDs in
source comments refer to the [FreeHold register](https://github.com/symbiogenesis/FreeHold/blob/056e221f458b884ddd6fc1cedc7c46444468a9bf/docs/requirements-register.md)
at extraction. FreeHold keeps its original three Rocq inputs separately.

### Replay the HoldFast models

Use Linux or WSL with Python 3.15.3, uv 0.14.0 and the two opam switches
from the pinned HoldFast checkout. Follow its `tools/README.md` to install
`tools/opam/menhir.lock` and `tools/opam/rocq.lock`. The first parser
build also requires the pinned Menhir source. Set `HF` to a clean
checkout at the exact [compiler revision](../scripts/holdfast-revision).
From the ArenaPlan root, run the following in a POSIX shell.

```sh
export VOS_BUILD_ROOT="$HOME/build"
uv run --project "$HF/tools" --locked --no-dev python scripts/check_holdfast.py --holdfast-root "$HF" --models
```

The [model check](../scripts/check_holdfast.py) verifies the revision and
compiler checkout before and after replay. HoldFast elaborates the five
models and generated placement, query and resource clients from surface
syntax. Each of the two built-in resource clients must contain one theorem
per pool, meter and release in report order. Rocq 9.3.1 checks the proof
terms and the compatibility client. The check audits every theorem in
both clients for assumptions and verifies the units independently with
rocqchk. The trusted boundary includes HoldFast elaboration, the
mathematical library mapping and translation of input data. Passing this check also requires an example
with a completion bound of 4,000,000,000 ticks and a reuse deadline of
4,000,000,007 ticks. The full `--qualify` path runs this replay too.

To check a generated HoldFast resource client alongside these cases,
run these commands from the same shell. Supply `--resource-budget FILE`
to `resource-proof` to replay a different input. The extra client check
audits its supplied theorems without reconstructing the original report.

```sh
client=$(mktemp)
python -m arenaplan resource-proof --json |
  python -c 'import json, sys; sys.stdout.write(json.load(sys.stdin)["holdfast_source"])' > "$client"
uv run --project "$HF/tools" --locked --no-dev python scripts/check_holdfast.py \
  --holdfast-root "$HF" --models --resource-client "$client"
rm "$client"
```

The example reaches its deadline exactly. Increasing `complete` by one
tick or reducing `reserved_bytes["scratch"]` by one byte causes the
[Python checker](../tests/test_resources.py) to refuse proof generation.
The HoldFast model separately proves that 4,194,303 bytes cannot pay a
4 MiB request and that a one-tick overrun violates the deadline.

The emitted examples check concrete arithmetic. The theorems rely on the
mathematical models. They leave the Python implementation, completeness of
the contract, actual device behavior and target timing as separate obligations.

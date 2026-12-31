# Replay a placement decision in Rocq

[MemoryPlannerPlacement.hf](../arenaplan/proofs/MemoryPlannerPlacement.hf)
defines `legal` on [parsed instances](planning.md#input-format) and typed
placement rows. It constructs a terminating decision procedure and proves
`check_iff_legal` and `reject_iff_illegal` for every such input. The
construction decides finite quantifiers directly. No search heuristic,
candidate score or SAT result enters the proof.

A layout is legal when all of these conditions hold.

* Each buffer has exactly one row and every row names a buffer.
* Each row uses an allowed pool, obeys fixed choices and alignment, fits
  capacity and misses every reservation. A zero-byte row has an address
  and its extent is empty.
* Each direct alias uses its root's pool and its root's offset plus the
  declared displacement. A root and its views form one backing group.
* Distinct groups sharing a pool must use disjoint bytes for every buffer
  pair connected by an explicit conflict or intersecting lifetime intervals.
  Time and byte ranges are half-open. Equality at an endpoint is safe.

## Check a concrete Python decision

Use the [HoldFast replay environment](contracts.md#replay-the-holdfast-models).
The model check includes the shared cases automatically. To add a layout,
run the following from the project root.

```sh
mkdir -p build/proofs
python -m scripts.placement_proof examples/instance.json examples/baseline.json > build/proofs/Layout.hf
uv run --project "$HF/tools" --locked --no-dev python scripts/check_holdfast.py \
  --holdfast-root "$HF" --models --placement-client build/proofs/Layout.hf
```

[The generator](../scripts/placement_proof.py) calls the shipped
`check_placement` and emits a HoldFast theorem asserting legality if it
accepted and illegality if it rejected. Rocq computes the decision on
the translated values. A disagreement makes compilation fail. The
[shared cases](../tests/test_placement_proof.py) include nontrivial
alignment, missing and duplicate rows, zero-size addresses inside a
reservation, aliases, multiple pools, late completion and conflict edges.

The general theorem applies to the translated HoldFast procedure. Each compiled case
establishes agreement for those particular typed inputs. The Python
implementation has no general refinement proof. Trusted steps include
JSON decoding, rejection of malformed fields, normalized range and alias
validation in `parse_instance`, and faithful translation. The generator
interns identifiers by string equality, preserving unknown names and
duplicates, and emits binary naturals for amounts. Instance names and
assumptions affect metadata only. The proof concerns feasibility under
the given constraints. Actual lifetimes and target behavior still require
their own evidence.

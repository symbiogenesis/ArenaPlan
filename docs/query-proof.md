# Check a concrete SAT query

The [one-hot theorem](../arenaplan/proofs/MemoryPlannerCertificates.v)
relates finite choices to Boolean constraints. A separate executable
[query validator](../arenaplan/proofs/MemoryPlannerQuery.v) checks a
particular numbered formula against a normalized placement problem and
the exact DIMACS bytes. It can catch a missing domain value or clause
even when the native solver and LRAT checker both work correctly.

## Reproduce the one-byte case

The [instance](../examples/query.json) has a one-byte buffer and a
two-byte pool. The [layout](../examples/query-placement.json) costs
one byte. A query for a strictly better layout has inclusive bound zero.
The corresponding three-variable, five-clause DIMACS file has SHA-256
`cb6695fa90301ed582b41d1d2352799cecd6999040a6dcebf256df8ceef45088`.

From the repository root with Rocq 9.3.0 and Stdlib 9.2.0, run the
following in a POSIX shell.

```sh
mkdir -p build/proofs
cp arenaplan/proofs/MemoryPlannerPlacement.v arenaplan/proofs/MemoryPlannerQuery.v build/proofs/
python -m scripts.query_proof examples/query.json --objective-bound 0 > build/proofs/Query.v
python -m tests.test_query_proof > build/proofs/Queries.v
cd build/proofs
rocq compile MemoryPlannerPlacement.v
rocq compile MemoryPlannerQuery.v
rocq compile Query.v
rocq compile Queries.v
```

Pass `--dimacs PATH` to [the generator](../scripts/query_proof.py) to
compare a saved native solver input byte for byte. Use the same instance,
inclusive objective bound and `--pool-limits FILE` (a JSON object) as
the [certificate run](certificates.md). Omitting the bound requests
feasibility. A bound of −1 excludes even a zero-byte layout.
On manual and tagged CI runs, the LRAT job checks the digest on both
production and replay and supplies the replayed file to the Rocq job.
To use that file locally, add `--dimacs build/verified.cnf` to the
`python -m tests.test_query_proof` command above.

## What compilation establishes

* `layouts_cover` proves that every legal placement in input buffer order
  occurs in the independently constructed domain. Every pool and every
  offset through its physical capacity are considered, including zero-size
  endpoints. [Placement legality](placement-proof.md) filters that product.
* The validator recomputes per-pool heights from reserved endpoints and
  occupied positive-size extents, checks each pool limit and bounds their
  sum. It enumerates all Boolean valuations of the declared variables.
* `verify_sound` proves both directions. Every satisfying assignment
  decodes to a legal bounded layout. Every legal bounded layout has a
  satisfying assignment that decodes back to it. The theorem also checks
  literal ranges and equality with the canonical ASCII serialization,
  including spaces, empty clauses and line endings.
* `refutation_excludes_permitted` transfers unsatisfiability to absence
  of a permitted layout. The external LRAT checker supplies that premise.

The [concrete checks](../tests/test_query_proof.py) include SAT and UNSAT
queries, alias offsets, conflicts, reservations, zero extents and empty
domains. They reject changed bytes, an altered objective and a deleted
clause even after serializing the altered formula again.

This proof validates each compiled query. It gives no blanket theorem
about all outputs of the Python encoder. The generator accepts the
one-hot representation and declines [binary queries](certificates.md#how-large-queries-fit)
before translating any address choices. It limits the product
of assignment count and unfiltered layout count to 16,384 and permits
up to 16 buffers. Larger queries remain outside this exhaustive replay.
The trusted boundary includes the [placement translation](placement-proof.md),
faithful translation of query parameters and input bytes, the native
DIMACS parser, the LRAT checker, its build and file handling. Rocq does
not execute LRAT. Retain the original query and proof for external replay.

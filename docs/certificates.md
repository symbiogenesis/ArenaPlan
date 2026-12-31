# Optional LRAT certificates

The [certificate API](../arenaplan/certificates.py) checks a claim about
the **sum of pool extents** for a [fixed instance](planning.md#input-format).
Supply a feasible layout of cost `H` to ask whether a layout costing at most
`H - 1` exists. Supply `None` to ask whether any layout fits. An LRAT proof
of unsatisfiability can establish optimality in the first case and
infeasibility in the second.

## Inspect a query in Python

The encoder runs with the standard library. Try the
[pipeline](../examples/instance.json) from a checkout.

```python
import json
from pathlib import Path

import arenaplan as ap
from arenaplan import certificates as cert

instance = ap.parse_instance(json.loads(Path("examples/instance.json").read_bytes()))
baseline = json.loads(Path("examples/baseline.json").read_bytes())
layout = ap.plan(instance, baseline, candidates=[ap.TwoStackCandidate(max_objects=3)])["placement"]
cost = sum(ap.pool_heights(instance, layout).values())
assert cost == 7
query = cert.encode(instance, objective_bound=cost - 1)
print(query.dimacs())
```

Each buffer must select exactly one legal pool and offset. Clauses exclude
overlapping live buffers, inconsistent aliases and pool heights that cannot
cover the chosen extents. Reserved bytes and alignment holes count toward
the height. Zero-size objects retain their legal addresses and add no
extent. Pass `pool_limits` with an entry for every pool to restrict the
claim to smaller extents. The default uses the physical capacities.

`assignment_for_placement` converts a feasible layout within the query
bounds to a satisfying assignment. `decode_assignment` checks a complete
assignment and validates its layout against the original constraints.
`Limits` bounds domain size, variables, clauses, encoding work and proof
bytes. If complete encoding exceeds a budget, `encode` raises
`EncodingLimit` and returns no partial formula.

## How large queries fit

The API, CLI and proof replay select the same encoding from the input
and pool limits. A conservative count of at most 64 one-hot variables
keeps the original address and pool-height vector format. The count
includes all candidate addresses before reservation filtering and, for
an objective query, an upper bound on the number of height vectors.

Above that threshold the [binary encoder](../arenaplan/_bitcnf.py)
generates a Boolean circuit in CNF. Each buffer selects exactly one
allowed pool. Its address is fixed or an unsigned integer multiplied
by the required alignment. The formula compares full-width endpoints
against the selected pool limit, reservations and conflicting buffers.
Aliases must select the root's pool and match its displaced address.

With an objective bound, first subtract the other pools' reserved
extents from the budget available to each pool. If the resulting
ceilings still allow too large a sum, use one binary height per pool
and constrain their sum with carry-preserving addition. Any satisfying
assignment covers all positive extents, including the reservations.
Conversely every qualifying placement provides legal addresses and can
set those heights to its measured extents. Evaluating the gates in order
supplies all remaining SAT variables.

`Encoding.version` identifies the representation. For binary queries,
`groups` holds the pool selectors in each buffer's allowed-pool order.
`buffer_choices` and `height_vectors` are empty. Use
`assignment_for_placement` and `decode_assignment` with either format.
`max_domain_values` bounds explicitly enumerated domains, which in
the binary format are the pool alternatives. The variable, clause
and work limits continue to bound circuit construction. Keep the
original software with old receipts because replay checks source hashes.

Run `python -m benchmarks.certificates` for the
[mixed two-pool cases](../benchmarks/portfolio.py). At the default
encoding limits all 200 inputs produced formulas for feasibility,
the attained cost and one byte below the attained cost. All 400
feasible witnesses round-tripped through the CNF and placement checker.
The largest feasibility query used 9,367 variables and 48,204 clauses.
The [probe](../benchmarks/certificates.py) reports construction sizes
and skips native solving. A successfully encoded smaller-cost query
alone leaves optimality open.

## Produce and replay a refutation

On Linux, install `prlimit` and supply your own CaDiCaL executable with
binary LRAT support and a compatible `lrat_isa` checker. ArenaPlan includes
an [I/O wrapper](../arenaplan/native/certificates/checker_main.cpp) for the
checker's exported LLVM code. For a checkout of
[lrat_isa](https://github.com/lammich/lrat_isa/tree/99b832b501f473f7890f20b99755b5ace86eae48/code),
set `LRAT_CODE` to its `code` directory and compile from the ArenaPlan root.

```sh
clang++ -std=c++20 -O2 -I "$LRAT_CODE" arenaplan/native/certificates/checker_main.cpp \
    "$LRAT_CODE/lib_isabelle_llvm.cpp" "$LRAT_CODE/lrat_isa_export.ll" -o lrat_isa
```

Continue the Python example with the executable paths for your build.
Use a dedicated output directory. Each run saves its own formula, proof
and logs. A successful refutation also saves `receipt.json`.

```python
backend = cert.Backend.from_executables(
    Path("certificate-runs"), checker=Path("./lrat_isa"), producer=Path("./cadical")
)
report = cert.certify(instance, layout, backend)
print(report["evidence"]["status"])
if report["evidence"]["certificate_status"] == "checked LRAT refutation":
    repeated = cert.replay(instance, report, backend)
    assert repeated["evidence"]["status"] == "checked optimal"
```

To check an existing binary proof, omit `producer` and pass
`certificate_path=Path("proof.lrat")` to `certify`. The checker takes the
DIMACS and proof paths in that order. Acceptance requires exit code zero
and exactly one line of output, `s VERIFIED UNSAT`. A producer's UNSAT
answer alone leaves the claim unknown. For a SAT answer, the adapter
checks the assignment and returns a valid witness in `counterexample`.
The supplied feasible layout stays in `placement` even if a smaller
witness exists, native work fails or a limit expires. With no initial
layout, a valid SAT witness becomes the returned placement.

Keep the report and proof together. Replay checks the instance, layout,
objective, source and tool identities, regenerates the formula and runs
the checker again. The proof must be a regular file under the configured
output directory. Supply `limits` and `timeout` to bound replay independently
of the recorded budgets. A malformed or changed receipt can raise
`CertificateError`. Inspect the returned status after every run.

## Use saved inputs from the CLI

On Linux with `prlimit`, set `CADICAL` and `CHECKER` to the trusted
executable paths. The first command below needs no native tools. The
[optional idealloc example](adapters.md#idealloc) can also produce
`result.json`.

```sh
python -m arenaplan solve --instance examples/instance.json --auto --json > result.json
python -m arenaplan certify-lrat --instance examples/instance.json --candidate result.json \
  --native-output build/lrat --cadical "$CADICAL" --lrat-checker "$CHECKER" \
  --native-timeout 15 --conflict-budget 10000 --json > proof.json
python -m arenaplan replay-lrat --instance examples/instance.json --evidence proof.json \
  --native-output build/lrat --cadical "$CADICAL" --lrat-checker "$CHECKER" \
  --native-timeout 15 --json
```

Replace `examples/instance.json` in all three commands with
[`examples/bit-query.json`](../examples/bit-query.json) to check the
binary encoding. The two pools have 10,000 bytes each. A 21-byte
layout includes a displaced view and a zero-size object at offset
7,000. The LRAT proof rules out total heights through 20 bytes.

`--candidate` accepts a placement array or reads just the placement of
a saved plan. The native query defaults to full capacities. Pass
`--pool-limits FILE` with an explicit JSON limit map to reproduce smaller
ceilings. The LRAT receipt checks that numerical objective. Use the core
`verify` command for the original baseline non-regression claim.
Omit `--candidate` to test infeasibility. Use `--proof FILE` in place of
`--cadical` to supply an existing proof. Replay takes the same executable
paths for identity checking and runs only the checker. Keep the native
workspace and the complete report. Never choose tools from an untrusted
report.

Both commands accept `--max-domain-values`, `--max-variables`,
`--max-clauses`, `--max-work`, `--max-certificate-bytes` and
`--native-timeout`. See `python -m arenaplan --help` for defaults.
`--conflict-budget` applies only to production. Exit 0 requires a checked
refutation. Exit 1 can still return a checked witness or SAT
counterexample. Invalid options, unreadable required inputs and malformed
replay receipts return 2.

## Native verification record

On ARM64 Linux under WSL, CaDiCaL
`6b3d70b9ce00ecbce3f829bab76d185f0e92618c` produced binary proofs.
ArenaPlan's wrapper with `lrat_isa` at
`99b832b501f473f7890f20b99755b5ace86eae48` accepted all three proofs and
their regenerated queries on replay. The pipeline used the checked
7-byte candidate selected with greedy, two-stack, idealloc and exact
search enabled. The [one-byte case](query-proof.md) also used the exact
native DIMACS bytes for the Rocq replay.

| Instance | Inclusive query bound | Variables / clauses | DIMACS SHA-256 | Proof SHA-256 |
| --- | ---: | ---: | --- | --- |
| [Pipeline](../examples/instance.json) | 6 | 27 / 234 | `7ff5605ab1ffe6276b36c9279e9eb63cf3173091a14bd11ffafd248a83d806e8` | `7d222acc3ce590f600066d4e4f45dd4a3fd8ed9ada1f1a52461e098f7b39243a` |
| [One byte](../examples/query.json) | 0 | 3 / 5 | `cb6695fa90301ed582b41d1d2352799cecd6999040a6dcebf256df8ceef45088` | `6380295e93e83ccbee7f7e57671644f6e029b9de45ab9cef774d9d1c3e808a9e` |
| [Two pools](../examples/bit-query.json) | 20 | 231 / 952 | `4c3536ef8ae630566e3e166cb651ecc3a8f6d376dc16065cd09ee3bcc76130db` | `bde9a823f32316c3c7ce2e5fe8171a340ed721a2ee5781305a6d1045f4b7dc09` |

## What the check covers

The caller selects and trusts the native checker. Recorded hashes identify
the binaries used. They cannot establish that a binary correctly implements
the LRAT rules. Run only tools you trust to execute on the host. The default
runner limits CPU time, elapsed time, address space and file size with
`prlimit` and a subprocess timeout. It provides no isolation from the host.

The [HoldFast model](../arenaplan/proofs/MemoryPlannerCertificates.hf) covers the
one-hot choice constraints. A [second validator](query-proof.md) checks
small concrete one-hot formulas against the placement model and exact DIMACS
serialization. The [binary tests](../tests/test_bitcnf.py) independently
enumerate SAT assignments and legal layouts for small inputs. The binary
translation, native build, file handling, LRAT checker and larger queries
remain separate trust obligations.
As with any plan, callers must justify the lifetimes and other supplied
constraints. The [core finite replay](planning.md#selection-and-evidence)
uses Python enumeration and needs no external tools.

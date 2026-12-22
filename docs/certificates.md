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

## What the check covers

The caller selects and trusts the native checker. Recorded hashes identify
the binaries used. They cannot establish that a binary correctly implements
the LRAT rules. Run only tools you trust to execute on the host. The default
runner limits CPU time, elapsed time, address space and file size with
`prlimit` and a subprocess timeout. It provides no isolation from the host.

The [Rocq model](../arenaplan/proofs/MemoryPlannerCertificates.v) covers the
finite choice constraints. The Python domain construction, DIMACS emission,
native build, I/O and individual proof files remain outside that theorem.
As with any plan, callers must justify the lifetimes and other supplied
constraints. The [core finite replay](planning.md#selection-and-evidence)
uses Python enumeration and needs no external tools.

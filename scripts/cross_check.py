# SPDX-License-Identifier: Apache-2.0
"""Compare placement decisions on the checked-in corpus. See docs/cross-check.md."""

import argparse
import hashlib
import json
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from arenaplan import Placement, check_placement, contracts, parse_instance

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "arenaplan/native"
CASES = ROOT / "examples/cross-check"


@dataclass
class Case:
    name: str
    instance: dict[str, Any]
    placement: Placement
    expected: str


def cases() -> list[Case]:
    result = []
    for source in ("shared.json", "expanded.json"):
        for group in json.loads((CASES / source).read_bytes()):
            raw = group["instance"]
            for expected in ("accepted", "rejected"):
                for name, rows in group[expected].items():
                    result.append(Case(f"{raw['name']}/{name}", raw, rows, expected))

    # Use the concrete normal-path leases for the interval consumers. Preserve
    # every conflict from the all-path extraction, including late completion.
    for late in (False, True):
        report = contracts.extract_contract(contracts.demo_contract(late_completion=late, slots=1))
        raw = report["instance"]
        path = next(p for p in report["evidence"]["paths"] if p["outcome"] == "normal")
        for lease in path["leases"]:
            name = lease["object"] + "@0"
            b = next(b for b in raw["buffers"] if b["id"] == name)
            b["intervals"] = [[lease["acquire"], lease["barrier"]]]
        rows = [{"id": b["id"], "pool": "scratch", "offset": 0} for b in raw["buffers"]]
        if late:
            result.append(Case("late-device/reuse", raw, rows, "rejected"))
            separate = [rows[0], dict(rows[1], offset=raw["buffers"][0]["size"])]
            result.append(Case("late-device/separate", raw, separate, "accepted"))
        else:
            result.append(Case("drained-device/reuse", raw, rows, "accepted"))
    return result


def _supported(raw: dict[str, Any], *, expanded: bool = False) -> bool:
    """Classify the instance before asking the checker about a placement."""
    pools, buffers = raw["pools"], raw["buffers"]
    if not 1 <= len(buffers) <= 64 or any(b["size"] == 0 or not b.get("intervals") for b in buffers):
        return False
    if expanded:
        return (1 <= len(pools) <= 64 and sum(len(p.get("reserved", [])) for p in pools) <= 64
                and sum(len(b["intervals"]) for b in buffers) <= 64)
    return (len(pools) == 1 and not pools[0].get("reserved")
            and all(len(b["intervals"]) == 1 for b in buffers))


def _tflm_input(case: Case) -> str | None:
    raw = case.instance
    buffers = raw["buffers"]
    alignments = {b.get("alignment", 1) for b in buffers}
    if not _supported(raw) or len(alignments) != 1 or any(
            b.get("alias_of") or b.get("fixed_offset") is not None for b in buffers):
        return None
    # Only a complete explicit graph can be represented by preserve_all.
    count = len(buffers)
    edges = {frozenset(pair) for pair in raw.get("conflicts", [])}
    if edges and len(edges) != count * (count - 1) // 2:
        return None
    pool = raw["pools"][0]
    offsets = {row["id"]: row["offset"] for row in case.placement if row["pool"] == pool["id"]}
    if len(offsets) != len(case.placement) or set(offsets) != {b["id"] for b in buffers}:
        return None
    rows = []
    for b in buffers:
        start, end = b["intervals"][0]
        rows.append([b["size"], start, end - 1, offsets[b["id"]]])
    # The planner checks the exact used height. Capping it at pool capacity
    # lets the native code itself detect a violating extent.
    height = min(pool["capacity"], max(size + offset for size, _, _, offset in rows))
    header = [count, height, alignments.pop(), int(bool(edges))]
    if any(type(n) is not int or not -(1 << 31) <= n < 1 << 31 for row in [header, *rows] for n in row):
        return None
    return "\n".join(" ".join(map(str, row)) for row in [header, *rows]) + "\n"


def _build_tflm(headers: Path, out: Path) -> str:
    pin = json.loads((NATIVE / "interfaces.json").read_bytes())["tflite_micro"]
    for entry in [*pin["headers"], {"path": "LICENSE", "sha256": pin["license_sha256"]}]:
        data = (headers / entry["path"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError(f"TFLite Micro pin mismatch for {entry['path']}")
    subprocess.run(["c++", "-std=c++17", "-I", NATIVE, "-I", headers,
                    ROOT / "scripts/cross_check_tflm.cpp", "-o", out], check=True, timeout=60)
    return pin["commit"]


def _probe(holdfast: Path, work: Path) -> bytes:
    """Bind the protocol to the exact lowering before linking each accepted plan."""
    from toolchain import hosted, sync_lowering

    source = ROOT / "tests/holdfast/consumer.hf"
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    output = work / "consumer.c"
    receipt = sync_lowering.lower_file(holdfast.resolve(), source, output_c=output)
    body = output.read_bytes()
    if (receipt.get("source_sha256") != digest or
            receipt.get("lowered_c_sha256") != hashlib.sha256(body).hexdigest()):
        raise ValueError("consumer lowering receipt mismatch")
    methods = (
        ("hf_arena_acquire", (64, 64)),
        ("hf_ap_position", (64, 64)),
        ("hf_arena_read", (64, 64)),
        ("hf_arena_write", (64, 64, 8)),
        ("hf_arena_release", (64,)),
    )
    return body + hosted.protocol_driver("hf_arena", methods, fields=5, steps=11).encode()


def _consume(case: Case, header: str, work: Path, probe: bytes) -> str:
    program = work / "probe.c"
    program.write_bytes(header.encode() + b"\n" + probe)
    subprocess.run(["cc", "-std=c11", "-O2", program, "-o", work / "probe"],
                   check=True, timeout=60)
    rows = []
    offsets = {r["id"]: r["offset"] for r in case.placement}
    for slot, b in enumerate(case.instance["buffers"]):
        start, end = b["intervals"][0]
        rows.append((start, f"{slot} {offsets[b['id']]} {b['size']} {start} {end}\n"))
    text = "".join(row for _, row in sorted(rows))
    run = subprocess.run([work / "probe"], input=text, text=True, capture_output=True, timeout=10)
    return "consumed" if run.returncode == 0 and run.stdout == "0\n" * len(rows) else "failed"


def compare(*, holdfast: Path | None = None, tflm: Path | None = None,
            replay: bool = False, require_expanded: bool = False) -> dict[str, Any]:
    results = []
    disagreements = []
    tools = {}
    expanded = False
    if holdfast is None and (replay or require_expanded):
        raise ValueError("HoldFast checkout required")
    if holdfast is not None:
        sys.path.insert(0, str(holdfast.resolve() / "tools"))
        from toolchain import arena_consumer, arena_placement

        if Path(arena_placement.__file__).resolve().parents[2] != holdfast.resolve():
            raise ValueError("HoldFast imported from another checkout")
        expanded = getattr(arena_placement, "EXPANDED_PLACEMENT", False) is True
        if require_expanded and not expanded:
            raise ValueError("HoldFast checkout lacks expanded placement support")
        if require_expanded:
            shared = holdfast / "examples/arena_placement_expanded.json"
            if shared.read_bytes() != (CASES / "expanded.json").read_bytes():
                raise ValueError("HoldFast expansion fixtures differ from ArenaPlan")
        engine = arena_placement.Checker(holdfast)
        if replay:
            engine.replay()
        tools["holdfast"] = {"checker_sha256": hashlib.sha256(engine.source).hexdigest(),
                             "proofs_sha256": hashlib.sha256(engine.proofs).hexdigest(),
                             "expanded": expanded, "rocq_replayed": replay}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        probe = None
        if tflm is not None:
            tools["tflm"] = _build_tflm(tflm, work / "tflm")
        for case in cases():
            instance = parse_instance(case.instance)
            findings = check_placement(instance, case.placement)
            hf = consumer = native = "skipped"
            if not _supported(case.instance, expanded=expanded):
                if require_expanded:
                    raise ValueError(f"HoldFast comparison would skip {case.name}")
                hf = consumer = "unsupported"
            elif holdfast is not None:
                can_emit = _supported(case.instance)
                try:
                    layout = arena_placement.check(engine, case.instance, case.placement)
                except ValueError:
                    hf = "rejected"
                    consumer = "not issued" if can_emit else "unsupported"
                else:
                    hf = "accepted"
                    if can_emit:
                        if probe is None:
                            probe = _probe(holdfast, work)
                        consumer = _consume(case, arena_consumer.emit(engine.module, layout), work, probe)
                    else:
                        consumer = "unsupported"
            data = _tflm_input(case)
            if data is None:
                native = "unsupported"
            elif tflm is not None:
                run = subprocess.run([work / "tflm"], input=data, text=True,
                                     capture_output=True, timeout=10, check=True)
                native = run.stdout.strip()
                if native not in ("accepted", "rejected"):
                    raise ValueError("missing TFLite Micro decision")
            decisions = {"python": "rejected" if findings else "accepted", "holdfast": hf, "tflm": native}
            results.append({"case": case.name, **decisions, "holdfast_c": consumer})
            if consumer == "failed" or any(d not in ("skipped", "unsupported", case.expected)
                                           for d in decisions.values()):
                disagreements.append({**asdict(case), "result": results[-1], "findings": findings})
    return {"tools": tools, "results": results, "disagreements": disagreements}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--holdfast", type=Path, help="trusted HoldFast checkout with native tools")
    parser.add_argument("--replay", action="store_true", help="also replay HoldFast's Rocq predicates")
    parser.add_argument("--require-expanded", action="store_true",
                        help="require identical expansion fixtures and check every case with HoldFast")
    parser.add_argument("--tflm", type=Path, help="pinned TFLite Micro header tree including LICENSE")
    args = parser.parse_args()
    if (args.replay or args.require_expanded) and args.holdfast is None:
        parser.error("--replay and --require-expanded require --holdfast")
    report = compare(**vars(args))
    print(json.dumps(report, indent=2))
    return int(bool(report["disagreements"]))


if __name__ == "__main__":
    raise SystemExit(main())

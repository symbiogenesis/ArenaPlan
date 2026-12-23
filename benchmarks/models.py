# SPDX-License-Identifier: Apache-2.0
"""Capture TFLM's actual planner requests, export offsets and replay inference."""

import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

import arenaplan as ap

HERE = Path(__file__).resolve().parent
PIN = json.loads((HERE.parent / "arenaplan/native/interfaces.json").read_bytes())["tflite_micro"]
MODELS = {
    "examples/hello_world/models/hello_world_float.tflite":
        "ee939863195ca37ce063b18e14fb82aa0d98db6596ba41095757f6b560da1070",
    "examples/hello_world/models/hello_world_int8.tflite":
        "505ee4fae7fa46ab67bea4c08b4969eb3eb8b9114c50595ec4a29d9a27993202",
    "examples/micro_speech/models/micro_speech_quantized.tflite":
        "09e5e2a9dfb2d8ed78802bf18ce297bff54281a66ca18e0c23d69ca14f822a83",
    "models/person_detect.tflite":
        "808cfdfc0cf3a6fa6f6fa26bfa379ea97c16d5db7334637766e39c3408502e9d",
}
BUDGET = 1000


def _require_hash(path: Path, expected: str) -> None:
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"unexpected TFLM input at {path}")


def _run(executable: Path, model: Path, plan: str | None = None) -> tuple[list[str], list[list[int]], int]:
    command = [executable, model]
    if plan is not None:
        command.append("--replay")
    result = subprocess.run(command, input=plan, text=True, stdout=subprocess.PIPE, check=True, timeout=30)
    outputs = []
    rows = []
    alignment = 0
    for line in result.stdout.splitlines():
        match line.split():
            case ["AP", "output", value]:
                outputs.append(bytes.fromhex(value).hex())
            case ["AP", "row", size, first, last, offset]:
                rows.append([int(size), int(first), int(last), int(offset)])
            case ["AP", "alignment", value]:
                alignment = int(value)
            case ["AP", *_]:
                raise ValueError(f"malformed trace record: {line}")
    if len(outputs) != 4 or not all(outputs):
        raise ValueError("expected four nonempty output tensors")
    return outputs, rows, alignment


def _convert(name: str, rows: list[list[int]], alignment: int) -> tuple[dict, ap.Placement]:
    if not rows or alignment <= 0:
        raise ValueError("expected aligned AddBuffer requests")
    buffers, baseline = [], []
    extent = 0
    for index, (size, first, last, offset) in enumerate(rows):
        key = f"buffer-{index}"
        buffers.append({"id": key, "size": size, "allowed_pools": ["arena"], "alignment": alignment,
                        "intervals": [[first, last + 1]]})
        baseline.append({"id": key, "pool": "arena", "offset": offset})
        extent = max(extent, offset + size)
    raw = {"name": name, "pools": [{"id": "arena", "capacity": extent}], "buffers": buffers,
           "assumptions": ["TFLM supplies aligned sizes and inclusive first/last use for a synchronous invocation.",
                           "Only the planned arena head is modeled. Persistent and temporary overhead are excluded."]}
    ap.pool_heights(ap.parse_instance(raw), baseline)
    return raw, baseline


def _export(instance: ap.Instance, placement: ap.Placement) -> str:
    extent = ap.pool_heights(instance, placement)["arena"]
    offsets = {row["id"]: row["offset"] for row in placement}
    lines = [f"{extent} {len(instance.buffers)}"]
    for buf in instance.buffers:
        ((first, end),) = buf.intervals
        lines.append(f"{buf.size} {first} {end - 1} {offsets[buf.id]}")
    return "\n".join(lines) + "\n"


def trace(executable: Path, root: Path, key: str) -> dict:
    path = "tensorflow/lite/micro/" + key
    model = root / path
    _require_hash(model, MODELS[key])
    outputs, rows, alignment = _run(executable, model)
    raw, baseline = _convert(model.stem, rows, alignment)
    instance = ap.parse_instance(raw)
    report = ap.plan(instance, baseline, work_budget=BUDGET)
    selected = report["placement"]
    if selected is None or ap.verify_evidence(instance, report)["status"] != "checked feasible":
        raise ValueError(f"{key}: no checked layout")
    replay, _, _ = _run(executable, model, _export(instance, selected))
    if replay != outputs:
        raise ValueError(f"{key}: changed output bytes")
    return {"instance": raw, "baseline": baseline, "provenance": {
        "source": f"https://github.com/tensorflow/tflite-micro/blob/{PIN['commit']}/{path}",
        "license": PIN["license"], "license_url": PIN["license_url"], "input_sha256": MODELS[key],
        "upstream_commit": PIN["commit"], "run": "python -m benchmarks.models (see docs/models.md)",
        "extraction": "TFLM AddBuffer order, inclusive last use plus one, GreedyMemoryPlanner offsets",
        "stimulus": ("float32 radians 0, 1, 3, 5" if key.endswith("_float.tflite") else
                     "int8 element i on trial t=0..3 takes ((17*i + 64*t) mod 256) - 128"),
        "baseline_outputs_hex": outputs, "replayed_outputs_hex": replay,
        "output_bytes_compared": sum(len(bytes.fromhex(value)) for value in replay),
        "work_budget": BUDGET, "replayed_placement": selected}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tflm-root", type=Path, required=True, help="pinned TFLM source directory")
    parser.add_argument("--library", type=Path, required=True, help="host libtensorflow-microlite.a")
    parser.add_argument("--output", type=Path, default=HERE / "models", help="directory for JSON traces")
    args = parser.parse_args()
    root = args.tflm_root.resolve()
    _require_hash(root / "LICENSE", PIN["license_sha256"])
    for header in PIN["headers"]:
        _require_hash(root / header["path"], header["sha256"])
    with tempfile.TemporaryDirectory() as tmp:
        executable = Path(tmp, "trace")
        deps = root / "tensorflow/lite/micro/tools/make/downloads"
        command = ["g++", "-std=c++17", "-O2", "-fno-rtti", "-DTFLM_REMOVE_VIRTUAL_DELETE",
                   "-DTF_LITE_DISABLE_X86_NEON", "-DFLATBUFFERS_LOCALE_INDEPENDENT=0",
                   "-DFLATBUFFERS_PREFER_PRINTF=1", "-DTF_LITE_USE_CTIME", "-I", HERE.parent,
                   "-I", root, "-I", deps, "-I", deps / "flatbuffers/include", "-I", deps / "kissfft",
                   HERE / "models.cpp", args.library, "-o", executable]
        subprocess.run(command, check=True, timeout=120)
        records = [trace(executable, root, key) for key in MODELS]
    args.output.mkdir(parents=True, exist_ok=True)
    for record in records:
        output = args.output / (record["instance"]["name"] + ".json")
        output.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"{output.name}: matched {record['provenance']['output_bytes_compared']} output bytes")


if __name__ == "__main__":
    main()

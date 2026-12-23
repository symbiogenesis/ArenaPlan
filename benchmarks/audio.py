# SPDX-License-Identifier: Apache-2.0
"""Instrument a synchronous PCM block processor and replay its scratch offsets."""

import hashlib
import json
from pathlib import Path
from struct import Struct

import arenaplan as ap

FRAMES = 160
SIZES = {"stereo": FRAMES * 4, "mono": FRAMES * 2, "highpass": FRAMES * 2,
         "filtered": FRAMES * 2, "pcm8": FRAMES}
STEREO = Struct("<hh")
MONO = Struct("<h")


def _saturate(value: int) -> int:
    return max(-32768, min(value, 32767))


def process(block: bytes, placement: ap.Placement) -> tuple[bytes, dict[str, list[int]]]:
    """Downmix signed little-endian PCM16, filter, then convert to unsigned PCM8."""
    if len(block) != SIZES["stereo"]:
        raise ValueError("expected one 160-frame stereo block")
    starts = {row["id"]: row["offset"] for row in placement}
    arena = bytearray(max(starts[key] + size for key, size in SIZES.items()))
    intervals: dict[str, list[int]] = {}

    def access(name: str, tick: int) -> memoryview:
        intervals.setdefault(name, [tick, tick + 1])[1] = tick + 1
        start = starts[name]
        return memoryview(arena)[start:start + SIZES[name]]

    access("stereo", 0)[:] = block
    source, target = access("stereo", 1), access("mono", 1)
    for i, (left, right) in enumerate(STEREO.iter_unpack(source)):
        MONO.pack_into(target, 2 * i, (left + right) // 2)

    # Reset filter state at block boundaries. Use integer Q15 feedback.
    source, target = access("mono", 2), access("highpass", 2)
    last = feedback = 0
    for i, (sample,) in enumerate(MONO.iter_unpack(source)):
        feedback = _saturate(sample - last + ((32604 * feedback) >> 15))
        last = sample
        MONO.pack_into(target, 2 * i, feedback)

    source, target = access("highpass", 3), access("filtered", 3)
    prior = 0
    for i, (sample,) in enumerate(MONO.iter_unpack(source)):
        MONO.pack_into(target, 2 * i, (sample + prior) // 2)
        prior = sample

    source, target = access("filtered", 4), access("pcm8", 4)
    for i, (sample,) in enumerate(MONO.iter_unpack(source)):
        target[i] = (sample + 32768) >> 8
    return bytes(access("pcm8", 5)), intervals


def trace() -> dict:
    # Deterministic stereo sawtooth stimulus. Only scratch storage is traced.
    block = b"".join(STEREO.pack((i * 4093 % 65536) - 32768, (i * 7907 % 65536) - 32768)
                     for i in range(FRAMES))
    baseline = []
    offset = 0
    for name, size in SIZES.items():
        baseline.append({"id": name, "pool": "scratch", "offset": offset})
        offset += size
    expected, intervals = process(block, baseline)
    raw = {"name": "pcm-downmix", "pools": [{"id": "scratch", "capacity": offset}],
           "buffers": [{"id": name, "size": size, "allowed_pools": ["scratch"],
                        "intervals": [intervals[name]]} for name, size in SIZES.items()],
           "assumptions": ["Stages execute synchronously in order with no retained readers.",
                           "Unaligned byte access is supported by struct. Input and output are external."]}
    instance = ap.parse_instance(raw)
    result = ap.plan(instance, baseline, auto=True, work_budget=1000)
    actual, replayed = process(block, result["placement"])
    if actual != expected or intervals != replayed:
        raise ValueError("planned execution differs from the original PCM pipeline")
    return {"instance": raw, "baseline": baseline,
            "provenance": {"source": "benchmarks/audio.py", "license": "Apache-2.0",
                           "run": "python -m benchmarks.audio", "stimulus": "generated stereo sawtooth PCM16",
                           "extraction": "first to last instrumented block access inclusive, plus one end tick",
                           "input_sha256": hashlib.sha256(block).hexdigest(),
                           "output_sha256": hashlib.sha256(expected).hexdigest(),
                           "output_bytes_compared": len(actual), "replayed_placement": result["placement"]}}


if __name__ == "__main__":
    Path(__file__).with_suffix(".json").write_text(json.dumps(trace(), indent=2) + "\n", encoding="utf-8", newline="\n")

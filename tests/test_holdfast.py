# SPDX-License-Identifier: Apache-2.0
"""Offline candidate checks and optional replay with the checked HoldFast parser."""

import json
import os
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from arenaplan import PlannerError, UnsupportedError, _decisions, parse_instance, plan
from arenaplan.cli import parser, run
from arenaplan.holdfast import (
    CheckoutCandidate,
    HoldFastCandidate,
    NativeHoldFastCandidate,
    NoFit,
    compiler_at,
    load_native,
)
from scripts import check_holdfast, generate_holdfast, qualify_holdfast

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
PIPELINE = parse_instance(json.loads((EXAMPLES / "instance.json").read_bytes()))
BASELINE = json.loads((EXAMPLES / "baseline.json").read_bytes())


def _stub(*values):
    return HoldFastCandidate(Mock(side_effect=[SimpleNamespace(value=v) for v in values]))


class TestHoldFast(unittest.TestCase):
    def test_native_lowering_inputs(self):
        from hashlib import sha256

        from scripts import generate_native

        for source, output in (("first_fit_u64.hf", "first_fit.c"), ("sweep.hf", "sweep.c")):
            digest = sha256((generate_native.SOURCES / source).read_bytes()).hexdigest()
            generated = (generate_native.NATIVE / output).read_text(encoding="utf-8")
            self.assertIn(f"/* {source} SHA256 {digest} */", generated)
        with patch.object(generate_native, "render", return_value={"first_fit.c": b"stale"}):
            with self.assertRaisesRegex(ValueError, "stale first_fit.c"):
                generate_native.check(EXAMPLES)

    def test_packaged_binding_inputs_and_grid(self):
        from hashlib import sha256

        generated = generate_holdfast.OUTPUT.read_text(encoding="utf-8")
        for name in generate_holdfast.INPUTS:
            source = (generate_holdfast.PACKAGE / "holdfast" / name).read_bytes()
            self.assertIn(f"# {name} SHA256 {sha256(source).hexdigest()}", generated)
        for origin in (0, 1, 5, 2**63 - 1):
            for step in (1, 2, 3, 4, 7, 2**63, 2**96):
                for cursor in (0, 1, origin, origin + 1, 2**63 + 1):
                    first = max(origin, cursor)
                    self.assertEqual(_decisions.Grid(origin, cursor, step), first + (origin - first) % step)
        with patch.object(generate_holdfast, "render", return_value=b"stale"):
            with self.assertRaisesRegex(ValueError, "stale HoldFast"):
                generate_holdfast.check(None)

    def test_alignment_and_work_rules(self):
        for n in (*range(81), 2**63 - 1, 2**96 + 17):
            for step in (1, 2, 3, 5, 7, 13, 2**63 - 1):
                self.assertEqual(_decisions.Padding(n, step), -n % step)
                self.assertEqual(_decisions.GuaranteedWidth(n, step), n + step - 1)
            for edges in (0, 1, 2, 3, 400000, 2**63):
                self.assertEqual(_decisions.Passes(n, edges), n // max(1, 2 * edges))
            self.assertEqual(_decisions.GridBound(n, 19, 7), n + 12)

    def test_checked_candidate_and_retained_incumbent(self):
        # The last buffer reaches a gap before the second occupied span.
        selected = plan(PIPELINE, BASELINE, candidates=[_stub(True, 4, True, 0, True)])
        self.assertEqual(selected["evidence"]["pool_heights"], {"scratch": 7})
        self.assertEqual([row["offset"] for row in selected["placement"]], [0, 4, 0])
        for broken in (_stub(False), _stub(True, 0, True, 0, 0, True),
                       HoldFastCandidate(Mock(side_effect=RuntimeError("parser unavailable")))):
            result = plan(PIPELINE, BASELINE, candidates=[broken])
            self.assertEqual(result["placement"], BASELINE)
            self.assertTrue(result["evidence"]["rejected"])

    def test_invalid_evaluation_and_disagreement_are_errors(self):
        with self.assertRaisesRegex(PlannerError, "placement refused"):
            _stub(True, 0, True, 0, 0, True)(PIPELINE)
        for broken in (_stub(1), _stub(True, False), _stub(True, -1)):
            with self.assertRaisesRegex(PlannerError, "invalid"):
                broken(PIPELINE)
        # Even a feasible placement must match the reference first fit.
        for wrong in (_stub(False), _stub(True, 4, True, 7, 7, True)):
            with self.assertRaisesRegex(ValueError, "differs"):
                check_holdfast.compare(PIPELINE, wrong)

    def test_large_evaluator_checks_an_out_of_bounds_fit(self):
        # Every interval is disjoint, but even the first buffer is too big.
        row = PIPELINE.buffers[0]
        items = tuple(replace(row, id=str(i), intervals=((i, i + 1),)) for i in range(513))
        case = replace(PIPELINE, buffers=items, pools=(replace(PIPELINE.pools[0], capacity=1),))
        with self.assertRaisesRegex(PlannerError, "out-of-bounds"):
            _stub(True)(case)

    def test_refuse_unsupported_before_evaluation(self):
        a, b, c = PIPELINE.buffers
        cases = [
            replace(PIPELINE, conflicts=((a.id, c.id),)),
            replace(PIPELINE, buffers=(replace(a, fixed_offset=0), b, c)),
            replace(PIPELINE, buffers=()),
        ]
        evaluate = Mock()
        for case in cases:
            with self.assertRaises(UnsupportedError):
                HoldFastCandidate(evaluate)(case)
        evaluate.assert_not_called()

    @unittest.skipUnless(os.getenv("ARENAPLAN_HOLDFAST_PROVE"), "supply HoldFast with Rocq")
    def test_proof_catches_translatable_wrong_decisions(self):
        compiler = compiler_at(Path(os.environ["ARENAPLAN_HOLDFAST_PROVE"]))
        candidate = HoldFastCandidate(compiler.evaluate)
        check_holdfast.prove(candidate.source)
        for correct, wrong in ((b"start < otherEnd", b"start <= otherEnd"),
                               (b"size <= capacity", b"size < capacity")):
            faulty = candidate.source.replace(correct, wrong)
            self.assertNotEqual(faulty, candidate.source)
            compiler.check_source(faulty)
            with self.assertRaisesRegex(RuntimeError, "Rocq compilation of HoldFastFirstFit.v failed"):
                check_holdfast.prove(faulty)
        root = check_holdfast.ROOT
        search = root / "arenaplan/holdfast/search.hf"
        original = Path.read_bytes
        wrong = original(search).replace(b"return budget;", b"return 0;")
        self.assertNotEqual(wrong, original(search))
        with patch.object(Path, "read_bytes", lambda path: wrong if path == search else original(path)):
            with self.assertRaisesRegex(RuntimeError, "Rocq compilation of HoldFastSearch.v failed"):
                check_holdfast.prove(candidate.source)

    @unittest.skipUnless(os.getenv("ARENAPLAN_HOLDFAST_NATIVE"), "supply HoldFast in Linux or WSL")
    def test_native_candidate(self):
        root = Path(os.environ["ARENAPLAN_HOLDFAST_NATIVE"])
        self.check_cli(root, native=True)
        native = load_native(root)
        evaluated = HoldFastCandidate(compiler_at(root).evaluate)
        cases = qualify_holdfast.word_checks(evaluated, native)
        self.assertEqual(len(cases), 16)
        observed = qualify_holdfast.word_translation(
            root, native.source + qualify_holdfast.observations(cases).encode())
        original = qualify_holdfast.word_translation(root, native.source)
        self.assertTrue(check_holdfast._observation_entry(original, observed).endswith("_ObservedDecisions"))
        altered = native.source.replace(b"start < otherEnd", b"start <= otherEnd")
        with self.assertRaisesRegex(ValueError, "changed the original"):
            check_holdfast._observation_entry(qualify_holdfast.word_translation(root, altered), observed)
        qualify_holdfast.reject_flipped_fit(root, native.source, cases)
        # An earlier wrong advance must never count as detection of the flipped fit.
        name, values, result = cases[0]
        with self.assertRaisesRegex(ValueError, "unexpected HoldFast failure"):
            qualify_holdfast.reject_flipped_fit(root, native.source, [(name, values, result + 1), *cases[1:]])
        # One frame in input order. The raw entry also overwrites dirty links and offsets.
        with patch.object(native._lib, "hf_Place", wraps=native._lib.hf_Place) as place:
            self.assertEqual(native(PIPELINE), qualify_holdfast.enumerate_slots(PIPELINE))
            self.assertEqual(place.call_count, 1)
        import ctypes
        from struct import Struct

        record = Struct("<QQQQQH")
        guard = b"outside"
        frame = bytearray(record.pack(1, 1, 1, 2, 99, 65535) + guard)
        backing = (ctypes.c_ubyte * len(frame)).from_buffer(frame)
        for length, count in ((0, 1), (0, 513), (1, 0), (41, 1), (43, 1), (42, 2)):
            before = frame.copy()
            self.assertEqual(native._lib.hf_Place(backing, length, count, 1), 513)
            self.assertEqual(frame, before)
        for fields in ((0, 1, 1, 2), (1, 0, 1, 2), (1, 1, 2, 2), (1, 1, 0, 1 << 63)):
            record.pack_into(frame, 0, *fields, 99, 65535)
            self.assertEqual(native._lib.hf_Place(backing, record.size, 1, 1), 513)
        record.pack_into(frame, 0, 1, 1, 1, 2, 99, 65535)
        self.assertEqual(native._lib.hf_Place(backing, record.size, 1, 1), 1)
        self.assertEqual(record.unpack_from(frame), (1, 1, 1, 2, 0, 1))
        self.assertEqual(frame[record.size:], guard)
        tight = replace(PIPELINE, pools=(replace(PIPELINE.pools[0], capacity=6),))
        with self.assertRaisesRegex(NoFit, "at filter"):
            native(tight)
        with patch.object(native._lib, "hf_Place", return_value=513):
            with self.assertRaisesRegex(PlannerError, "invalid layout"):
                native(PIPELINE)
        with patch.object(native._lib, "hf_Place", return_value=3):
            with self.assertRaisesRegex(PlannerError, "placement refused"):
                native(PIPELINE)
        selected = plan(PIPELINE, BASELINE, candidates=[native])
        self.assertEqual(selected["evidence"]["pool_heights"], {"scratch": 7})

        self.check_sparse(native)
        self.check_finite(native)
        # The complete frame may hold old work. Reject bad fields or lengths
        # before any write and never use stale subset entries on success.
        pair = Struct("<QQ")
        for inputs, free, blocks in [([(0, 1)], 1, 0), ([(1, 0)], 1, 0),
                                     ([(1 << 63, 1)], 1, 0), ([(1, 1 << 63)], 1, 0),
                                     ([(1, 1)], 0, 1), ([(2, 4), (1, 3)], 0, 2)]:
            frame = bytearray(b"".join(pair.pack(*entry) for entry in inputs) + b"x" * (16 << free))
            backing = (ctypes.c_ubyte * len(frame)).from_buffer(frame)
            before = frame.copy()
            self.assertEqual(native._lib.hf_SubsetBound(backing, len(frame), free, blocks), 0)
            self.assertEqual(frame, before)
        frame = bytearray(pair.pack(2, 3) + pair.pack(1, 4) + b"x" * 32 + guard)
        backing = (ctypes.c_ubyte * len(frame)).from_buffer(frame)
        for length, free, blocks in [(63, 1, 1), (65, 1, 1), (64, 15, 0), (64, 0, 31)]:
            before = frame.copy()
            self.assertEqual(native._lib.hf_SubsetBound(backing, length, free, blocks), 0)
            self.assertEqual(frame, before)
        self.assertEqual(native._lib.hf_SubsetBound(backing, 64, 1, 1), 2)
        self.assertEqual(frame[32:], pair.pack(0, 0) + pair.pack(8, 0) + guard)

        with patch.object(native._lib, "hf_SubsetBound", return_value=8):
            with self.assertRaisesRegex(PlannerError, "invalid packing bound"):
                native.subset(list(PIPELINE.buffers), PIPELINE.pools[0])

        # A bad lowering receipt must fail before invoking the C compiler.
        def mismatched_receipt(root, source, *, output_c):
            output_c.write_bytes(b"")
            return {}

        with self.assertRaisesRegex(PlannerError, "receipt mismatch"):
            NativeHoldFastCandidate(root, mismatched_receipt)

        # The last two cases cross the signed and unsigned word limits respectively.
        maximum = (1 << 63) - 1
        for size, step, other, expected in [
            (6, 3, 5, 6), (6, 4, 5, 8), (maximum - 1, maximum - 1, 1, maximum - 1),
            (maximum, maximum - 1, 1, None), (maximum, maximum - 1, 5, None),
        ]:
            instance = parse_instance({
                "name": "word bounds", "pools": [{"id": "p", "capacity": maximum}],
                "buffers": [
                    {"id": "a", "allowed_pools": ["p"], "size": size, "intervals": [[0, 1]]},
                    {"id": "b", "allowed_pools": ["p"], "size": other,
                     "alignment": step, "intervals": [[0, 1]]},
                ],
            })
            for candidate in (native, evaluated):
                rows = check_holdfast.compare(instance, candidate)
                self.assertEqual(None if rows is None else rows[1]["offset"], expected)

        # Fill a pool with all 64 buffers live simultaneously.
        a = PIPELINE.buffers[0]
        many = replace(PIPELINE, buffers=tuple(replace(a, id=str(i), size=1) for i in range(64)),
                       pools=(replace(PIPELINE.pools[0], capacity=64),))
        rows = check_holdfast.compare(many, native)
        self.assertEqual([row["offset"] for row in rows], list(range(64)))
        with self.assertRaises(PlannerError):
            native(replace(many, pools=(replace(many.pools[0], capacity=1 << 64),)))

    def check_sparse(self, native):
        import ctypes
        from struct import Struct

        # Keep the entire workspace dirty to catch accidental reads of stale links.
        count = 513
        length = count * 60 + 8 * 200000
        guard = b"untouched"
        frame = bytearray(b"\xff" * length + guard)
        backing = (ctypes.c_ubyte * len(frame)).from_buffer(frame)
        place = native._lib.hf_PlaceSparse
        record = Struct("<QQQQQ")
        for i in range(count):
            record.pack_into(frame, i * record.size, 1, 1, 0, 1, 99)
        for n, size, limit in ((0, length, count), (16385, length, count), (count, length - 1, count),
                               (count, length + 1, count), (count, length, 1 << 63)):
            before = frame.copy()
            self.assertEqual(place(backing, size, n, limit), 16386 if n <= 16384 else 2**64 - 2)
            self.assertEqual(frame, before)
        for fields in ((0, 1, 0, 1), (1, 0, 0, 1), (1, 1, 1, 1), (1, 1, 0, 1 << 63)):
            record.pack_into(frame, 0, *fields, 99)
            self.assertEqual(place(backing, length, count, count), 16386)
        record.pack_into(frame, 0, 1, 1, 0, 1, 99)
        self.assertEqual(place(backing, length, count, count - 1), count - 1)
        self.assertEqual(place(backing, length, count, count), count)
        for i in range(count):
            self.assertEqual(record.unpack_from(frame, i * record.size), (1, 1, 0, 1, i))
        self.assertEqual(frame[length:], guard)

        a = PIPELINE.buffers[0]
        many = replace(PIPELINE, buffers=tuple(replace(a, id=str(i), size=1) for i in range(count)),
                       pools=(replace(PIPELINE.pools[0], capacity=count),))
        with (patch.object(native._lib, "hf_PlaceSparse", wraps=place) as sparse,
              patch("arenaplan._large_intervals._neighbors", side_effect=AssertionError),
              patch("arenaplan._large_intervals._sweep", side_effect=AssertionError),
              patch.object(native._lib, "hf_Advance", side_effect=AssertionError)):
            self.assertEqual([row["offset"] for row in native(many)], list(range(count)))
            self.assertEqual(sparse.call_count, 1)
        with patch.object(native._lib, "hf_PlaceSparse", return_value=16386):
            with self.assertRaisesRegex(PlannerError, "invalid layout"):
                native(many)
        with patch.object(native._lib, "hf_PlaceSparse", return_value=count):
            with self.assertRaisesRegex(PlannerError, "placement refused"):
                native(many)

        dense = 640
        length = dense * 60 + 8 * 200000
        frame = bytearray(b"\xff" * length + guard)
        backing = (ctypes.c_ubyte * len(frame)).from_buffer(frame)
        sweep = native._lib.hf_SweepRows
        self.assertEqual(sweep(backing, length, dense, dense), 16386)
        for i in range(dense):
            record.pack_into(frame, i * record.size, 1, 1, 0, 1, 99)
        self.assertEqual(place(backing, length, dense, dense), 16385)
        for n, size in ((0, length), (16385, length), (dense, length - 1), (dense, length + 1)):
            before = frame.copy()
            self.assertEqual(sweep(backing, size, n, dense), 16386 if n <= 16384 else 2**64 - 2)
            self.assertEqual(frame, before)
        # Damage rows and late event slots that the sweep can finish without consuming.
        index = Struct("<I")
        starts, ends = Struct("<II").unpack_from(frame, dense * record.size)
        last = (dense - 1) * record.size
        word = Struct("<Q")
        for codec, pos, value in (
            (word, last, 0), (word, last + 8, 1 << 63), (word, last + 24, 0),
            (index, (starts + dense - 1) * 4, 0), (index, (ends + dense - 1) * 4, dense),
            (index, (ends + dense - 1) * 4, dense - 2),
        ):
            saved, = codec.unpack_from(frame, pos)
            codec.pack_into(frame, pos, value)
            before = frame.copy()
            self.assertEqual(sweep(backing, length, dense, dense), 16386)
            self.assertEqual(frame, before)
            codec.pack_into(frame, pos, saved)
        self.assertEqual(sweep(backing, length, dense, dense - 1), dense - 1)
        self.assertEqual(sweep(backing, length, dense, dense), dense)
        self.assertEqual(frame[length:], guard)
        for i in range(dense):
            self.assertEqual(record.unpack_from(frame, i * record.size), (1, 1, 0, 1, i))

        with (patch.object(native._lib, "hf_SweepRows", wraps=sweep) as call,
              patch("arenaplan._large_intervals._neighbors", side_effect=AssertionError),
              patch("arenaplan._large_intervals._sweep", side_effect=AssertionError),
              patch.object(native._lib, "hf_Fits", side_effect=AssertionError)):
            instance = replace(many, buffers=tuple(replace(a, id=str(i), size=1) for i in range(dense)),
                               pools=(replace(PIPELINE.pools[0], capacity=dense),))
            self.assertEqual([row["offset"] for row in native(instance)], list(range(dense)))
            self.assertEqual(call.call_count, 1)

        self.check_wide(native)

    def check_wide(self, native):
        import ctypes
        from struct import Struct

        size = native._lib.hf_FrameBytes
        self.assertEqual(size(16384), 2583040)
        self.assertEqual(size(16385), 80 * 16385 + 3200000)
        self.assertEqual(size(100000), 112 * 100000 + 131088)
        self.assertEqual(size(2**64 - 1), 2**64 - 1)
        count = 16387
        length = size(count)
        guard = b"protected"
        frame = bytearray(b"\xff" * length + guard)
        backing = (ctypes.c_ubyte * len(frame)).from_buffer(frame)
        record = Struct("<QQQQQ")
        index = Struct("<Q")
        for i in range(count):
            record.pack_into(frame, 40 * i, 1, 1, 0, 1, 99)
        place, sweep = native._lib.hf_PlaceSparse, native._lib.hf_SweepRows
        for entry in (place, sweep):
            for n, width in ((count, length - 1), (count, length + 1), (2**64 - 1, length)):
                before = frame.copy()
                self.assertEqual(entry(backing, width, n, count), 2**64 - 2)
                self.assertEqual(frame, before)
        self.assertEqual(place(backing, length, count, count), 2**64 - 3)
        ends, = index.unpack_from(frame, 40 * count + 8)
        pos = (ends + count - 1) * 8
        index.pack_into(frame, pos, (1 << 32) + count - 1)
        before = frame.copy()
        self.assertEqual(sweep(backing, length, count, count), 2**64 - 2)
        self.assertEqual(frame, before)
        index.pack_into(frame, pos, count - 1)
        self.assertEqual(sweep(backing, length, count, count), count)
        self.assertEqual(frame[length:], guard)

    def test_cli_rejects_unused_options_and_preserves_baseline(self):
        def invoke(*args):
            return run(parser().parse_args(args), {})

        with self.assertRaisesRegex(ValueError, "requires --holdfast-root"):
            invoke("solve", "--holdfast-native")
        with self.assertRaisesRegex(ValueError, "only supported"):
            invoke("check", "--holdfast-root", str(EXAMPLES))
        options = ["--instance", str(EXAMPLES / "instance.json"), "--holdfast-root", str(EXAMPLES)]
        with patch("arenaplan.holdfast.compiler_at") as load:
            invalid = invoke("plan", *options, "--baseline", str(EXAMPLES / "instance.json"))
            self.assertIsNone(invalid["placement"])
            load.assert_not_called()
        retained = invoke("plan", *options, "--baseline", str(EXAMPLES / "baseline.json"))
        self.assertEqual(retained["placement"], BASELINE)
        self.assertEqual(retained["evidence"]["rejected"][0]["candidate"], "holdfast")
        failed = invoke("solve", *options, "--holdfast-native", "--work-budget", "0")
        self.assertIsNone(failed["placement"])
        self.assertEqual(failed["evidence"]["rejected"][0]["candidate"], "holdfast-native")

    def check_cli(self, root, *, native):
        for action in ("plan", "solve"):
            args = [action, "--instance", str(EXAMPLES / "instance.json"),
                    "--holdfast-root", str(root), "--work-budget", "0"]
            if action == "plan":
                args.extend(["--baseline", str(EXAMPLES / "baseline.json")])
            if native:
                args.append("--holdfast-native")
            result = run(parser().parse_args(args), {})
            self.assertEqual(result["evidence"]["selected_candidate"],
                             "holdfast-native" if native else "holdfast")
            self.assertEqual(result["evidence"]["pool_heights"], {"scratch": 7})
            self.assertEqual(result["evidence"]["search_work"], 0)

    def test_qualification_corpus_and_oracle(self):
        from arenaplan import _search

        cases = list(qualify_holdfast.small_instances())
        self.assertEqual(len(set(cases)), 10368)
        self.assertEqual(len(cases), 10368)
        for instance in cases:
            self.assertEqual(_search.greedy(instance, {"p": instance.pools[0].capacity}),
                             qualify_holdfast.enumerate_slots(instance))
        self.assertEqual(qualify_holdfast.enumerate_slots(PIPELINE),
                         _stub(True, 4, True, 0, True)(PIPELINE))
        self.assertIsNone(qualify_holdfast.enumerate_slots(cases[0]))
        with self.assertRaisesRegex(ValueError, "expected"):
            qualify_holdfast.require_result(PIPELINE, _stub(False),
                                            qualify_holdfast.enumerate_slots(PIPELINE))
        with patch.object(qualify_holdfast, "small_instances", return_value=()):
            with self.assertRaisesRegex(ValueError, "incomplete"):
                qualify_holdfast.finite_replay(None, None)

    def test_observations_use_typed_holdfast_calls(self):
        last = 2**64 - 1
        theorem = qualify_holdfast.observations([
            ("Advance", (0, 2, 3, 0, 2, 1, 4, 1, 2), 6),
            ("Fits", (last, 1, 8, last), False),
        ])
        self.assertIn("public theorem ObservedDecisions()", theorem)
        self.assertIn("ensures Advance(0u64, 2u64, 3u64, 0u64, 2u64, 1u64, 4u64, 1u64, 2u64) == 6u64", theorem)
        self.assertIn(f"&& Fits({last}u64, 1u64, 8u64, {last}u64) == false", theorem)
        self.assertEqual(theorem.count("assert "), 2)

    def test_qualification_rejects_empty_or_invalid_native_observations(self):
        with self.assertRaisesRegex(ValueError, "no native observations"):
            qualify_holdfast.observations([])
        for value in (-1, 2**64):
            with self.assertRaisesRegex(ValueError, "outside u64"):
                qualify_holdfast.observations([("Advance", (value,), 1)])
        for invalid in (("Fits", (0, 1, 1, 1), 1), ("Fits", (0, 1, 1), True),
                        ("Fits", (False, 1, 1, 1), True), ("Advance", (1,) * 9, True),
                        ("Advance", (1,) * 9, 2**64), ("Other", (0, 1, 1, 1), True)):
            with self.assertRaisesRegex(ValueError, "observation"):
                qualify_holdfast.observations([invalid])
        for result in (True, False, 1):
            native = Mock()
            native._lib.hf_Advance.return_value = result
            with self.assertRaisesRegex(ValueError, "expected 0"):
                qualify_holdfast.word_checks(Mock(), native)

    def test_compiler_revision(self):
        pin = (EXAMPLES.parent / "scripts/holdfast-revision").read_bytes().strip()
        for prefix, head, status in ((b"subdir/", pin, b""), (b"", b"0" * 40, b""),
                                     (b"", pin, b"?? tools/new.py"), (b"", pin, b" M tools/run.py")):
            with patch("subprocess.check_output", side_effect=[prefix, head, status]):
                with self.assertRaisesRegex(ValueError, "HoldFast"):
                    check_holdfast.verify_compiler(EXAMPLES)
        with patch("subprocess.check_output", side_effect=[b"", pin, b""]):
            self.assertEqual(check_holdfast.verify_compiler(EXAMPLES), pin.decode())

    def check_finite(self, native):
        import ctypes
        from struct import Struct

        # A single location with a full two-level workspace and a guard.
        word = Struct("<Q")
        length = 162 * word.size
        frame = bytearray(length) + b"outside"
        for slot, value in ((2, 2000000), (132, 1), (133, 1), (134, 136)):
            word.pack_into(frame, word.size * slot, value)
        frame[138 * word.size:length] = b"x" * (24 * word.size)
        backing = (ctypes.c_ubyte * len(frame)).from_buffer(frame)
        for size, count, budget in ((length - 1, 1, 2), (length + 1, 1, 2), (length, 0, 2),
                                    (length, 65, 2), (length, 1, 0)):
            before = frame.copy()
            self.assertEqual(native._lib.hf_FiniteSearch(backing, size, count, budget), 0)
            self.assertEqual(frame, before)
        for slot, value in ((2, 2000001), (133, 0), (133, 257), (134, 137), (135, 138)):
            at = word.size * slot
            old, = word.unpack_from(frame, at)
            word.pack_into(frame, at, value)
            before = frame.copy()
            self.assertEqual(native._lib.hf_FiniteSearch(backing, length, 1, 2), 0)
            self.assertEqual(frame, before)
            word.pack_into(frame, at, old)
        self.assertEqual(native._lib.hf_FiniteSearch(backing, length, 1, 1), 2)
        self.assertEqual(word.unpack_from(frame, 8), (1,))
        self.assertEqual(word.unpack_from(frame, 32), (0,))
        self.assertEqual(frame[length:], b"outside")

    def test_finite_search_failure_uses_offline_proposal(self):
        from arenaplan import solve
        from arenaplan._packing import _subset
        from benchmarks import stress

        instance = stress.generate("tiles", 1, 2, 1).instance
        options = {"auto": True, "work_budget": 500, "replay_budget": 0}
        expected = solve(instance, **options)
        native = Mock(side_effect=UnsupportedError("multiple pools"))
        native.subset.side_effect = _subset
        native.finite.side_effect = PlannerError("invalid location index")
        with patch("arenaplan.holdfast.load_native", return_value=native):
            actual = solve(instance, candidates=[CheckoutCandidate(EXAMPLES, True)], **options)
        self.assertEqual(native.finite.call_count, 1)
        self.assertIn("holdfast-finite", [r["candidate"] for r in actual["evidence"]["rejected"]])
        self.assertEqual(actual["placement"], expected["placement"])
        self.assertEqual(actual["evidence"]["search_work"], expected["evidence"]["search_work"])

    def test_subset_search_and_incumbent(self):
        from .test_packing import case

        instance = case([(2, 2, None), (3, 3, None)], 6)
        rows = [{"id": "0", "pool": "p", "offset": 0}, {"id": "1", "pool": "p", "offset": 3}]
        native = Mock(return_value=rows)
        with patch("arenaplan.holdfast.load_native", return_value=native):
            for answer in (6, PlannerError("malformed native reply")):
                native.subset.side_effect = [answer]
                result = plan(instance, rows, work_budget=50, auto=False, candidates=[CheckoutCandidate(EXAMPLES, True)])
                self.assertEqual(result["placement"], rows)
                self.assertEqual(native.subset.call_count, 1)
                rejected = [r["candidate"] for r in result["evidence"]["rejected"]]
                self.assertEqual(rejected, [] if answer == 6 else ["holdfast-subset"])
                native.reset_mock()

    def test_missing_checkout(self):
        with self.assertRaisesRegex(ValueError, "missing HoldFast"):
            compiler_at(EXAMPLES)

    @unittest.skipUnless(os.getenv("ARENAPLAN_HOLDFAST_ROOT"), "supply a trusted HoldFast checkout")
    def test_checked_evaluator(self):
        root = Path(os.environ["ARENAPLAN_HOLDFAST_ROOT"])
        self.check_cli(root, native=False)
        candidate = HoldFastCandidate(compiler_at(root).evaluate)
        self.assertEqual(check_holdfast.compare(PIPELINE, candidate)[-1]["offset"], 0)
        for unit in (1, 1 << 58):
            raw = {
                "name": "nested blockers", "pools": [{"id": "p", "capacity": 15 * unit}],
                "buffers": [
                    {"id": str(i), "allowed_pools": ["p"], "size": size * unit,
                     "alignment": step * unit, "intervals": [[start, end]]}
                    for i, (start, end, size, step) in enumerate(
                        [(0, 1, 10, 1), (1, 2, 6, 1), (1, 2, 3, 1), (0, 2, 3, 3)])
                ],
            }
            rows = check_holdfast.compare(parse_instance(raw), candidate)
            self.assertEqual([row["offset"] for row in rows], [0, 0, 6 * unit, 12 * unit])
            raw["pools"][0]["capacity"] -= 1
            self.assertIsNone(check_holdfast.compare(parse_instance(raw), candidate))

        # First fit can fail on a feasible input. Keep the baseline in that case.
        instance = parse_instance({
            "name": "alignment", "pools": [{"id": "p", "capacity": 5}],
            "buffers": [
                {"id": "a", "allowed_pools": ["p"], "size": 3, "intervals": [[0, 1]]},
                {"id": "b", "allowed_pools": ["p"], "size": 2, "alignment": 4, "intervals": [[0, 1]]},
            ],
        })
        baseline = [{"id": "a", "pool": "p", "offset": 2}, {"id": "b", "pool": "p", "offset": 0}]
        self.assertIsNone(check_holdfast.compare(instance, candidate))
        self.assertEqual(plan(instance, baseline, candidates=[candidate])["placement"], baseline)

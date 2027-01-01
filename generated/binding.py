# SPDX-License-Identifier: Apache-2.0
# Generated from tests/binding.hf by HoldFast 4004a2db1b62cf91a9bc4ffb67f2a288636a03b5
# binding.hf SHA256 9b2403c0eecbf0131a2e06cd882ea5a0528c0b9afaa073317c82c7b1e3f6860d

import builtins
import importlib
import itertools
import unittest


def Main() -> None:
    check = unittest.TestCase()
    machinery = importlib.import_module('importlib.machinery')
    spec = importlib.import_module('importlib.util').find_spec('arenaplan')
    check.assertIsInstance(spec.loader, machinery.ExtensionFileLoader)
    arenaplan = importlib.import_module('arenaplan')
    pipeline = ((4, 1, 0, 2), (3, 1, 1, 3), (2, 1, 2, 4))
    check.assertEqual(arenaplan.place(list(pipeline), capacity=7), (0, 4, 0))
    check.assertIsNone(arenaplan.place(pipeline, 6))
    empty = arenaplan.place(range(0), 0)
    check.assertIsInstance(empty, tuple)
    check.assertEqual(len(empty), 0)
    check.assertEqual(arenaplan.place(((1, 4, 0, 1), (3, 1, 0, 1)), 5), (4, 0))
    unit = (1, 1, 0, 1)
    for count in (512, 513, 632, 633):
        rows = list(itertools.repeat(unit, count))
        check.assertEqual(arenaplan.place(rows, count), tuple(range(count)))
        check.assertIsNone(arenaplan.place(rows, (count - 1)))
    limit = 9223372036854775807
    check.assertEqual(arenaplan.place((unit, ((limit - 1), 1, 0, limit)), limit), ((limit - 1), 0))
    check.assertRaises(builtins.OverflowError, arenaplan.place, pipeline, (limit + 1))
    check.assertRaises(builtins.OverflowError, arenaplan.place, (unit, ((limit + 1), 1, 0, 1)), 1)
    check.assertRaises(builtins.ValueError, arenaplan.place, empty, (-1))
    for invalid in ((0, 1, 0, 1), (1, 0, 0, 1), (1, 1, 2, 2), (1, 1, (-1), 1)):
        check.assertRaises(builtins.ValueError, arenaplan.place, (unit, invalid), 1)
    check.assertRaises(builtins.TypeError, arenaplan.place, (unit, (1, 1, 0)), 1)
    check.assertRaises(builtins.TypeError, arenaplan.place, (unit, None), 1)


if __name__ == "__main__":
    Main()

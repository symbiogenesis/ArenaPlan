# SPDX-License-Identifier: Apache-2.0
"""Smoke test the installed CPython extension from outside the source tree."""

from importlib.machinery import EXTENSION_SUFFIXES

import arenaplan

assert arenaplan.__file__.endswith(tuple(EXTENSION_SUFFIXES))
place = arenaplan.place
pipeline = [(4, 1, 0, 2), (3, 1, 1, 3), (2, 1, 2, 4)]
assert place(pipeline, capacity=7) == (0, 4, 0)
assert place(pipeline, 6) is None
assert place([], 0) == ()
assert place([(1, 4, 0, 1), (3, 1, 0, 1)], 5) == (4, 0)
assert place([(1, 1, 0, 1)] * 513, 513) == tuple(range(513))
assert place([(1, 1, 0, 1)] * 633, 633) == tuple(range(633))

for rows, limit, error in (
    ([], -1, ValueError),
    ([(1, 0, 0, 1)], 1, ValueError),
    ([(1, 1, 2, 2)], 1, ValueError),
    ([(1, 1, -1, 1)], 1, ValueError),
    ([(2**63, 1, 0, 1)], 1, OverflowError),
    ([(1, 1, 0)], 1, TypeError),
    ([None], 1, TypeError),
):
    try:
        place(rows, limit)
    except error:
        continue
    raise AssertionError((rows, limit, error))

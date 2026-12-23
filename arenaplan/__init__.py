# SPDX-License-Identifier: Apache-2.0
"""Checked static memory planning for bounded workloads."""

# Load the built-in search engine with the public planner. The first
# solve then needs no file I/O for interval placement or greedy search.
from . import _search as _search
from .core import (
    Buffer,
    Candidate,
    Instance,
    Placement,
    PlannerError,
    Pool,
    UnsupportedError,
    certify_placement,
    check_placement,
    instance_digest,
    parse_instance,
    plan,
    pool_heights,
    solve,
    verify_evidence,
)
from .reuse import reuse_cost
from .structure import TwoStackCandidate

__all__ = [
    "Buffer", "Candidate", "Instance", "Placement", "PlannerError", "Pool",
    "TwoStackCandidate", "UnsupportedError", "certify_placement", "check_placement",
    "instance_digest", "parse_instance", "plan", "pool_heights", "reuse_cost", "solve", "verify_evidence",
]

# SPDX-License-Identifier: Apache-2.0
"""Opt-in native CLI controls. No executable is discovered from report data."""

import argparse
from dataclasses import asdict
from pathlib import Path
from typing import Any

from . import certificates, core
lazy from . import idealloc

_DEFAULT_LIMITS = frozendict(asdict(certificates.DEFAULT_LIMITS))
LRAT = frozenset({"certify-lrat", "replay-lrat"})
PLANNERS = frozenset({"plan", "solve"})
OPTIONS = frozendict({
    "idealloc": PLANNERS, "idealloc_sha256": PLANNERS, "iterations": PLANNERS,
    "native_output": PLANNERS | LRAT, "native_timeout": PLANNERS | LRAT,
    "cadical": LRAT, "lrat_checker": LRAT, "proof": frozenset({"certify-lrat"}),
    "conflict_budget": frozenset({"certify-lrat"}),
    **dict.fromkeys(_DEFAULT_LIMITS, LRAT),
})


def add_options(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("optional native tools")
    group.add_argument("--idealloc", type=Path, help="reviewed idealloc bridge executable")
    group.add_argument("--idealloc-sha256", help="expected bridge SHA-256")
    group.add_argument("--iterations", type=int, help="idealloc iterations (1..100, default 1)")
    group.add_argument("--native-timeout", type=int, help="seconds per native process (default 30)")
    group.add_argument("--native-output", type=Path, help="native workspace, required for LRAT")
    group.add_argument("--cadical", type=Path, help="CaDiCaL executable (identity only for replay)")
    group.add_argument("--lrat-checker", type=Path, help="trusted binary LRAT checker executable")
    group.add_argument("--proof", type=Path, help="supply an existing binary LRAT proof instead of CaDiCaL")
    group.add_argument("--conflict-budget", type=int, help="CaDiCaL conflict limit (default 10000)")
    for name, value in _DEFAULT_LIMITS.items():
        group.add_argument("--" + name.replace("_", "-"), type=int, help=f"LRAT limit (default {value})")


def validate(args: argparse.Namespace) -> None:
    if args.action in PLANNERS:
        if args.idealloc is None:
            if any(getattr(args, name) is not None for name in OPTIONS if args.action in OPTIONS[name]):
                raise ValueError("native options require --idealloc")
            return
        digest = args.idealloc_sha256 or ""
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest.lower()):
            raise ValueError("--idealloc requires --idealloc-sha256 with 64 hex digits")
        if args.iterations is not None and not 1 <= args.iterations <= 100:
            raise ValueError("--iterations must be in 1..100")
        if args.native_timeout is not None and not 1 <= args.native_timeout <= 300:
            raise ValueError("--native-timeout must be in 1..300 for idealloc")
    if args.action not in LRAT:
        return
    if args.native_output is None or args.lrat_checker is None:
        raise ValueError("LRAT requires --native-output and --lrat-checker")
    if args.action == "certify-lrat":
        if (args.cadical is None) == (args.proof is None):
            raise ValueError("certify-lrat requires exactly one of --cadical and --proof")
        if len(args.candidate) > 1:
            raise ValueError("certify-lrat accepts at most one --candidate")
        if args.conflict_budget is not None and (args.proof is not None or args.conflict_budget < 0):
            raise ValueError("--conflict-budget requires --cadical and a nonnegative value")
    elif args.evidence is None:
        raise ValueError("replay-lrat requires --evidence")
    for name in (*_DEFAULT_LIMITS, "native_timeout"):
        value = getattr(args, name)
        if value is not None and not 1 <= value <= core.MAX_INTEGER:
            raise ValueError(f"--{name.replace('_', '-')} must be positive")


def bridge(args: argparse.Namespace) -> idealloc.IdeallocCandidate | None:
    if args.idealloc is None:
        return None
    return idealloc.IdeallocCandidate(args.idealloc, args.idealloc_sha256.lower(),
                                      args.native_output or Path("build/idealloc"),
                                      timeout=args.native_timeout or 30, iterations=args.iterations or 1)


def run_lrat(args: argparse.Namespace, instance: core.Instance, inputs: dict[str, str],
             payload: object, pool_limits: dict[str, int] | None) -> dict[str, Any]:
    backend = certificates.Backend.from_executables(
        args.native_output, checker=args.lrat_checker, producer=args.cadical)
    limits = certificates.Limits(**{key: getattr(args, key) or value for key, value in _DEFAULT_LIMITS.items()})
    timeout = args.native_timeout or 30
    if args.action == "replay-lrat":
        return certificates.replay(instance, payload, backend, limits=limits, timeout=timeout, input_sha256=inputs)
    if args.candidate:
        # A saved plan is a source of offsets only. Never take bounds or
        # executable locations from the candidate's evidence.
        if isinstance(payload, dict):
            payload = payload.get("placement")
        if not isinstance(payload, list):
            raise ValueError("--candidate requires a placement array or result containing one")
    return certificates.certify(
        instance, payload, backend, certificate_path=args.proof, pool_limits=pool_limits, limits=limits,
        conflict_budget=10000 if args.conflict_budget is None else args.conflict_budget,
        timeout=timeout, input_sha256=inputs)

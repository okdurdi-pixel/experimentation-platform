"""Consistent-hash bucketing: sticky, uniform, rollout-monotonic.

Assignment must satisfy three properties, all property-tested:

  STICKY    same (experiment, unit) -> same bucket, forever, on any
            machine. Achieved with SHA-256 over a namespaced string;
            Python's built-in hash() is salted per process and must
            never be used for assignment.
  UNIFORM   buckets spread evenly over [0, 10000) so a 10% rollout
            really is ~10% of units.
  MONOTONIC raising a rollout percentage only ever *adds* units:
            bucket < pct*100, so nobody who was in falls out when
            the ramp goes 5% -> 10% -> 50%. Lowering it removes the
            most-recently-added units first, deterministically.

Salt/versioning: including a version in the namespace lets an
experiment be re-randomised deliberately (new salt = new assignment),
never accidentally.
"""
from __future__ import annotations

import hashlib
from collections.abc import Sequence

BUCKETS = 10_000  # basis points: 0.01% rollout granularity


def bucket(namespace: str, unit_id: str, version: int = 1) -> int:
    """Deterministic bucket in [0, BUCKETS) for a unit in a namespace."""
    if not namespace or not str(unit_id):
        raise ValueError("namespace and unit_id are required")
    key = f"{namespace}:v{version}:{unit_id}".encode()
    digest = hashlib.sha256(key).digest()
    # First 8 bytes as an integer: uniform over 2^64, modulo bias at
    # 10000 buckets is below 1e-15 and irrelevant; documented anyway.
    return int.from_bytes(digest[:8], "big") % BUCKETS


def in_rollout(namespace: str, unit_id: str, pct: float,
               version: int = 1) -> bool:
    """True if the unit is inside a pct% rollout (0..100)."""
    if not 0.0 <= pct <= 100.0:
        raise ValueError("rollout pct must be in [0, 100]")
    return bucket(namespace, unit_id, version) < pct * (BUCKETS / 100.0)


def assign_variant(namespace: str, unit_id: str,
                   variants: Sequence[tuple[str, float]],
                   version: int = 1) -> str:
    """Weighted variant assignment. Weights need not sum to 1; they
    are normalised. Zero-weight variants are never assigned."""
    if not variants:
        raise ValueError("at least one variant is required")
    total = sum(w for _n, w in variants)
    if total <= 0 or any(w < 0 for _n, w in variants):
        raise ValueError("variant weights must be non-negative with positive sum")
    point = bucket(namespace, unit_id, version) / BUCKETS  # [0, 1)
    cumulative = 0.0
    for name, weight in variants:
        cumulative += weight / total
        if point < cumulative:
            return name
    return variants[-1][0]  # float-rounding guard at point ~= 1

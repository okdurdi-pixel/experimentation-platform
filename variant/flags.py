"""Feature flags: targeting rules, gradual rollouts, layers.

Evaluation order (first match wins, fully explainable):
  1. Kill switch (flag disabled -> default value, reason "disabled")
  2. Explicit allow/deny lists by unit id
  3. Targeting rules over context attributes (eq/neq/in/gt/lt/gte/lte/
     contains), each rule serving a value to matching units, optionally
     at a percentage rollout within the rule
  4. Layer gate: if the flag belongs to a mutual-exclusion layer, the
     unit must fall inside this flag's slice of the layer, otherwise
     it gets the default — this is what stops two experiments on the
     same surface from contaminating each other
  5. Percentage rollout of the flag's on-value
  6. Default

Every evaluation returns the reason, because "why did this user see
that?" is the first question in every flag incident.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .bucketing import BUCKETS, bucket, in_rollout

Context = dict[str, Any]

_OPS = {
    "eq": lambda a, b: a == b,
    "neq": lambda a, b: a != b,
    "in": lambda a, b: a in b,
    "not_in": lambda a, b: a not in b,
    "gt": lambda a, b: a is not None and a > b,
    "lt": lambda a, b: a is not None and a < b,
    "gte": lambda a, b: a is not None and a >= b,
    "lte": lambda a, b: a is not None and a <= b,
    "contains": lambda a, b: a is not None and b in a,
    "exists": lambda a, b: a is not None,
}


@dataclass(frozen=True)
class Rule:
    attribute: str
    op: str
    value: Any
    serve: Any
    rollout_pct: float = 100.0   # % of matching units that get `serve`

    def __post_init__(self):
        if self.op not in _OPS:
            raise ValueError(f"unknown rule op {self.op!r}; valid: {sorted(_OPS)}")
        if not 0.0 <= self.rollout_pct <= 100.0:
            raise ValueError("rule rollout_pct must be in [0, 100]")

    def matches(self, context: Context) -> bool:
        return _OPS[self.op](context.get(self.attribute), self.value)


@dataclass
class Layer:
    """Mutual-exclusion layer: flags claim non-overlapping slices of
    the layer's bucket space. Slices are allocated in registration
    order and never move, so adding a flag cannot reshuffle units
    already in another experiment."""
    name: str
    _allocations: dict[str, tuple[int, int]] = field(default_factory=dict)
    _next: int = 0

    def allocate(self, flag_key: str, pct: float) -> tuple[int, int]:
        if flag_key in self._allocations:
            return self._allocations[flag_key]
        width = round(pct * BUCKETS / 100.0)
        if width <= 0:
            raise ValueError("layer allocation must be > 0%")
        if self._next + width > BUCKETS:
            raise ValueError(
                f"layer {self.name} exhausted: {self._next / 100:.1f}% used, "
                f"cannot allocate {pct}%")
        span = (self._next, self._next + width)
        self._allocations[flag_key] = span
        self._next += width
        return span

    def span(self, flag_key: str) -> Optional[tuple[int, int]]:
        return self._allocations.get(flag_key)

    @property
    def used_pct(self) -> float:
        return self._next / 100.0

    def contains(self, flag_key: str, unit_id: str) -> bool:
        span = self._allocations.get(flag_key)
        if span is None:
            return False
        b = bucket(f"layer:{self.name}", unit_id)
        return span[0] <= b < span[1]


@dataclass
class Flag:
    key: str
    default: Any = False
    on_value: Any = True
    enabled: bool = True
    rollout_pct: float = 0.0
    rules: list[Rule] = field(default_factory=list)
    allowlist: set[str] = field(default_factory=set)
    denylist: set[str] = field(default_factory=set)
    layer: Optional[Layer] = None
    layer_pct: float = 0.0       # slice size when in a layer
    version: int = 1
    description: str = ""

    def __post_init__(self):
        if not 0.0 <= self.rollout_pct <= 100.0:
            raise ValueError("rollout_pct must be in [0, 100]")
        if self.layer is not None:
            if self.layer_pct <= 0:
                raise ValueError("layer_pct required when flag is in a layer")
            self.layer.allocate(self.key, self.layer_pct)


@dataclass(frozen=True)
class Evaluation:
    flag_key: str
    unit_id: str
    value: Any
    reason: str        # disabled|allowlist|denylist|rule|layer_excluded|rollout|default
    bucket: int


def evaluate(flag: Flag, unit_id: str, context: Optional[Context] = None) -> Evaluation:
    ctx = context or {}
    b = bucket(f"flag:{flag.key}", unit_id, flag.version)
    if not flag.enabled:
        return Evaluation(flag.key, unit_id, flag.default, "disabled", b)
    if unit_id in flag.denylist:
        return Evaluation(flag.key, unit_id, flag.default, "denylist", b)
    if unit_id in flag.allowlist:
        return Evaluation(flag.key, unit_id, flag.on_value, "allowlist", b)
    for i, rule in enumerate(flag.rules):
        if rule.matches(ctx):
            if in_rollout(f"flag:{flag.key}:rule{i}", unit_id,
                          rule.rollout_pct, flag.version):
                return Evaluation(flag.key, unit_id, rule.serve, "rule", b)
            return Evaluation(flag.key, unit_id, flag.default, "rule_rollout_miss", b)
    if flag.layer is not None and not flag.layer.contains(flag.key, unit_id):
        return Evaluation(flag.key, unit_id, flag.default, "layer_excluded", b)
    # Reuse the bucket computed above instead of hashing a second time;
    # this is exactly in_rollout's membership test.
    if b < flag.rollout_pct * (BUCKETS / 100.0):
        return Evaluation(flag.key, unit_id, flag.on_value, "rollout", b)
    return Evaluation(flag.key, unit_id, flag.default, "default", b)


class FlagRegistry:
    """In-memory registry with validation and bulk evaluation."""

    def __init__(self):
        self._flags: dict[str, Flag] = {}

    def register(self, flag: Flag) -> Flag:
        if flag.key in self._flags:
            raise ValueError(f"flag {flag.key} already registered")
        self._flags[flag.key] = flag
        return flag

    def get(self, key: str) -> Flag:
        try:
            return self._flags[key]
        except KeyError:
            raise KeyError(f"unknown flag {key!r}") from None

    def evaluate(self, key: str, unit_id: str,
                 context: Optional[Context] = None) -> Evaluation:
        return evaluate(self.get(key), unit_id, context)

    def evaluate_all(self, unit_id: str,
                     context: Optional[Context] = None) -> dict[str, Evaluation]:
        return {k: evaluate(f, unit_id, context) for k, f in self._flags.items()}

    def set_rollout(self, key: str, pct: float) -> None:
        if not 0.0 <= pct <= 100.0:
            raise ValueError("rollout pct must be in [0, 100]")
        self.get(key).rollout_pct = pct

    def kill(self, key: str) -> None:
        self.get(key).enabled = False

    def __len__(self) -> int:
        return len(self._flags)

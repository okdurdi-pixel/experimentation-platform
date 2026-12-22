"""Experiment lifecycle: assignment, guardrails, auto-stop, verdicts.

An experiment ties the pieces together:
  * assignment goes through a mutual-exclusion layer (optional) and
    weighted variant bucketing, so a unit's arm is stable;
  * a primary metric is judged with the two-proportion z-test, but
    interim looks must clear the O'Brien-Fleming boundary for the
    information fraction reached — the peeking guard;
  * guardrail metrics (error rate, latency, revenue...) have hard
    thresholds; breaching one in the bad direction with statistical
    confidence triggers auto-stop regardless of the primary metric.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Optional

from .bucketing import assign_variant
from .flags import Layer
from .stats import (ZTestResult, required_sample_size,
                    sequential_boundary, two_proportion_ztest)


class ExperimentStatus(enum.Enum):
    DRAFT = "draft"
    RUNNING = "running"
    STOPPED_GUARDRAIL = "stopped_guardrail"
    CONCLUDED = "concluded"


@dataclass
class ArmStats:
    n: int = 0
    conversions: int = 0
    guardrail_events: dict[str, int] = field(default_factory=dict)

    def record(self, converted: bool,
               guardrails: Optional[dict[str, bool]] = None) -> None:
        self.n += 1
        self.conversions += 1 if converted else 0
        for name, hit in (guardrails or {}).items():
            self.guardrail_events[name] = (
                self.guardrail_events.get(name, 0) + (1 if hit else 0))

    @property
    def rate(self) -> float:
        return self.conversions / self.n if self.n else 0.0


@dataclass(frozen=True)
class Guardrail:
    """A metric that must not get worse. `max_relative_harm` is the
    tolerated relative increase (for lower-is-better metrics such as
    error rate); breach requires both exceeding it and p < alpha."""
    name: str
    max_relative_harm: float = 0.05
    alpha: float = 0.05


@dataclass
class ExperimentVerdict:
    status: ExperimentStatus
    primary: Optional[ZTestResult]
    info_fraction: float
    boundary_z: float
    significant_now: bool
    guardrail_breaches: list[str]
    recommendation: str


@dataclass
class Experiment:
    key: str
    variants: list[tuple[str, float]] = field(
        default_factory=lambda: [("control", 0.5), ("treatment", 0.5)])
    baseline_rate: float = 0.10
    mde_relative: float = 0.05
    alpha: float = 0.05
    power: float = 0.8
    layer: Optional[Layer] = None
    layer_pct: float = 0.0
    guardrails: list[Guardrail] = field(default_factory=list)
    status: ExperimentStatus = ExperimentStatus.DRAFT
    arms: dict[str, ArmStats] = field(init=False)

    def __post_init__(self):
        names = [n for n, _w in self.variants]
        if len(names) < 2 or "control" not in names:
            raise ValueError("experiment needs >= 2 variants incl. 'control'")
        self.arms = {n: ArmStats() for n in names}
        if self.layer is not None:
            if self.layer_pct <= 0:
                raise ValueError("layer_pct required with a layer")
            self.layer.allocate(f"exp:{self.key}", self.layer_pct)
        # Planned per-arm sample size from the power calculation; the
        # peeking guard's information fraction is measured against it.
        self.planned_n_per_arm = required_sample_size(
            self.baseline_rate, self.mde_relative, self.alpha, self.power)

    # -- lifecycle ------------------------------------------------------
    def start(self) -> None:
        if self.status is not ExperimentStatus.DRAFT:
            raise RuntimeError(f"cannot start from {self.status.value}")
        self.status = ExperimentStatus.RUNNING

    def assign(self, unit_id: str) -> Optional[str]:
        """Variant for a unit, or None if outside the layer slice."""
        if self.layer is not None and not self.layer.contains(
                f"exp:{self.key}", unit_id):
            return None
        return assign_variant(f"exp:{self.key}", unit_id, self.variants)

    def record(self, unit_id: str, converted: bool,
               guardrails: Optional[dict[str, bool]] = None) -> Optional[str]:
        if self.status is not ExperimentStatus.RUNNING:
            raise RuntimeError(f"experiment is {self.status.value}, not running")
        arm = self.assign(unit_id)
        if arm is None:
            return None
        self.arms[arm].record(converted, guardrails)
        return arm

    # -- analysis ---------------------------------------------------------
    @property
    def info_fraction(self) -> float:
        smallest = min(a.n for a in self.arms.values())
        return min(1.0, smallest / self.planned_n_per_arm) if self.planned_n_per_arm else 1.0

    def _guardrail_breaches(self, treatment: str) -> list[str]:
        breaches = []
        control, treat = self.arms["control"], self.arms[treatment]
        for g in self.guardrails:
            c_events = control.guardrail_events.get(g.name, 0)
            t_events = treat.guardrail_events.get(g.name, 0)
            if control.n == 0 or treat.n == 0:
                continue
            result = two_proportion_ztest(c_events, control.n,
                                          t_events, treat.n, alpha=g.alpha)
            if (result.relative_lift > g.max_relative_harm
                    and result.p_value < g.alpha and result.absolute_lift > 0):
                breaches.append(
                    f"{g.name}: {result.control_rate:.4%} -> "
                    f"{result.treatment_rate:.4%} "
                    f"({result.relative_lift:+.1%} rel, p={result.p_value:.4g})")
        return breaches

    def analyse(self, treatment: str = "treatment") -> ExperimentVerdict:
        if treatment not in self.arms or treatment == "control":
            raise ValueError("treatment must be a non-control variant")
        control, treat = self.arms["control"], self.arms[treatment]
        breaches = self._guardrail_breaches(treatment)
        frac = max(self.info_fraction, 1e-9)
        boundary = sequential_boundary(frac, self.alpha)
        if control.n == 0 or treat.n == 0:
            return ExperimentVerdict(self.status, None, frac, boundary,
                                     False, breaches, "no data yet")
        primary = two_proportion_ztest(control.conversions, control.n,
                                       treat.conversions, treat.n,
                                       alpha=self.alpha)
        significant_now = abs(primary.z) >= boundary
        if breaches and self.status is ExperimentStatus.RUNNING:
            self.status = ExperimentStatus.STOPPED_GUARDRAIL
            rec = "AUTO-STOP: guardrail breach; roll back treatment"
        elif significant_now and primary.absolute_lift > 0:
            rec = ("significant at the sequential boundary; "
                   "safe to ship treatment")
        elif significant_now:
            rec = "significant negative effect; do not ship"
        elif frac >= 1.0:
            rec = "planned sample reached without significance; inconclusive"
        else:
            rec = (f"keep running: {frac:.0%} of planned sample, "
                   f"need |z| >= {boundary:.2f} at this look")
        return ExperimentVerdict(self.status, primary, frac, boundary,
                                 significant_now, breaches, rec)

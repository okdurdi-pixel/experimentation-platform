# Variant architecture

Variant is the in-process core of a feature-flag and experimentation
platform: deterministic bucketing, flag evaluation with targeting and
mutual-exclusion layers, experiment lifecycle with guardrails, and
statistics implemented from scratch. It models the semantics a
production deployment would distribute via an SDK and a config service.

## Components

| Module | Responsibility |
|---|---|
| `variant/bucketing.py` | SHA-256 consistent-hash buckets, rollout membership, weighted variant assignment |
| `variant/flags.py` | `Flag`, `Rule`, `Layer` (mutual exclusion), `evaluate`, `FlagRegistry` |
| `variant/stats.py` | Normal CDF/PDF/PPF, two-proportion z-test, O'Brien-Fleming spending, power/sample size, CUPED |
| `variant/experiment.py` | `Experiment` lifecycle, assignment, guardrail checks, auto-stop, verdicts |

## Evaluation flow

```mermaid
flowchart TD
    A[Unit + context] --> B{Flag enabled?}
    B -- no --> D1[Default · disabled]
    B -- yes --> C{On deny/allow list?}
    C -- deny --> D2[Default · denylist]
    C -- allow --> O1[On value · allowlist]
    C -- neither --> R{Targeting rule matches?}
    R -- yes --> R2{Inside rule rollout?}
    R2 -- yes --> O2[Rule value · rule]
    R2 -- no --> D3[Default · rule_rollout_miss]
    R -- no --> L{Inside layer slice?}
    L -- no --> D4[Default · layer_excluded]
    L -- yes / no layer --> P{Bucket inside rollout %?}
    P -- yes --> O3[On value · rollout]
    P -- no --> D5[Default · default]
```

Every outcome carries its reason string; "why did this unit see that
value" is answerable from the `Evaluation` alone.

## Bucketing contract

`bucket(namespace, unit_id, version)` is SHA-256 over
`"{namespace}:v{version}:{unit_id}"`, first 8 bytes modulo 10,000.
Three properties are property-tested:

- **Sticky** — same inputs, same bucket, any process or machine.
  (Python's `hash()` is salted per process and is never used.)
- **Uniform** — rollout fractions match the configured percentage
  within binomial noise over 20,000 units.
- **Monotonic** — membership is `bucket < pct * 100`, so raising a
  ramp only adds units; lowering removes the most recent first.

The version component makes re-randomisation an explicit act (bump
the version) rather than an accident of a config edit.

## Layers

A `Layer` owns the 10,000-bucket space for one surface. Flags and
experiments allocate non-overlapping slices in registration order;
allocations never move, so adding an experiment cannot reshuffle
units in an existing one. Exhaustion is an error at registration
time, not a silent overlap. A unit hashes once per layer
(`layer:{name}` namespace) and belongs to at most one slice — the
mutual-exclusion property is tested over 20,000 units.

## Statistics

Everything derives from two primitives: `normal_cdf` (via `math.erf`)
and `normal_ppf` (Acklam's rational approximation plus one Halley
refinement against the CDF). On top:

- **Two-proportion z-test** — pooled SE for the statistic, unpooled
  SE for the confidence interval.
- **Sequential boundary** — Lan-DeMets O'Brien-Fleming alpha
  spending; the critical |z| at an interim look given the information
  fraction (data collected vs planned).
- **Power / sample size** — normal approximation for two proportions,
  equal allocation; `achieved_power` inverts `required_sample_size`.
- **CUPED** — covariate adjustment using a pre-experiment metric;
  theta from pooled covariance, variance reduction reported.

## Experiment lifecycle

`DRAFT -> RUNNING -> CONCLUDED`, with `STOPPED_GUARDRAIL` reachable
from `RUNNING` when analysis finds a guardrail breach. The planned
per-arm sample size comes from the power calculation at construction,
so the information fraction — and therefore the peeking guard — is
anchored to the plan, not to whenever someone looks. Guardrail
breach requires both relative harm beyond tolerance and statistical
significance, so noise alone cannot stop an experiment.

## What is intentionally not here

No SDK transport, no config distribution, no event pipeline, no
identity resolution. Those are deployment concerns; README.md maps
each component to its production counterpart.

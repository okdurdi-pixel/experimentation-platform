# Variant — feature flags and experimentation core

[![CI](https://github.com/okdurdi-pixel/experimentation-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/okdurdi-pixel/experimentation-platform/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
![License](https://img.shields.io/badge/license-MIT-lightgrey)

Variant is the in-process core of a feature-flag and A/B
experimentation platform: consistent-hash bucketing with sticky
assignment, gradual rollouts, targeting rules, mutual-exclusion
layers, and experiment statistics implemented from scratch —
two-proportion z-test, O'Brien-Fleming sequential testing (the
peeking guard), power/sample-size calculation, CUPED variance
reduction, and guardrail metrics with auto-stop.

No scipy, no numpy: the normal CDF comes from `math.erf`, the
inverse CDF from Acklam's approximation with a Halley refinement,
and every other formula is derived in the open and pinned by
known-value tests.

## Why this exists

Experimentation platforms fail in predictable ways:

- Assignment uses a per-process salted hash, so users reshuffle
  between variants on every deploy and the experiment is garbage.
- A rollout ramp from 10% to 25% evicts some of the original 10%,
  confounding the ramp with a population change.
- Two experiments on the same surface overlap, contaminating both.
- Someone checks p < 0.05 every morning and stops at the first
  "significant" day — inflating false positives several-fold.
- The primary metric improves while error rate triples, and nobody
  stops the experiment because guardrails were a dashboard, not a rule.
- Sample size is guessed, so the test runs for weeks and still
  cannot detect the effect it was built for.

Variant makes each of these a named, tested mechanism: SHA-256
bucketing (sticky, uniform, monotonic), append-only layer slices,
alpha-spending boundaries for interim looks, guardrail auto-stop,
and power calculations anchored to the experiment plan.

## What it does

| Capability | Where | Notes |
|---|---|---|
| Consistent-hash bucketing | `variant/bucketing.py` | SHA-256, 10,000 buckets, sticky/uniform/monotonic |
| Gradual rollouts | `variant/bucketing.py`, `flags.py` | Basis-point granularity; raising never evicts |
| Targeting rules | `variant/flags.py` | eq/neq/in/gt/lt/gte/lte/contains/exists, per-rule rollout |
| Mutual-exclusion layers | `variant/flags.py` | Append-only slices; never in two experiments at once |
| Flag evaluation | `variant/flags.py` | Kill switch, allow/deny lists, reason on every result |
| Z-test | `variant/stats.py` | Pooled SE for the test, unpooled for the CI |
| Sequential testing | `variant/stats.py` | Lan-DeMets O'Brien-Fleming spending boundary |
| Power / sample size | `variant/stats.py` | Normal approximation, invertible pair of functions |
| CUPED | `variant/stats.py` | Pre-experiment covariate adjustment, variance reduction reported |
| Guardrails + auto-stop | `variant/experiment.py` | Harm beyond tolerance + significance stops the experiment |

## Architecture

```mermaid
flowchart LR
    CFG[Flag / experiment config] --> REG[FlagRegistry]
    UNIT[Unit + context] --> EVAL[evaluate]
    REG --> EVAL
    EVAL --> BUCKET[SHA-256 bucketing]
    EVAL --> LAYER[Layer slice check]
    EVAL --> OUT[Value + reason]
    EXP[Experiment] --> ASSIGN[Variant assignment]
    ASSIGN --> BUCKET
    EXP --> STATS[Stats: z-test, OBF boundary, CUPED]
    EXP --> GUARD[Guardrail checks]
    GUARD -->|breach| STOP[Auto-stop]
```

Flag evaluation order (first match wins, always with a reason):

```mermaid
sequenceDiagram
    participant App
    participant F as evaluate(flag, unit, context)
    App->>F: unit_id, {country: US, plan: free}
    F->>F: kill switch? allow/deny lists?
    F->>F: targeting rules match?
    F->>F: inside layer slice (if any)?
    F->>F: bucket < rollout% x 100?
    F-->>App: Evaluation(value, reason, bucket)
```

Design rationale is in [docs/DECISIONS.md](docs/DECISIONS.md);
component boundaries and invariants are in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quickstart

Requires Python 3.10+. There is nothing to install.

```bash
git clone https://github.com/okdurdi-pixel/experimentation-platform.git
cd experimentation-platform
python3 demo.py
python3 -m unittest discover -s tests -v
```

Or with Make / Docker:

```bash
make test
make demo
docker build -t variant . && docker run --rm variant
```

The interactive demo in `web/index.html` is a single self-contained
file — open it in a browser. It runs the same bucketing, flag
evaluation, z-test, power, and sequential-boundary logic in
JavaScript (FNV-1a stands in for SHA-256 in the browser; the
semantics are identical and the substitution is labelled on the page).

## Using the library

```python
from variant import Flag, FlagRegistry, Rule

reg = FlagRegistry()
reg.register(Flag("new_checkout", rollout_pct=10, rules=[
    Rule("country", "eq", "IN", serve=True),
    Rule("plan", "eq", "enterprise", serve=True),
]))

ev = reg.evaluate("new_checkout", "user-42", {"country": "US", "plan": "free"})
ev.value, ev.reason, ev.bucket   # e.g. (False, 'default', 7312)

reg.set_rollout("new_checkout", 25)  # monotonic: nobody already in falls out
reg.kill("new_checkout")             # kill switch beats everything
```

Experiments with a power-anchored plan and guardrails:

```python
from variant import Experiment, Guardrail

exp = Experiment("pricing-test", baseline_rate=0.10, mde_relative=0.10,
                 guardrails=[Guardrail("error", max_relative_harm=0.05)])
exp.planned_n_per_arm   # from the power calculation, not a guess
exp.start()
arm = exp.assign("user-42")          # 'control' | 'treatment' | None (layer)
exp.record("user-42", converted=True, guardrails={"error": False})

verdict = exp.analyse()
verdict.primary          # ZTestResult: lift, z, p, CI
verdict.significant_now  # judged against the OBF boundary, not raw p
verdict.recommendation   # human-readable next step
```

Statistics primitives, usable standalone:

```python
from variant import (two_proportion_ztest, required_sample_size,
                     sequential_boundary, cuped_adjust)

required_sample_size(0.10, 0.05)        # 57763 per arm
sequential_boundary(0.5)                # |z| needed at 50% of planned data
two_proportion_ztest(1024, 10000, 1150, 10000).summary()
```

## Demo output

Real captured output of `python3 demo.py` (deterministic; seeded
synthetic data):

```text
== 1. Feature flag: targeting + gradual rollout ==
  user-1 {'country': 'IN'} -> True (rule, bucket=5795)
  user-2 {'country': 'US', 'plan': 'free'} -> False (default, bucket=5537)
  user-3 {'country': 'US', 'plan': 'enterprise'} -> True (rule, bucket=750)
  rollout  10% -> 10.38% of 10,000 units on
  rollout  25% -> 25.04% of 10,000 units on
  rollout  50% -> 50.06% of 10,000 units on

== 2. Mutual-exclusion layer ==
  layer used=40%  in A=1962  in both=0

== 3. Power / sample size ==
  baseline=10%, MDE=+5% relative, alpha=0.05, power=0.8 -> n/arm=57,763
  achieved power at n/arm=20,000: 0.378

== 4. Two-proportion z-test ==
  control=10.2400% treatment=11.5000% lift=+1.2600% (+12.30% rel) z=2.862 p=0.004205 CI=[+0.3974%, +2.1226%]  significant=True

== 5. Sequential boundary (peeking guard) ==
  info= 10%  need |z| >= 6.99
  info= 25%  need |z| >= 4.33
  info= 50%  need |z| >= 2.96
  info= 75%  need |z| >= 2.34
  info=100%  need |z| >= 1.96

== 6. CUPED variance reduction ==
  theta=0.806 corr=0.843 variance reduction=71.0%
  raw lift=+0.492  CUPED lift=+0.491 (true lift +0.500)

== 7. Experiment with guardrail auto-stop ==
  planned n/arm=14,751
  primary: control=10.0000% treatment=11.6000% lift=+1.6000% (+16.00% rel) z=2.577 p=0.009952 CI=[+0.3837%, +2.8163%]
  info=34% boundary |z|>=3.68 significant_now=False
  guardrail breaches: ['error: 1.0000% -> 3.2000% (+220.0% rel, p=1.688e-14)']
  status=stopped_guardrail  -> AUTO-STOP: guardrail breach; roll back treatment
```

Note section 7: the primary metric is nominally significant
(p = 0.010) but does not clear the sequential boundary at 34% of
planned data — and the guardrail breach stops the experiment anyway.
Both protections firing correctly is the point of the platform.

## Correctness properties (tested, not just claimed)

29 unit tests, including property and known-value tests:

- **Sticky / uniform / monotonic bucketing** over 20,000 units:
  rollout fractions within binomial noise; raising a ramp never
  evicts; namespaces independent; version bump re-randomises.
- **Mutual exclusion:** over 20,000 units, zero are in two
  experiments sharing a layer; slice sizes match allocation.
- **Known-value numerics:** Phi(1.959964) = 0.975,
  Phi^-1(0.001) = -3.090232, CDF/PPF round-trip to 1e-9.
- **Z-test by hand:** 100/1000 vs 130/1000 gives z ≈ 2.10,
  p ≈ 0.036; degenerate all-zero arms give p = 1, not a crash.
- **Sequential boundary:** strictly decreasing in information
  fraction, ≈1.96 at the final look, almost no alpha spent early.
- **Power inversion:** `achieved_power` at the required n returns
  the target power; smaller MDE requires larger n.
- **CUPED:** recovers theta ≈ 0.8 and the true lift on synthetic
  data with known correlation; no reduction for an uncorrelated
  covariate; zero-variance covariate rejected.
- **Peeking guard:** nominal p < 0.05 on 1% of planned data still
  yields "keep running".
- **Guardrails:** breach auto-stops and blocks further recording;
  within-tolerance movement does not.

## Local benchmark

Single run on the development VM (shared CPU, Python 3.12.3,
x86_64) — indicative of relative costs, not a performance claim.

| Operation | Workload | Time |
|---|---|---|
| Bucket + rollout check | 50,000 units | 0.51 s |
| Flag evaluate (1 rule + rollout) | 50,000 units | 1.18 s |
| Two-proportion z-test | 10,000 calls | 0.22 s |

Hashing dominates evaluation cost, which is why `evaluate` computes
the bucket once and reuses it for the rollout test. In production
the same evaluation runs in an SDK close to the application, with
config cached locally — the per-evaluation cost here is the honest
in-process number.

## Trade-offs

| Decision | Chosen | Alternative | Why |
|---|---|---|---|
| Hash | SHA-256, namespaced + versioned | Python `hash()`, CRC32 | Stable across processes; explicit re-randomisation |
| Buckets | 10,000 (0.01%) | 100 (1%) | Canary rollouts and fine layer slices |
| Layer slices | Append-only, never move | Re-slice on change | Running experiments must not reshuffle |
| Stats | From scratch, stdlib | scipy | Formulas are the product; auditable, zero install |
| Peeking | O'Brien-Fleming spending | Fixed p < 0.05, or ban peeking | Teams will peek; make it statistically safe |
| Guardrail stop | Harm + significance | Either alone | Noise must not stop; trivial harm must not either |
| CUPED theta | Pooled estimate | Per-arm | Per-arm estimation can bias the lift |

## Production mapping (honest scope)

This is a semantics core, not a deployed experimentation platform.
How each piece maps to production systems (e.g. GrowthBook,
LaunchDarkly, Statsig, or an in-house platform):

| Variant | Production counterpart |
|---|---|
| `bucket` / `assign_variant` | SDK-side deterministic assignment (same hash contract server-side) |
| `FlagRegistry` + `evaluate` | Flag config service + SDK evaluation with local caching and streaming updates |
| `Layer` | Experiment layers / mutual-exclusion groups in the platform UI |
| `Experiment.analyse` | Analysis service over the event warehouse, scheduled or on-demand |
| Guardrail auto-stop | Automated rollback wired to the flag service |
| CUPED | Warehouse-side covariate join (pre-period metrics) feeding the same adjustment |

Not included, deliberately: SDK transport, config distribution,
event ingestion, identity resolution, sequential always-valid
p-values (mSPRT), Bayesian analysis, continuous-metric tests.
The invariants in docs/ARCHITECTURE.md are what those layers preserve.

## Security notes

- No network calls, no file I/O, no secrets in the core;
  `.env.example` documents wrapper-level configuration only.
- Unit ids are hashed before bucketing, but they are not anonymised
  by this library — a production wrapper must treat assignment logs
  as user data with appropriate retention and access control.
- Targeting context attributes (country, plan) can be sensitive;
  evaluate with the minimum attributes a flag needs.
- Kill switches and rollout changes are privileged operations in
  production; the core models the semantics, the wrapper must
  authenticate and audit who flips them.

## Roadmap

- Continuous-metric tests (Welch t-test from scratch) for latency/revenue guardrails
- Always-valid p-values (mSPRT) as an alternative to alpha spending
- CUPED with multiple covariates (regression adjustment)
- Sample-ratio-mismatch (SRM) detection on assignment counts
- Layer slice release with washout periods

## Interview Q&A

**Why not use Python's built-in hash for assignment?**
String hashing is salted per process, so assignment would reshuffle
on every restart/deploy. SHA-256 over a namespaced, versioned string
is stable everywhere, and the version makes re-randomisation explicit.

**How does a gradual rollout avoid evicting users?**
Membership is `bucket < pct × 100` over 10,000 buckets. Raising pct
only raises the cutoff, so the included set grows monotonically —
property-tested over thousands of units.

**What is the peeking problem and how does OBF fix it?**
Repeatedly testing at p < 0.05 inflates false positives. Alpha
spending budgets the total error across looks: early looks spend
almost nothing and need extreme z; the final look recovers 1.96.
Overall error stays at alpha however often you look.

**What does CUPED do and when is it valid?**
It regresses out a pre-experiment covariate correlated with the
outcome, cutting variance by roughly corr² without biasing the lift —
valid only because the covariate is measured before randomisation,
so treatment cannot affect it.

**How do mutual-exclusion layers work?**
A layer owns the bucket space for a surface; experiments claim
append-only, non-overlapping slices. A unit hashes once per layer
and lands in at most one slice, so experiments cannot contaminate
each other, and adding one never reshuffles the others.

## Project layout

```text
variant/            core package (bucketing, flags, stats, experiment)
tests/              29 unit + property + known-value tests
demo.py             end-to-end deterministic demo
web/index.html      self-contained interactive demo
docs/               ARCHITECTURE.md, DECISIONS.md
Dockerfile          runs tests at build, demo as CMD
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Standard library only;
new behaviour needs a test; correctness properties need a
randomised test; statistical changes need a known-value test.

## License

MIT — see [LICENSE](LICENSE).

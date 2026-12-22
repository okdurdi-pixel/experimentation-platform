# Design decisions

Each decision records the context, the choice, and what was traded away.

## 1. SHA-256 bucketing, never Python's hash()

**Context.** Assignment must be identical across processes, machines,
and restarts. Python's `hash()` for strings is salted per process
(`PYTHONHASHSEED`), so it silently reshuffles users on every deploy.

**Decision.** SHA-256 over a namespaced, versioned string; first
8 bytes as an integer modulo 10,000 buckets. Modulo bias at 10,000
buckets from a 64-bit value is below 1e-15 and documented in code.

**Trade-off.** Hashing costs more than a table lookup; the benchmark
in the README shows the actual cost. Correctness wins.

## 2. 10,000 buckets (basis-point granularity)

**Context.** Rollouts need finer steps than 1% (0.1% canaries), but
bucket count also bounds layer slicing precision.

**Decision.** 10,000 buckets = 0.01% granularity for rollouts, rule
rollouts, and layer slices alike — one unit of account everywhere.

**Trade-off.** A 0.01% slice of a small population may contain zero
units; that is a population problem, not a bucketing one, and the
uniformity tests quantify the noise.

## 3. Layer allocations are append-only

**Context.** If adding an experiment re-slices the layer, units move
between running experiments and both are contaminated.

**Decision.** Slices are allocated in registration order from a
monotonic cursor and never move or shrink. Re-allocating the same
flag is idempotent. Exhaustion raises at registration.

**Trade-off.** Fragmentation: freed slices are not recycled in this
core. Production systems add slice release with a washout period;
the invariant (no unit changes experiment mid-flight) is the same.

## 4. Statistics from scratch, no scipy

**Context.** The formulas are the product. A black-box dependency
hides exactly the choices reviewers should scrutinise (pooled vs
unpooled SE, spending function form, CUPED theta estimation).

**Decision.** Normal CDF via `math.erf`; inverse CDF via Acklam's
approximation with one Halley refinement; everything else derived.
Known-value tests pin the numerics (Phi^-1(0.975) = 1.959964, etc.).

**Trade-off.** No t-tests / non-parametric tests yet; the normal
approximation is stated wherever it is used, with its limits.

## 5. O'Brien-Fleming spending as the peeking guard

**Context.** Checking p < 0.05 daily inflates false positives
several-fold. Teams will peek; the platform must make peeking safe
rather than forbidden.

**Decision.** Lan-DeMets O'Brien-Fleming alpha spending. Interim
significance requires clearing the boundary for the information
fraction reached; the final look recovers the usual 1.96. The
boundary is deliberately very conservative early (almost no alpha
spent at 10% of data) — early stops should need overwhelming
evidence, and guardrails, not the primary metric, are the early-stop
mechanism for harm.

**Trade-off.** OBF makes early *positive* stops hard. That is the
correct bias for shipping decisions; always-valid p-values /
mSPRT are noted in the roadmap as an alternative.

## 6. Guardrails need harm + significance

**Context.** Auto-stop on a noisy guardrail metric would kill healthy
experiments; requiring only significance would stop on trivial harm
at large n.

**Decision.** Breach = relative harm beyond the configured tolerance
AND p < alpha on the guardrail's own z-test. Analysis that finds a
breach transitions the experiment to `STOPPED_GUARDRAIL` and refuses
further recording.

**Trade-off.** Guardrails are proportion metrics in this core;
continuous guardrails (latency) need a mean-based test, in the roadmap.

## 7. CUPED theta from pooled data

**Context.** CUPED adjusts outcomes by a pre-experiment covariate.
Estimating theta per arm can bias the lift if arms differ.

**Decision.** Theta = Cov(Y, X) / Var(X) on pooled data, adjustment
centred on the pooled covariate mean — the standard formulation.
The covariate must be pre-randomisation; that contract is documented
because violating it is the one way CUPED can introduce bias.

**Trade-off.** Requires storing per-unit covariate values; the core
takes paired sequences and validates pairing.

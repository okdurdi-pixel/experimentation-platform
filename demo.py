"""Variant demo: flags, rollouts, layers, experiment stats, peeking
guard, CUPED, and guardrail auto-stop. Run: python3 demo.py
(deterministic; seeded synthetic data)"""
import random

from variant import (
    Experiment,
    Flag,
    FlagRegistry,
    Guardrail,
    Layer,
    Rule,
    achieved_power,
    cuped_adjust,
    required_sample_size,
    sequential_boundary,
    two_proportion_ztest,
)


def main() -> None:
    print("== 1. Feature flag: targeting + gradual rollout ==")
    reg = FlagRegistry()
    reg.register(Flag("new_checkout", rollout_pct=10, rules=[
        Rule("country", "eq", "IN", serve=True),
        Rule("plan", "eq", "enterprise", serve=True),
    ]))
    for unit, ctx in [("user-1", {"country": "IN"}),
                      ("user-2", {"country": "US", "plan": "free"}),
                      ("user-3", {"country": "US", "plan": "enterprise"})]:
        ev = reg.evaluate("new_checkout", unit, ctx)
        print(f"  {unit} {ctx} -> {ev.value} ({ev.reason}, bucket={ev.bucket})")
    units = [f"user-{i}" for i in range(10_000)]
    for pct in (10, 25, 50):
        reg.set_rollout("new_checkout", pct)
        on = sum(reg.evaluate("new_checkout", u, {"country": "US"}).value
                 for u in units)
        print(f"  rollout {pct:>3}% -> {on / len(units):.2%} of 10,000 units on")

    print("\n== 2. Mutual-exclusion layer ==")
    layer = Layer("checkout-surface")
    exp_a = Experiment("checkout-v2", layer=layer, layer_pct=20,
                       baseline_rate=0.10, mde_relative=0.10)
    exp_b = Experiment("checkout-v3", layer=layer, layer_pct=20,
                       baseline_rate=0.10, mde_relative=0.10)
    both = sum(1 for u in units if exp_a.assign(u) and exp_b.assign(u))
    in_a = sum(1 for u in units if exp_a.assign(u))
    print(f"  layer used={layer.used_pct:.0f}%  in A={in_a}  in both={both}")

    print("\n== 3. Power / sample size ==")
    n = required_sample_size(0.10, 0.05)
    print(f"  baseline=10%, MDE=+5% relative, alpha=0.05, power=0.8 "
          f"-> n/arm={n:,}")
    print(f"  achieved power at n/arm=20,000: "
          f"{achieved_power(0.10, 0.05, 20_000):.3f}")

    print("\n== 4. Two-proportion z-test ==")
    r = two_proportion_ztest(1024, 10_000, 1150, 10_000)
    print(f"  {r.summary()}  significant={r.significant}")

    print("\n== 5. Sequential boundary (peeking guard) ==")
    for frac in (0.1, 0.25, 0.5, 0.75, 1.0):
        print(f"  info={frac:>4.0%}  need |z| >= {sequential_boundary(frac):.2f}")

    print("\n== 6. CUPED variance reduction ==")
    rng = random.Random(11)
    n_units = 4000
    cx = [rng.gauss(10, 2) for _ in range(n_units)]
    tx = [rng.gauss(10, 2) for _ in range(n_units)]
    cy = [0.8 * x + rng.gauss(0, 1) for x in cx]
    ty = [0.8 * x + 0.5 + rng.gauss(0, 1) for x in tx]
    cuped = cuped_adjust(cy, cx, ty, tx)
    print(f"  theta={cuped.theta:.3f} corr={cuped.correlation:.3f} "
          f"variance reduction={cuped.variance_reduction:.1%}")
    print(f"  raw lift={cuped.raw_lift:+.3f}  CUPED lift={cuped.adjusted_lift:+.3f} "
          f"(true lift +0.500)")

    print("\n== 7. Experiment with guardrail auto-stop ==")
    exp = Experiment("pricing-test", baseline_rate=0.10, mde_relative=0.10,
                     guardrails=[Guardrail("error", max_relative_harm=0.05)])
    exp.start()
    print(f"  planned n/arm={exp.planned_n_per_arm:,}")
    for i in range(5000):
        exp.arms["control"].record(i < 500, {"error": i < 50})
        exp.arms["treatment"].record(i < 580, {"error": i < 160})
    verdict = exp.analyse()
    print(f"  primary: {verdict.primary.summary()}")
    print(f"  info={verdict.info_fraction:.0%} boundary |z|>={verdict.boundary_z:.2f} "
          f"significant_now={verdict.significant_now}")
    print(f"  guardrail breaches: {verdict.guardrail_breaches}")
    print(f"  status={verdict.status.value}  -> {verdict.recommendation}")


if __name__ == "__main__":
    main()

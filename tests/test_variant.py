import random
import unittest

from variant import (Experiment, Flag, FlagRegistry, Guardrail, Layer,
                     Rule, achieved_power, alpha_spent_obf,
                     assign_variant, bucket, cuped_adjust, evaluate,
                     in_rollout, normal_cdf, normal_pdf, normal_ppf,
                     required_sample_size, sequential_boundary,
                     two_proportion_ztest)
from variant.experiment import ExperimentStatus

UNITS = [f"user-{i}" for i in range(20_000)]


class TestBucketing(unittest.TestCase):
    def test_sticky_same_unit_same_bucket(self):
        for u in UNITS[:500]:
            self.assertEqual(bucket("exp-a", u), bucket("exp-a", u))

    def test_bucket_in_range(self):
        for u in UNITS[:1000]:
            self.assertTrue(0 <= bucket("exp-a", u) < 10_000)

    def test_uniformity_rollout_fraction(self):
        # 10% rollout over 20k units: binomial sd ~0.21%, allow 4 sd.
        frac = sum(in_rollout("exp-a", u, 10) for u in UNITS) / len(UNITS)
        self.assertAlmostEqual(frac, 0.10, delta=0.01)
        frac50 = sum(in_rollout("exp-a", u, 50) for u in UNITS) / len(UNITS)
        self.assertAlmostEqual(frac50, 0.50, delta=0.015)

    def test_rollout_monotonic_property(self):
        # Raising the ramp never evicts a unit already included.
        for u in UNITS[:5000]:
            if in_rollout("exp-a", u, 5):
                self.assertTrue(in_rollout("exp-a", u, 10))
                self.assertTrue(in_rollout("exp-a", u, 100))
            if not in_rollout("exp-a", u, 90):
                self.assertFalse(in_rollout("exp-a", u, 50))

        self.assertFalse(any(in_rollout("e", u, 0) for u in UNITS[:500]))
        self.assertTrue(all(in_rollout("e", u, 100) for u in UNITS[:500]))

    def test_namespaces_independent_and_version_rerandomises(self):
        same = sum(bucket("exp-a", u) == bucket("exp-b", u) for u in UNITS[:2000])
        self.assertLess(same, 10)  # ~0.2 expected by chance at 10k buckets
        changed = sum(bucket("exp-a", u, 1) != bucket("exp-a", u, 2)
                      for u in UNITS[:2000])
        self.assertGreater(changed, 1900)

    def test_weighted_variants_and_zero_weight(self):
        counts = {"a": 0, "b": 0, "c": 0}
        for u in UNITS:
            counts[assign_variant("e", u, [("a", 0.7), ("b", 0.3), ("c", 0.0)])] += 1
        self.assertEqual(counts["c"], 0)
        self.assertAlmostEqual(counts["a"] / len(UNITS), 0.7, delta=0.015)

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            in_rollout("e", "u", 101)
        with self.assertRaises(ValueError):
            assign_variant("e", "u", [])


class TestFlags(unittest.TestCase):
    def test_rollout_evaluation_reason(self):
        flag = Flag("new_checkout", rollout_pct=100)
        ev = evaluate(flag, "user-1")
        self.assertEqual((ev.value, ev.reason), (True, "rollout"))
        flag0 = Flag("off_flag", rollout_pct=0)
        self.assertEqual(evaluate(flag0, "user-1").reason, "default")

    def test_kill_switch_beats_allowlist(self):
        flag = Flag("f", enabled=False, allowlist={"vip"}, rollout_pct=100)
        ev = evaluate(flag, "vip")
        self.assertEqual((ev.value, ev.reason), (False, "disabled"))

    def test_allow_and_deny_lists(self):
        flag = Flag("f", rollout_pct=0, allowlist={"vip"}, denylist={"bad"})
        self.assertEqual(evaluate(flag, "vip").reason, "allowlist")
        flag2 = Flag("g", rollout_pct=100, denylist={"bad"})
        ev = evaluate(flag2, "bad")
        self.assertEqual((ev.value, ev.reason), (False, "denylist"))

    def test_targeting_rules(self):
        flag = Flag("f", rollout_pct=0, rules=[
            Rule("country", "eq", "IN", serve="in-variant"),
            Rule("plan", "in", ["pro", "team"], serve="pro-variant"),
            Rule("age", "gte", 18, serve="adult"),
        ])
        self.assertEqual(evaluate(flag, "u", {"country": "IN"}).value, "in-variant")
        self.assertEqual(evaluate(flag, "u", {"plan": "pro"}).value, "pro-variant")
        self.assertEqual(evaluate(flag, "u", {"age": 30}).value, "adult")
        self.assertEqual(evaluate(flag, "u", {"age": 12}).reason, "default")
        # Missing attribute never matches a comparison rule.
        self.assertEqual(evaluate(flag, "u", {}).reason, "default")

    def test_rule_rollout_partial(self):
        flag = Flag("f", rules=[Rule("country", "eq", "IN", serve=True,
                                     rollout_pct=50)])
        hits = sum(evaluate(flag, u, {"country": "IN"}).value is True
                   for u in UNITS[:5000])
        self.assertAlmostEqual(hits / 5000, 0.5, delta=0.03)

    def test_layer_mutual_exclusion_property(self):
        layer = Layer("checkout")
        a = Flag("exp_a", rollout_pct=100, layer=layer, layer_pct=20)
        b = Flag("exp_b", rollout_pct=100, layer=layer, layer_pct=20)
        both = sum(1 for u in UNITS
                   if evaluate(a, u).value and evaluate(b, u).value)
        self.assertEqual(both, 0)  # never in two experiments at once
        in_a = sum(1 for u in UNITS if evaluate(a, u).value) / len(UNITS)
        self.assertAlmostEqual(in_a, 0.20, delta=0.012)

    def test_layer_exhaustion_and_stable_allocation(self):
        layer = Layer("l")
        layer.allocate("a", 60)
        with self.assertRaises(ValueError):
            layer.allocate("b", 50)
        self.assertEqual(layer.allocate("a", 60), (0, 6000))  # idempotent

    def test_registry(self):
        reg = FlagRegistry()
        reg.register(Flag("f", rollout_pct=0))
        with self.assertRaises(ValueError):
            reg.register(Flag("f"))
        reg.set_rollout("f", 100)
        self.assertTrue(reg.evaluate("f", "u").value)
        reg.kill("f")
        self.assertFalse(reg.evaluate("f", "u").value)
        with self.assertRaises(KeyError):
            reg.evaluate("nope", "u")


class TestNormalMath(unittest.TestCase):
    def test_cdf_known_values(self):
        self.assertAlmostEqual(normal_cdf(0), 0.5, places=12)
        self.assertAlmostEqual(normal_cdf(1.959964), 0.975, places=6)
        self.assertAlmostEqual(normal_cdf(-1.0), 0.1586553, places=6)

    def test_ppf_known_values_and_roundtrip(self):
        self.assertAlmostEqual(normal_ppf(0.975), 1.959964, places=6)
        self.assertAlmostEqual(normal_ppf(0.5), 0.0, places=9)
        self.assertAlmostEqual(normal_ppf(0.001), -3.090232, places=6)
        for p in [0.01, 0.1, 0.3, 0.7, 0.9, 0.99, 0.999]:
            self.assertAlmostEqual(normal_cdf(normal_ppf(p)), p, places=9)

        self.assertAlmostEqual(normal_pdf(0), 0.3989423, places=7)
        with self.assertRaises(ValueError):
            normal_ppf(0)
        with self.assertRaises(ValueError):
            normal_ppf(1)


class TestZTest(unittest.TestCase):
    def test_known_result(self):
        # 100/1000 vs 130/1000: z ~= 2.10, p ~= 0.036 (hand-checkable).
        r = two_proportion_ztest(100, 1000, 130, 1000)
        self.assertAlmostEqual(r.z, 2.103, delta=0.01)
        self.assertAlmostEqual(r.p_value, 0.0355, delta=0.002)
        self.assertTrue(r.significant)
        self.assertAlmostEqual(r.relative_lift, 0.30, places=9)
        self.assertLess(r.ci_low, r.absolute_lift)
        self.assertGreater(r.ci_high, r.absolute_lift)

    def test_no_difference(self):
        r = two_proportion_ztest(500, 5000, 500, 5000)
        self.assertEqual(r.z, 0.0)
        self.assertEqual(r.p_value, 1.0)
        self.assertFalse(r.significant)

        r = two_proportion_ztest(0, 1000, 0, 1000)
        self.assertEqual(r.p_value, 1.0)
        with self.assertRaises(ValueError):
            two_proportion_ztest(10, 5, 1, 100)


class TestSequential(unittest.TestCase):
    def test_boundary_strict_early_relaxes_to_final(self):
        b10 = sequential_boundary(0.1)
        b50 = sequential_boundary(0.5)
        b100 = sequential_boundary(1.0)
        self.assertGreater(b10, 4.0)
        self.assertGreater(b10, b50)
        self.assertGreater(b50, b100)
        self.assertAlmostEqual(b100, 1.96, delta=0.02)

        spent = [alpha_spent_obf(f) for f in (0.1, 0.25, 0.5, 0.75, 1.0)]
        self.assertEqual(spent, sorted(spent))
        self.assertAlmostEqual(spent[-1], 0.05, delta=0.001)
        self.assertLess(spent[0], 0.001)  # almost nothing spent early


class TestPower(unittest.TestCase):
    def test_sample_size_known_ballpark_and_inverse(self):
        # Baseline 10%, +5% relative MDE, alpha .05, power .8.
        n = required_sample_size(0.10, 0.05)
        self.assertTrue(55_000 < n < 62_000, n)
        self.assertAlmostEqual(achieved_power(0.10, 0.05, n), 0.8, delta=0.01)

        self.assertGreater(required_sample_size(0.10, 0.02),
                           required_sample_size(0.10, 0.10))
        with self.assertRaises(ValueError):
            required_sample_size(0.99, 0.05)


class TestCuped(unittest.TestCase):
    def test_variance_reduction_and_unbiased_lift(self):
        rng = random.Random(11)
        n = 4000
        # X = pre-period metric, Y strongly correlated with X, true lift +0.5.
        cx = [rng.gauss(10, 2) for _ in range(n)]
        tx = [rng.gauss(10, 2) for _ in range(n)]
        cy = [0.8 * x + rng.gauss(0, 1) for x in cx]
        ty = [0.8 * x + 0.5 + rng.gauss(0, 1) for x in tx]
        r = cuped_adjust(cy, cx, ty, tx)
        self.assertAlmostEqual(r.theta, 0.8, delta=0.05)
        self.assertAlmostEqual(r.adjusted_lift, 0.5, delta=0.08)
        # corr^2 ~= (0.8*2)^2 / ((0.8*2)^2+1) ~= 0.72 expected reduction.
        self.assertGreater(r.variance_reduction, 0.55)

    def test_uncorrelated_covariate_no_reduction(self):
        rng = random.Random(5)
        n = 3000
        cx = [rng.gauss(0, 1) for _ in range(n)]
        tx = [rng.gauss(0, 1) for _ in range(n)]
        cy = [rng.gauss(0, 1) for _ in range(n)]
        ty = [rng.gauss(0, 1) for _ in range(n)]
        r = cuped_adjust(cy, cx, ty, tx)
        self.assertLess(abs(r.variance_reduction), 0.05)
        with self.assertRaises(ValueError):
            cuped_adjust([1, 2], [3, 3], [1, 2], [3, 3])


class TestExperiment(unittest.TestCase):
    def make(self, **kw):
        exp = Experiment("checkout-v2", baseline_rate=0.10,
                         mde_relative=0.20, **kw)
        exp.start()
        return exp

    def test_assignment_sticky_and_split(self):
        exp = self.make()
        arms = [exp.assign(u) for u in UNITS[:10000]]
        self.assertTrue(all(exp.assign(u) == a for u, a in zip(UNITS[:100], arms)))
        frac_t = arms.count("treatment") / len(arms)
        self.assertAlmostEqual(frac_t, 0.5, delta=0.02)

    def test_layer_excludes_some_units(self):
        layer = Layer("surface")
        exp = self.make(layer=layer, layer_pct=10)
        assigned = [exp.assign(u) for u in UNITS[:10000]]
        frac_in = sum(a is not None for a in assigned) / len(assigned)
        self.assertAlmostEqual(frac_in, 0.10, delta=0.012)

    def test_peeking_guard_blocks_early_significance(self):
        # Huge planned n (small MDE), tiny data with nominal p < .05:
        # verdict must still say keep running.
        exp = Experiment("peek", baseline_rate=0.10, mde_relative=0.01)
        exp.start()
        for i in range(1000):
            exp.arms["control"].record(i < 100)
            exp.arms["treatment"].record(i < 140)
        verdict = exp.analyse()
        self.assertLess(verdict.primary.p_value, 0.05)
        self.assertFalse(verdict.significant_now)
        self.assertIn("keep running", verdict.recommendation)

    def test_guardrail_breach_auto_stops(self):
        exp = self.make(guardrails=[Guardrail("error", max_relative_harm=0.05)])
        for i in range(5000):
            exp.arms["control"].record(i < 500, {"error": i < 50})      # 1% err
            exp.arms["treatment"].record(i < 600, {"error": i < 150})   # 3% err
        verdict = exp.analyse()
        self.assertEqual(exp.status, ExperimentStatus.STOPPED_GUARDRAIL)
        self.assertTrue(verdict.guardrail_breaches)
        with self.assertRaises(RuntimeError):
            exp.record("user-1", True)

    def test_guardrail_within_tolerance_no_stop(self):
        exp = self.make(guardrails=[Guardrail("error", max_relative_harm=0.50)])
        for i in range(5000):
            exp.arms["control"].record(i < 500, {"error": i < 100})
            exp.arms["treatment"].record(i < 520, {"error": i < 105})
        verdict = exp.analyse()
        self.assertEqual(exp.status, ExperimentStatus.RUNNING)
        self.assertEqual(verdict.guardrail_breaches, [])

    def test_lifecycle_validation(self):
        exp = Experiment("x")
        with self.assertRaises(RuntimeError):
            exp.record("u", True)  # not started
        exp.start()
        with self.assertRaises(RuntimeError):
            exp.start()
        with self.assertRaises(ValueError):
            Experiment("bad", variants=[("a", 1), ("b", 1)])


if __name__ == "__main__":
    unittest.main()

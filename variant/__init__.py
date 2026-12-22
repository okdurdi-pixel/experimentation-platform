"""Variant — feature flags and A/B experimentation core.

Consistent-hash bucketing with sticky assignment, gradual rollouts,
targeting rules, mutual-exclusion layers, and experiment statistics
implemented from scratch (normal CDF, two-proportion z-test,
sequential-testing guard, power/sample-size, CUPED, guardrails).
Standard library only.
"""
from .bucketing import bucket, assign_variant, in_rollout
from .flags import (Flag, Rule, Layer, Evaluation, evaluate,
                    FlagRegistry, Context)
from .stats import (normal_cdf, normal_pdf, normal_ppf,
                    two_proportion_ztest, ZTestResult,
                    sequential_boundary, alpha_spent_obf,
                    required_sample_size, achieved_power,
                    cuped_adjust, CupedResult)
from .experiment import (Experiment, ArmStats, Guardrail,
                         ExperimentVerdict)

__version__ = "0.1.0"
__all__ = ["bucket", "assign_variant", "in_rollout", "Flag", "Rule",
           "Layer", "Evaluation", "evaluate", "FlagRegistry", "Context",
           "normal_cdf", "normal_pdf", "normal_ppf",
           "two_proportion_ztest", "ZTestResult", "sequential_boundary",
           "alpha_spent_obf", "required_sample_size", "achieved_power",
           "cuped_adjust", "CupedResult", "Experiment", "ArmStats",
           "Guardrail", "ExperimentVerdict", "__version__"]

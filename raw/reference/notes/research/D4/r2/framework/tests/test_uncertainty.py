"""Finite regression checks for the D4 adapter, not proofs of D3 bounds."""
import json
import unittest

from d4eval.uncertainty import analyze


EXAMPLE_ALPHA = (0, 0, 1, 1, 2, 2, 3, 3)
EXAMPLE_MIRROR = (1, 3, 0, 2, 1, 3, 0, 2)


class UncertaintyTests(unittest.TestCase):
    def test_eighteen_world_example_and_gap(self):
        result = analyze(EXAMPLE_ALPHA, EXAMPLE_MIRROR, 4,
                         disclosure_counts=(0, 1, 4, 8), disclosure_seed=17,
                         provenance="constructed_boundary")
        self.assertEqual(result["enumeration"]["world_count"], 18)
        bounds = {row["name"]: row for row in result["bounds"]}
        self.assertEqual(bounds["degree_S_raw"]["value"], {"numerator": 81, "denominator": 16})
        self.assertEqual(bounds["permanent_W_raw"]["value"], {"numerator": 315, "denominator": 32})
        self.assertEqual(bounds["histogram_combined"]["value"]["numerator"], 12)
        self.assertEqual(bounds["cycle_decomposition"]["value"]["numerator"], 16)
        self.assertAlmostEqual(bounds["histogram_combined"]["gap_bits_to_exact_count"], 0.584962500721156)
        uniform = result["priors"][0]
        self.assertEqual(uniform["before_disclosure"]["guess_probability"], {"numerator": 1, "denominator": 18})
        self.assertEqual(uniform["disclosures"][-1]["support_size"], 1)
        self.assertEqual(uniform["disclosures"][-1]["uniquely_determined_undisclosed_count"], 0)
        self.assertEqual(uniform["disclosures"][-1]["pointwise_min_entropy_bits"], 0.0)
        for marginal in uniform["before_disclosure"]["marginals"]:
            self.assertEqual([x["probability"] for x in marginal["probabilities"]],
                             [{"numerator": 1, "denominator": 2}] * 2)
        json.dumps(result)

    def test_known_record_propagates_around_unit_cycle(self):
        result = analyze((0, 1, 2), (1, 2, 0), 3,
                         disclosure_counts=(1,), disclosure_seed=8)
        posterior = result["priors"][0]["disclosures"][0]
        self.assertEqual(posterior["support_size"], 1)
        self.assertEqual(posterior["uniquely_determined_undisclosed_count"], 2)
        self.assertFalse(posterior["d3_original_or_residual_bound_applied"])
        self.assertIsNone(posterior["bounds_after_disclosure"])

    def test_parallel_edges_and_zero_load_atom(self):
        result = analyze((0, 1), (1, 0), 3, disclosure_counts=(0,))
        self.assertEqual(result["enumeration"]["world_count"], 2)
        self.assertEqual(result["histogram"], [1, 1, 0])
        self.assertEqual(result["structural"]["cycle_count"], 1)

    def test_weighted_prior_is_not_uniform(self):
        result = analyze((0, 1), (1, 0), 2, disclosure_counts=(0, 1),
                         prior_specs=[{"name": "weighted", "kind": "record_weighted",
                                       "weights": [[3, 1], [1, 1]]}])
        prior = result["priors"][0]
        self.assertFalse(prior["d3_privacy_applicable_before_disclosure"])
        self.assertEqual(prior["before_disclosure"]["guess_probability"], {"numerator": 3, "denominator": 4})
        self.assertEqual(prior["disclosures"][1]["support_size"], 1)
        self.assertEqual(prior["disclosures"][1]["conditioning_probability_given_F_and_prior"],
                         {"numerator": 3, "denominator": 4})

    def test_limit_skips_exact_counts_and_family(self):
        result = analyze(EXAMPLE_ALPHA, EXAMPLE_MIRROR, 4,
                         limits={"max_endpoint_choices": 255, "max_cycle_family": 15})
        self.assertEqual(result["enumeration"]["status"], "not_run_limit")
        self.assertIsNone(result["enumeration"]["world_count"])
        self.assertEqual(result["structural"]["cycle_family_materialization"], "not_run_limit")
        self.assertTrue(all(row["gap_bits_to_exact_count"] is None for row in result["bounds"]))
        self.assertEqual(result["priors"][0]["status"], "not_run_limit")

    def test_bound_and_cycle_caps_are_honored(self):
        result = analyze(EXAMPLE_ALPHA, EXAMPLE_MIRROR, 4,
                         limits={"max_records": 0, "max_bound_records": 0, "cycle_max_records": 0})
        bounds = {row["name"]: row for row in result["bounds"]}
        self.assertEqual(bounds["max_load_cycle"]["log2_value"], 2)
        self.assertEqual(bounds["histogram_combined"]["status"], "not_computed_limit")
        self.assertEqual(result["structural"]["status"], "not_run_limit")

    def test_bad_inputs_and_nonpositive_prior_rejected(self):
        with self.assertRaises(ValueError):
            analyze((0, 1), (0, 1), 2)
        with self.assertRaises(ValueError):
            analyze((0, 0, 1), (1, 1, 0), 2)
        with self.assertRaises(ValueError):
            analyze((0, 1), (1, 0), 2, limits={"max_records": 1000})
        with self.assertRaises(ValueError):
            analyze((0, 1), (1, 0), 2, disclosure_counts=(3,))
        with self.assertRaises(ValueError):
            analyze((0, 1), (1, 0), 2,
                    prior_specs=[{"kind": "record_weighted", "weights": [[0, 1], [1, 1]]}])

    def test_bound_only_large_power_is_json_safe_without_materializing(self):
        # 8200 labeled records, with expensive computations explicitly disabled.
        alpha = (0,) * 4100 + (1,) * 4100
        mirror = (1,) * 4100 + (0,) * 4100
        result = analyze(alpha, mirror, 2,
                         limits={"max_records": 0, "max_bound_records": 0, "cycle_max_records": 0})
        bound = result["bounds"][0]
        self.assertIsNone(bound["value"])
        self.assertEqual(bound["power_of_two_exponent"], 4100)
        json.dumps(result)


if __name__ == "__main__":
    unittest.main()

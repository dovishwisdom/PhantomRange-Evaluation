"""Checks for reproducibility normalization and honest plotting inputs."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


FRAMEWORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRAMEWORK))

import regression  # noqa: E402
import plot  # noqa: E402


class RegressionComparisonTests(unittest.TestCase):
    def test_only_environment_is_ignored(self):
        old = {"environment": {"system": "Linux"}, "count": 18}
        current = {"environment": {"system": "Windows"}, "count": 18}
        self.assertEqual(regression.without_environment(old),
                         regression.without_environment(current))
        current["count"] = 17
        self.assertNotEqual(regression.without_environment(old),
                            regression.without_environment(current))

    def test_text_normalization_preserves_result_changes(self):
        old = "PASS\nEnvironment: Linux\ncount=18\n"
        current = "PASS\r\nEnvironment: Windows\r\ncount=18\r\n"
        self.assertEqual(regression.normalized_text(old, "D1"),
                         regression.normalized_text(current, "D1"))
        self.assertNotEqual(regression.normalized_text(old, "D1"),
                            regression.normalized_text(current.replace("18", "17"), "D1"))

    def test_json_text_environment_only(self):
        old = "finite checks\n" + json.dumps(
            {"environment": {"system": "Linux"}, "count": 18}, indent=2) + "\n"
        current = "finite checks\n" + json.dumps(
            {"environment": {"system": "Windows"}, "count": 18}, indent=2) + "\n"
        self.assertEqual(regression.normalized_text(old, "D3"),
                         regression.normalized_text(current, "D3"))
        self.assertNotEqual(regression.normalized_text(old, "D3"),
                            regression.normalized_text(current.replace("18", "17"), "D3"))

    def test_invalid_budget_creates_no_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "new"
            with self.assertRaises(ValueError):
                regression.run(destination, 1, float("nan"), "test")
            self.assertFalse(destination.exists())


class PlotInputTests(unittest.TestCase):
    def test_timing_filter_excludes_memory_and_censored_parent(self):
        rows = [{"measurement": "timing", "parent_status": "ok", "job_id": "accepted"},
                {"measurement": "memory", "parent_status": "ok", "job_id": "memory"},
                {"measurement": "timing", "parent_status": "timeout", "job_id": "timeout"}]
        self.assertEqual([row["job_id"] for row in plot.timing_rows(rows)], ["accepted"])

    def test_full_planned_ledger_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "execution-summary.json").write_text("{}")
            (path / "runs.jsonl").write_text(json.dumps({"job_id": "a", "status": "ok"}) + "\n")
            (path / "plan.json").write_text(json.dumps({"jobs": [{"job_id": "a"}, {"job_id": "b"}]}))
            with self.assertRaisesRegex(ValueError, "every planned job"):
                plot.load_complete_run(path)

    def test_safe_output_labels_cannot_escape_directory(self):
        self.assertNotIn("/", plot.safe_name("../../unexpected"))
        self.assertNotIn("\\", plot.safe_name("..\\unexpected"))
        self.assertNotEqual(plot.safe_name("a/b"), plot.safe_name("a?b"))

    def test_privacy_memory_replay_not_another_instance(self):
        privacy = {"input_provenance": "constructed_boundary",
                   "enumeration": {"status": "not_run_limit", "world_count": None},
                   "bounds": [{"name": "max_load_cycle", "status": "computed",
                               "log2_value": 2, "gap_bits_to_exact_count": None}], "priors": []}
        memory = {"measurement": "memory", "parent_status": "ok", "privacy": privacy}
        timing = {"measurement": "timing", "parent_status": "ok", "privacy": privacy}
        bounds, disclosures = plot.ambiguity_tables([memory, timing])
        self.assertEqual(len(bounds), 1)
        self.assertIsNone(bounds[0]["exact_world_count"])
        self.assertIsNone(bounds[0]["gap_bits_to_exact_count"])
        self.assertFalse(disclosures)


if __name__ == "__main__":
    unittest.main()

"""Keep RSS-only, allocation tracking and ordinary timing distinct."""
import copy
import csv
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from d4eval import worker, supervisor
import plot


class InstrumentationTests(unittest.TestCase):
    def job(self, mode):
        config = json.loads((Path(__file__).parents[1] / "configs/smoke.json").read_text())
        case = copy.deepcopy(next(c for c in config["cases"] if c["id"] == "small_conditional"))
        return {"case": case, "replicate": case["replicates"][0], "measurement": mode,
                "limits": config["limits"], "environment_label": "unit-test", "job_id": "test"}

    def run_worker(self, mode, folder):
        path = Path(folder) / (mode + ".json")
        result = worker.execute(self.job(mode), path)
        self.assertEqual(json.loads(path.read_bytes()), json.loads(json.dumps(result)))
        return result

    def test_rss_does_not_enable_or_read_tracemalloc(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(worker.tracemalloc, "start") as start, \
                patch.object(worker.tracemalloc, "get_traced_memory") as traced, \
                patch.object(worker.tracemalloc, "get_tracemalloc_memory") as metadata:
            result = self.run_worker("rss", folder)
        start.assert_not_called()
        traced.assert_not_called()
        metadata.assert_not_called()
        self.assertFalse(result["summary"]["python_tracemalloc_enabled"])
        for key in ("current", "peak", "metadata"):
            self.assertIsNone(result["summary"][f"python_tracemalloc_{key}_bytes"])
        self.assertEqual(result["status"], "ok")

    def test_modes_preserve_seeded_instance_and_sampler_draws(self):
        with tempfile.TemporaryDirectory() as folder:
            results = [self.run_worker(mode, folder) for mode in ("timing", "rss", "memory")]
        for result in results[1:]:
            self.assertEqual(result["small_instance"], results[0]["small_instance"])
            self.assertEqual(result["workload"], results[0]["workload"])
            for key in ("dataset_sha256", "mirror_sha256", "sampler_randbelow_calls", "sampler_bit_calls"):
                self.assertIn(key, result["summary"])
                self.assertEqual(result["summary"][key], results[0]["summary"][key])
        traced = results[2]["summary"]
        self.assertTrue(traced["python_tracemalloc_enabled"])
        self.assertGreater(traced["python_tracemalloc_peak_bytes"], 0)
        self.assertGreater(traced["python_tracemalloc_metadata_bytes"], 0)
        self.assertFalse(worker.tracemalloc.is_tracing())

    def test_pre_enabled_tracing_rejected_before_writing(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(worker.tracemalloc, "is_tracing", return_value=True):
            for mode in ("timing", "rss", "memory"):
                with self.assertRaisesRegex(RuntimeError, "already active"):
                    worker.execute(self.job(mode), Path(folder) / (mode + ".json"))
            self.assertEqual(list(Path(folder).iterdir()), [])

    @unittest.skipUnless(importlib.util.find_spec("psutil"), "requires optional psutil")
    def test_rss_mode_parent_samples_and_exports(self):
        with tempfile.TemporaryDirectory() as folder:
            config = {"schema_version": 1, "tier": "smoke", "budget_seconds": 60,
                      "default_timeout_seconds": 30, "rss_poll_seconds": 0.005,
                      "limits": self.job("rss")["limits"],
                      "cases": [self.job("rss")["case"]]}
            config["cases"][0]["measurements"] = ["rss"]
            config["cases"][0]["timeout_seconds"] = 30
            config["cases"][0]["replicates"] = [self.job("rss")["replicate"]]
            path, output = Path(folder) / "config.json", Path(folder) / "output"
            path.write_text(json.dumps(config), encoding="utf-8")
            summary = supervisor.run_experiment(path, output, "unit-test-not-performance")
            self.assertEqual(summary["status_counts"], {"ok": 1})
            row = json.loads((output / "runs.jsonl").read_text())
            self.assertEqual(row["measurement"], "rss")
            self.assertEqual(row["rss_status"], "sampled")
            self.assertGreater(row["rss_samples"], 0)
            self.assertGreater(row["sampled_peak_rss_bytes"], 0)
            self.assertFalse(row["summary"]["python_tracemalloc_enabled"])
            self.assertIsNone(row["summary"]["python_tracemalloc_peak_bytes"])

    def test_rss_exported_as_memory_not_timing_or_new_privacy_sample(self):
        rows = [{"measurement": mode, "parent_status": "ok", "status": "ok",
                 "job_id": mode, "summary": {}} for mode in ("timing", "memory", "rss")]
        self.assertEqual([r["job_id"] for r in plot.timing_rows(rows)], ["timing"])
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            plot._cost_panels({"runs": rows, "timings": [], "queries": []},
                              output, {}, None, None, detail=False)
            with (output / "memory_observations.csv").open(newline="") as stream:
                memory = list(csv.DictReader(stream))
            self.assertEqual([r["measurement"] for r in memory], ["memory", "rss"])


if __name__ == "__main__":
    unittest.main()

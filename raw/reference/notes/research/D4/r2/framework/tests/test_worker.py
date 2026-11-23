import copy
import json
from pathlib import Path
import tempfile
import unittest

from d4eval.worker import execute, serialize_plain_store, serialize_response


class PairedWorkerTests(unittest.TestCase):
    def job(self, case_id="small_conditional"):
        config = json.loads((Path(__file__).parents[1] / "configs/smoke.json").read_text())
        case = copy.deepcopy(next(c for c in config["cases"] if c["id"] == case_id))
        return {"case": case, "replicate": case["replicates"][0], "measurement": "timing",
                "limits": config["limits"], "environment_label": "unit-test", "job_id": "test"}

    def run_job(self, job):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "result.json"
            result = execute(job, path)
            self.assertEqual(json.loads(path.read_text()), json.loads(json.dumps(result)))
            return result

    def test_paired_setup_and_query_records_have_correct_scope(self):
        result = self.run_job(self.job())
        self.assertEqual(result["status"], "ok")
        summary = result["summary"]
        self.assertEqual(summary["input_provenance"], "d1_sample")
        self.assertEqual(summary["sample_status"], "completed")
        self.assertGreaterEqual(summary["phantom_setup_total_ns"], summary["sample_mirror_ns"])
        self.assertIsNone(summary["phantom_emm_serialized_bytes"])
        self.assertIsNone(summary["actual_network_latency_ns"])
        self.assertEqual(summary["baseline_pointers"], 8 * 3)
        for row in result["queries"]:
            self.assertTrue(row["correct"])
            self.assertEqual(row["total_false_positives"],
                             row["atom_alignment_false_positives"] + row["mirror_added_false_positives"])
            self.assertIsNone(row["record_ciphertext_response_bytes"])
        self.assertEqual(len(result["queries"]), 2 * summary["query_count"] * summary["query_repetitions"])

    def test_constructed_witness_has_eighteen_worlds_not_a_sampler_result(self):
        result = self.run_job(self.job("constructed_eight"))
        self.assertEqual(result["summary"]["input_provenance"], "constructed_boundary")
        self.assertIsNone(result["summary"]["sample_mirror_ns"])
        self.assertEqual(result["privacy"]["enumeration"]["world_count"], 18)

    def test_infeasible_case_never_claims_sample_completed(self):
        result = self.run_job(self.job("infeasible"))
        self.assertEqual(result["status"], "infeasible")
        self.assertIsNone(result["summary"]["input_provenance"])
        self.assertEqual(result["summary"]["sample_status"], "not_completed")
        self.assertFalse(any(t["stage"] == "sample_mirror" for t in result["timings"]))

    def test_actual_serialization_lengths_include_headers(self):
        handles = (b"aa", b"bb")
        store = {b"aa": b"one", b"bb": b"two"}
        data = serialize_plain_store(handles, store)
        self.assertTrue(data.startswith(b"PRD4PLN1"))
        self.assertEqual(len(data), 28 + 2 * (2 + 8 + 3))
        response = serialize_response(tuple(store.items()), 2)
        self.assertEqual(len(response), 20 + 2 * (2 + 8 + 3))
        self.assertEqual(len(serialize_response((), 2)), 20)


if __name__ == "__main__":
    unittest.main()

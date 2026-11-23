"""Exercise real process deadlines/export, without altering sampler behavior."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from contextlib import redirect_stdout

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from d4eval.supervisor import expand_jobs, read_config, run_experiment
from d4eval import supervisor


FAKE_WORKER = r'''
import argparse, json, os, pathlib, sys, time
p=argparse.ArgumentParser();p.add_argument('--job');p.add_argument('--result');a=p.parse_args()
j=json.loads(pathlib.Path(a.job).read_text(encoding='utf-8'))
kind=j['case'].get('behavior','ok')
result={'status':'running','phase':'started','summary':{'value':3,'utf8':os.environ.get('PYTHONUTF8')},
        'queries':[{'query_id':0,'matches':2}], 'timings':[{'stage':'setup','nanoseconds':42}],
        'privacy':{'exact_world_count':18}}
dest=pathlib.Path(a.result)
dest.write_text(json.dumps(result),encoding='utf-8')
if kind=='sleep':time.sleep(20)
if kind=='error':sys.exit(7)
if kind=='invalid':dest.write_text('incomplete {',encoding='utf-8');sys.exit(0)
result['status']='infeasible' if kind=='infeasible' else 'ok'
if kind=='infeasible':result['reason']='declared infeasible test histogram'
result['phase']='done'
dest.write_text(json.dumps(result),encoding='utf-8')
print('검증')
'''


def case(name="case", behavior="ok", measurements=None):
    return {"id": name, "behavior": behavior, "sampler": "conditional", "backend": "logical",
            "dataset": {"histogram": [1, 1]}, "queries": {"count": 1},
            "measurements": measurements or ["timing"],
            "replicates": [{"id": "r1", "data_seed": 1, "mirror_seed": 2, "query_seed": 3,
                            "handle_seed": 4, "disclosure_seed": 5}]}


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.worker = self.root / "fake_worker.py"
        self.worker.write_text(FAKE_WORKER, encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def config(self, cases, budget=5, timeout=1):
        data = {"schema_version": 1, "tier": "smoke", "budget_seconds": budget,
                "default_timeout_seconds": timeout, "rss_poll_seconds": 0.005,
                "limits": {}, "cases": cases}
        path = self.root / "config.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def run_config(self, cases, **kwargs):
        path = self.config(cases, **kwargs)
        output = self.root / "output"
        result = run_experiment(path, output, "supervisor-test-environment",
                                worker_command=[sys.executable, str(self.worker)])
        rows = [json.loads(line) for line in (output / "runs.jsonl").read_text(encoding="utf-8").splitlines()]
        return output, result, rows

    def test_success_separate_instrumentation_and_exports(self):
        output, summary, rows = self.run_config([case(measurements=["timing", "memory"])])
        self.assertEqual(summary["status_counts"], {"ok": 2})
        self.assertEqual([row["mirror_seed"] for row in rows], [2, 2])
        self.assertEqual(rows[0]["rss_status"], "not_measured_timing_pass")
        self.assertIsNone(rows[0]["sampled_peak_rss_bytes"])
        self.assertNotEqual(rows[1]["rss_status"], "pending")
        self.assertEqual(rows[0]["summary"]["utf8"], "1")
        with (output / "runs.csv").open(encoding="utf-8", newline="") as stream:
            records = list(csv.DictReader(stream))
        self.assertEqual(records[0]["summary_value"], "3")
        with (output / "queries.csv").open(encoding="utf-8", newline="") as stream:
            queries = list(csv.DictReader(stream))
        self.assertEqual(len(queries), 2)
        self.assertEqual(queries[0]["parent_status"], "ok")
        self.assertEqual(queries[0]["backend"], "logical")
        self.assertEqual(len((output / "privacy.jsonl").read_text().splitlines()), 2)
        metadata = json.loads((output / "environment.json").read_text())
        self.assertEqual(metadata["environment_label"], "supervisor-test-environment")
        self.assertIn("d4eval/supervisor.py", metadata["framework_sha256"])
        self.assertIn("not measured", metadata["instrumentation"]["network_latency"])

    def test_external_timeout_retains_seed_without_requiring_child_startup(self):
        # Keep a real subprocess deadline test. A slow Windows interpreter may
        # be killed before writing any checkpoint; that does not negate timeout.
        _, summary, rows = self.run_config([case("slow", "sleep")], timeout=0.25)
        self.assertEqual(summary["planned_jobs"], 1)
        self.assertEqual(summary["status_counts"], {"timeout": 1})
        self.assertEqual(rows[0]["status"], "timeout")
        self.assertTrue(rows[0]["censored"])
        self.assertNotEqual(rows[0]["exit_code"], 0)
        self.assertEqual(rows[0]["effective_timeout_seconds"], 0.25)
        self.assertGreaterEqual(rows[0]["process_wall_seconds"], 0.25)
        self.assertLess(rows[0]["process_wall_seconds"], 5)  # OS scheduling/cleanup tolerance.
        seeds = case()["replicates"][0]
        self.assertEqual({key: rows[0][key] for key in supervisor.SEED_KEYS},
                         {key: seeds[key] for key in supervisor.SEED_KEYS})

    def test_timeout_retains_existing_partial_checkpoint_and_all_seeds(self):
        # Deterministically establish a complete checkpoint before the deadline;
        # no dependency on interpreter startup or filesystem wall-clock speed.
        clock = Mock()
        clock.now = 0.0
        clock.monotonic.side_effect = lambda: clock.now
        clock.sleep.side_effect = lambda seconds: setattr(clock, "now", clock.now + seconds)
        process = Mock(returncode=None)
        process.poll.side_effect = lambda: process.returncode
        process.kill.side_effect = lambda: setattr(process, "returncode", -9)
        process.wait.side_effect = lambda timeout=None: process.returncode

        def launch(command, **kwargs):
            result_path = Path(command[command.index("--result") + 1])
            result_path.write_text(json.dumps({
                "status": "running", "phase": "started", "summary": {"value": 3},
                "timings": [{"stage": "setup", "nanoseconds": 42}]}), encoding="utf-8")
            return process

        with patch.object(supervisor, "time", clock), patch.object(
                supervisor, "environment_metadata", return_value={}), patch.object(
                supervisor.subprocess, "Popen", side_effect=launch) as popen:
            output, summary, rows = self.run_config([case("slow", "sleep")], timeout=0.25)
        popen.assert_called_once()
        process.kill.assert_called_once()
        self.assertEqual(summary["planned_jobs"], 1)
        self.assertEqual(summary["status_counts"], {"timeout": 1})
        self.assertTrue(rows[0]["censored"])
        self.assertEqual(rows[0]["last_phase"], "started")
        self.assertEqual(rows[0]["summary"]["value"], 3)
        self.assertEqual(rows[0]["result_read_status"], "available")
        self.assertTrue((output / rows[0]["result_path"]).is_file())
        self.assertAlmostEqual(rows[0]["process_wall_seconds"], 0.25)
        seeds = case()["replicates"][0]
        self.assertEqual({key: rows[0][key] for key in supervisor.SEED_KEYS},
                         {key: seeds[key] for key in supervisor.SEED_KEYS})
        with (output / "timings.csv").open(encoding="utf-8", newline="") as stream:
            timing = list(csv.DictReader(stream))[0]
        self.assertEqual(timing["parent_status"], "timeout")

    def test_budget_retains_unlaunched_jobs(self):
        # Virtual time controls metadata and launch costs: no assumption that
        # Windows can create a worker before a 0.3-second real-world deadline.
        clock = Mock()
        clock.now = 0.0
        clock.monotonic.side_effect = lambda: clock.now
        clock.sleep.side_effect = lambda seconds: setattr(clock, "now", clock.now + seconds)
        process = Mock(returncode=None)
        process.poll.side_effect = lambda: process.returncode
        process.kill.side_effect = lambda: setattr(process, "returncode", -9)
        process.wait.side_effect = lambda timeout=None: process.returncode

        def metadata(*args):
            clock.sleep(0.1)  # Pre-launch setup still consumes the same budget.
            return {}

        def launch(command, **kwargs):
            clock.sleep(0.05)  # Process creation consumes the remaining deadline.
            result_path = Path(command[command.index("--result") + 1])
            result_path.write_text(json.dumps({"status": "running", "phase": "started",
                                               "summary": {"value": 3}}), encoding="utf-8")
            return process

        with patch.object(supervisor, "time", clock), patch.object(
                supervisor, "environment_metadata", side_effect=metadata), patch.object(
                supervisor.subprocess, "Popen", side_effect=launch) as popen:
            _, summary, rows = self.run_config(
                [case("slow", "sleep"), case("later")], budget=0.3, timeout=10)
        popen.assert_called_once()
        process.kill.assert_called_once()
        self.assertEqual(summary["planned_jobs"], 2)
        self.assertEqual([row["status"] for row in rows], ["budget_timeout", "budget_not_run"])
        self.assertTrue(all(row["censored"] for row in rows))
        self.assertAlmostEqual(rows[0]["effective_timeout_seconds"], 0.2)
        self.assertAlmostEqual(rows[0]["process_wall_seconds"], 0.2)
        self.assertEqual(rows[0]["last_phase"], "started")
        self.assertIsNone(rows[1]["process_wall_seconds"])
        self.assertIsNone(rows[1]["exit_code"])
        seeds = case()["replicates"][0]
        self.assertEqual([{key: row[key] for key in supervisor.SEED_KEYS} for row in rows],
                         [{key: seeds[key] for key in supervisor.SEED_KEYS}] * 2)

    def test_budget_expired_during_metadata_launches_no_worker(self):
        clock = Mock()
        clock.now = 0.0
        clock.monotonic.side_effect = lambda: clock.now

        def metadata(*args):
            clock.now = 0.3  # Metadata uses the whole budget before the job loop.
            return {}

        with patch.object(supervisor, "time", clock), patch.object(
                supervisor, "environment_metadata", side_effect=metadata), patch.object(
                supervisor.subprocess, "Popen") as popen:
            _, summary, rows = self.run_config([case("first"), case("later")], budget=0.3)
        popen.assert_not_called()
        self.assertEqual(summary["planned_jobs"], 2)
        self.assertEqual([row["status"] for row in rows], ["budget_not_run", "budget_not_run"])
        self.assertTrue(all(row["censored"] for row in rows))
        self.assertTrue(all(row["process_wall_seconds"] is None for row in rows))
        self.assertTrue(all(row["exit_code"] is None for row in rows))
        self.assertEqual([row["mirror_seed"] for row in rows], [2, 2])

    def test_budget_expired_writing_job_launches_no_worker(self):
        clock = Mock()
        clock.now = 0.0
        clock.monotonic.side_effect = lambda: clock.now
        original_write = supervisor._write_json

        def write_json(path, value):
            original_write(path, value)
            if Path(path).name == "job.json":
                clock.now = 0.3  # The second, immediately-pre-launch check matters.

        with patch.object(supervisor, "time", clock), patch.object(
                supervisor, "environment_metadata", return_value={}), patch.object(
                supervisor, "_write_json", side_effect=write_json), patch.object(
                supervisor.subprocess, "Popen") as popen:
            output, _, rows = self.run_config([case("first"), case("later")], budget=0.3)
        popen.assert_not_called()
        self.assertEqual([row["status"] for row in rows], ["budget_not_run", "budget_not_run"])
        self.assertTrue((output / "jobs/first__r1__timing/job.json").is_file())
        self.assertTrue(all(row["censored"] for row in rows))
        self.assertTrue(all(row["effective_timeout_seconds"] is None for row in rows))
        self.assertTrue(all(row["process_wall_seconds"] is None for row in rows))
        self.assertTrue(all(row["exit_code"] is None for row in rows))
        self.assertEqual([row["mirror_seed"] for row in rows], [2, 2])

    def test_failure_and_expected_infeasibility_are_distinct(self):
        _, _, rows = self.run_config([case("failed", "error"), case("invalid", "invalid"),
                                      case("infeasible", "infeasible")])
        self.assertEqual([row["status"] for row in rows], ["error", "invalid_result", "infeasible"])
        self.assertEqual(rows[0]["exit_code"], 7)
        self.assertFalse(rows[2]["censored"])
        self.assertEqual(rows[2]["worker_reason"], "declared infeasible test histogram")

    def test_never_overwrite_output_directory(self):
        config = self.config([case()])
        output = self.root / "exists"
        output.mkdir()
        marker = output / "keep.txt"
        marker.write_text("preserve")
        with self.assertRaises(FileExistsError):
            run_experiment(config, output, "test")
        self.assertEqual(marker.read_text(), "preserve")

    def test_explicit_matrix_and_config_validation(self):
        config = read_config(self.config([case(measurements=["timing", "memory"])]))
        self.assertEqual(len(expand_jobs(config, "test")), 2)
        config["cases"][0]["replicates"] *= 65
        with self.assertRaises(ValueError):
            expand_jobs(config, "test")
        duplicate = case()
        with self.assertRaises(ValueError):
            read_config(self.config([duplicate, duplicate]))
        malformed = case()
        del malformed["replicates"][0]["mirror_seed"]
        with self.assertRaises(ValueError):
            read_config(self.config([malformed]))

    def test_csv_paths_resolve_against_configuration(self):
        item = case()
        item["dataset"] = {"source": "csv", "csv_path": "data/input.csv"}
        config = read_config(self.config([item]))
        self.assertEqual(config["cases"][0]["dataset"]["csv_path"], str(self.root / "data/input.csv"))
        self.assertEqual(config["cases"][0]["dataset"]["csv_path_original"], "data/input.csv")

    def test_interruption_between_jobs_retains_the_remaining_cohort(self):
        original = supervisor._export
        calls = 0

        def interrupt_once(*args):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise KeyboardInterrupt
            return original(*args)

        with patch("d4eval.supervisor._export", side_effect=interrupt_once):
            _, _, rows = self.run_config([case("first"), case("second")])
        self.assertEqual([row["status"] for row in rows], ["ok", "interrupted_not_run"])
        self.assertEqual(rows[1]["mirror_seed"], 2)

    def test_source_bundle_records_reference_hashes_without_manuscript_or_git(self):
        bundle = self.root / "bundle"
        framework = bundle / "framework"
        framework.mkdir(parents=True)
        (framework / "run.py").write_text("# bundle entry point\n", encoding="utf-8")
        reference = bundle / "notes/research/D1/r1/samplers.py"
        reference.parent.mkdir(parents=True)
        reference.write_bytes(b"# exact D1 reference bytes\n")
        config = self.config([case()])
        with patch("d4eval.supervisor.FRAMEWORK", framework):
            self.assertEqual(supervisor._repository(), bundle)
            metadata = supervisor.environment_metadata(config, "bundle-test")
        self.assertEqual(metadata["reference_sha256"]["notes/research/D1/r1/samplers.py"],
                         hashlib.sha256(reference.read_bytes()).hexdigest())
        self.assertEqual(metadata["framework_sha256"]["run.py"],
                         hashlib.sha256((framework / "run.py").read_bytes()).hexdigest())
        self.assertIsNone(metadata["git_commit"])
        self.assertFalse((bundle / "AGENTS.md").exists())
        self.assertFalse((bundle / "manuscript").exists())

    def test_source_bundle_does_not_inherit_an_enclosing_git_commit(self):
        bundle = self.root / "nested_bundle"
        framework = bundle / "framework"
        framework.mkdir(parents=True)
        reference = bundle / "notes/research/D1/r1/samplers.py"
        reference.parent.mkdir(parents=True)
        reference.write_bytes(b"# reference\n")
        config = self.config([case()])
        with patch("d4eval.supervisor.FRAMEWORK", framework), patch(
                "d4eval.supervisor.subprocess.check_output", return_value=str(self.root) + "\n"):
            metadata = supervisor.environment_metadata(config, "nested-bundle-test")
        self.assertIsNone(metadata["git_commit"])
        self.assertIsNone(metadata["git_dirty"])
        self.assertTrue(metadata["reference_sha256"])

    def test_plan_defaults_to_compact_matrix_and_full_preserves_expanded_jobs(self):
        config = self.config([case(measurements=["timing", "memory"])])
        compact = io.StringIO()
        with redirect_stdout(compact):
            self.assertEqual(supervisor.main(["plan", "--config", str(config)]), 0)
        text = compact.getvalue()
        self.assertIn("2 planned jobs", text)
        self.assertIn("sum of job ceilings 2 s", text)
        self.assertIn("case | synthetic | 2 | 2 | conditional | logical | 1 | timing,memory | 2 | 1", text)
        self.assertLess(len(text.splitlines()), 8)
        self.assertNotIn("mirror_seed", text)
        full = io.StringIO()
        with redirect_stdout(full):
            self.assertEqual(supervisor.main(["plan", "--config", str(config), "--full"]), 0)
        expanded = json.loads(full.getvalue())
        self.assertEqual(expanded["planned_jobs"], 2)
        self.assertEqual(expanded["jobs"][0]["replicate"]["mirror_seed"], 2)


if __name__ == "__main__":
    unittest.main()

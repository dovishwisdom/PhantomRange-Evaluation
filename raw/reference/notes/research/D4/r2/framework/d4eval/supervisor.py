"""External, Windows-compatible job deadlines and honest observation export.

The sampler is never modified or interrupted internally. Each planned job runs
in a fresh Python process. Failed/censored seeds remain in the exported cohort.
RSS polling is a separate memory pass; it is not an absolute process-memory peak.
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


FRAMEWORK = Path(__file__).resolve().parents[1]
SEED_KEYS = ("data_seed", "mirror_seed", "query_seed", "handle_seed", "disclosure_seed")
IDENTITY_KEYS = ("job_id", "case_id", "replicate_id", "measurement", "environment_label")
MAX_JOBS = 128


def _positive(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive finite number")
    return float(value)


def _identifier(value, name):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", value):
        raise ValueError(f"{name} must be a nonempty safe identifier (maximum 80 characters)")
    return value


def read_config(path):
    """Validate the explicit matrix and resolve CSV input paths, without sampling."""
    path = Path(path).resolve()
    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or type(config.get("schema_version")) is not int or config["schema_version"] != 1:
        raise ValueError("schema_version must be 1")
    if config.get("tier") not in {"pilot", "core", "optional", "smoke"}:
        raise ValueError("tier must be pilot, core, optional, or smoke")
    _positive(config.get("budget_seconds"), "budget_seconds")
    _positive(config.get("default_timeout_seconds"), "default_timeout_seconds")
    _positive(config.get("rss_poll_seconds", 0.02), "rss_poll_seconds")
    if not isinstance(config.get("limits", {}), dict):
        raise ValueError("limits must be an object")
    cases = config.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("cases must be a nonempty explicit list")
    case_ids = set()
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError("each case must be an object")
        case_id = _identifier(case.get("id"), "case id")
        if case_id in case_ids:
            raise ValueError(f"duplicate case id: {case_id}")
        case_ids.add(case_id)
        if case.get("sampler") not in {"conditional", "rejection", "constructed"}:
            raise ValueError(f"invalid sampler in {case_id}")
        if case.get("backend") not in {"logical", "records", "encrypted"}:
            raise ValueError(f"invalid backend in {case_id}")
        _positive(case.get("timeout_seconds", config["default_timeout_seconds"]), "timeout_seconds")
        dataset = case.get("dataset")
        if not isinstance(dataset, dict):
            raise ValueError(f"dataset must be an object in {case_id}")
        if dataset.get("source") == "csv":
            source = dataset.get("csv_path")
            if not isinstance(source, str) or not source:
                raise ValueError("csv_path is required for CSV input")
            dataset["csv_path_original"] = source
            dataset["csv_path"] = str((path.parent / source).resolve())
        measurements = case.get("measurements")
        if not isinstance(measurements, list) or not measurements or len(set(measurements)) != len(measurements):
            raise ValueError("measurements must be a nonempty unique list")
        if any(value not in {"timing", "memory", "rss"} for value in measurements):
            raise ValueError("measurements only supports timing, memory and rss")
        replicates = case.get("replicates")
        if not isinstance(replicates, list) or not replicates:
            raise ValueError("replicates must explicitly list the independent data/mirror seeds")
        replicate_ids = set()
        for replicate in replicates:
            if not isinstance(replicate, dict):
                raise ValueError("replicate must be an object")
            rep_id = _identifier(replicate.get("id"), "replicate id")
            if rep_id in replicate_ids:
                raise ValueError(f"duplicate replicate id: {case_id}/{rep_id}")
            replicate_ids.add(rep_id)
            for key in SEED_KEYS:
                value = replicate.get(key)
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise ValueError(f"{key} must be an explicitly supplied nonnegative integer")
    expand_jobs(config, "plan-only")  # Enforce the cohort-size cap before any output.
    return config


def expand_jobs(config, environment_label):
    jobs = []
    for case in config["cases"]:
        for replicate in case["replicates"]:
            for measurement in case["measurements"]:
                case_copy = copy.deepcopy(case)
                case_copy.pop("replicates")
                case_copy.pop("measurements")
                jobs.append({
                    "job_id": f"{case['id']}__{replicate['id']}__{measurement}",
                    "case": case_copy,
                    "replicate": copy.deepcopy(replicate),
                    "measurement": measurement,
                    "limits": copy.deepcopy(config.get("limits", {})),
                    "environment_label": environment_label,
                    "timeout_seconds": float(case.get("timeout_seconds", config["default_timeout_seconds"])),
                })
    if len(jobs) > MAX_JOBS:
        raise ValueError(f"explicit matrix has {len(jobs)} jobs; cap is {MAX_JOBS}")
    identifiers = [job["job_id"] for job in jobs]
    if len(set(identifiers)) != len(identifiers):
        raise ValueError("expanded job IDs collide; change case or replicate identifiers")
    return jobs


def _sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _repository():
    """Locate either a checkout or a source-only bundle by its D1 dependency."""
    for parent in FRAMEWORK.parents:
        if (parent / "notes/research/D1/r1/samplers.py").is_file():
            return parent
    return None


def environment_metadata(config_path, label):
    root = _repository()
    metadata = {
        "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
        "environment_label": label,
        "python": sys.version,
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "processor": platform.processor(),
        "logical_cpu_count": os.cpu_count(),
        "packages": {},
        "thread_settings": {key: os.environ[key] for key in
                            ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS")
                            if key in os.environ},
        "config_sha256": _sha(config_path),
        "framework_sha256": {str(path.relative_to(FRAMEWORK)).replace("\\", "/"): _sha(path)
                             for path in sorted(FRAMEWORK.rglob("*.py"))},
        "reference_sha256": {},
        "instrumentation": {
            "timing_clock": "time.perf_counter_ns in worker; parent monotonic wall deadline",
            "python_allocations": "tracemalloc (one frame) in memory jobs only; timing and rss jobs do not trace; pre-enabled tracing is rejected",
            "process_memory": "psutil RSS polling of worker in memory and rss jobs only; sampled peak, not absolute peak; memory includes tracemalloc overhead",
            "network_latency": "not measured; local in-process pipeline only",
        },
    }
    for package in ("psutil", "matplotlib", "cryptography"):
        try:
            metadata["packages"][package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            metadata["packages"][package] = None
    if root:
        for relative in ("notes/research/D1/r1/samplers.py", "notes/research/D1/r1/verify_samplers.py",
                         "notes/research/D2/r1/verify_interface.py", "notes/research/D3/r1/verify_bounds.py"):
            if (root / relative).is_file():
                metadata["reference_sha256"][relative] = _sha(root / relative)
        try:
            git_root = Path(subprocess.check_output(
                ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
                text=True, stderr=subprocess.DEVNULL).strip()).resolve()
            if git_root != root.resolve():
                raise ValueError("source bundle is not the enclosing repository")
            metadata["git_commit"] = subprocess.check_output(
                ["git", "-C", str(root), "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
            metadata["git_dirty"] = bool(subprocess.check_output(
                ["git", "-C", str(root), "status", "--porcelain"], stderr=subprocess.DEVNULL))
        except (OSError, ValueError, subprocess.CalledProcessError):
            metadata["git_commit"] = None
            metadata["git_dirty"] = None
    else:
        metadata["git_commit"] = None
        metadata["git_dirty"] = None
    return metadata


def _write_json(path, value):
    temporary = Path(str(path) + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def _scalar(value):
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return value


def _write_csv(path, rows, leading):
    fields = list(leading) + sorted({key for row in rows for key in row} - set(leading))
    temporary = Path(str(path) + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows({key: _scalar(value) for key, value in row.items()} for row in rows)
    temporary.replace(path)


def _export(output, observations, results):
    temporary = output / "runs.jsonl.tmp"
    temporary.write_text("".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n"
                                 for row in observations), encoding="utf-8")
    temporary.replace(output / "runs.jsonl")
    flat = []
    queries, timings, privacy = [], [], []
    for row in observations:
        item = {key: value for key, value in row.items() if key != "summary"}
        item.update({f"summary_{key}": value for key, value in row.get("summary", {}).items()})
        flat.append(item)
        identity = {key: row[key] for key in (*IDENTITY_KEYS, "backend", "sampler")}
        identity["parent_status"] = row["status"]
        result = results.get(row["job_id"], {})
        for name, destination in (("queries", queries), ("timings", timings)):
            for record in result.get(name, []):
                if not isinstance(record, dict):
                    continue
                record = {(f"worker_{key}" if key in identity else key): value for key, value in record.items()}
                destination.append({**identity, **record})
        if "privacy" in result:
            privacy.append({**identity, "privacy": result["privacy"]})
    _write_csv(output / "runs.csv", flat, (*IDENTITY_KEYS, "status", "censored"))
    _write_csv(output / "queries.csv", queries, (*IDENTITY_KEYS, "parent_status"))
    _write_csv(output / "timings.csv", timings, (*IDENTITY_KEYS, "parent_status"))
    temporary = output / "privacy.jsonl.tmp"
    temporary.write_text("".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n"
                                 for row in privacy), encoding="utf-8")
    temporary.replace(output / "privacy.jsonl")


def _read_result(path):
    if not path.exists():
        return None, "missing_result"
    if path.stat().st_size > 64 * 1024 * 1024:
        return None, "invalid_result"
    try:
        def reject_constant(value):
            raise ValueError(f"non-finite JSON constant: {value}")
        result = json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)
        if not isinstance(result, dict) or not isinstance(result.get("summary", {}), dict):
            raise ValueError("result and summary must be objects")
        if any(not isinstance(result.get(key, []), list) for key in ("queries", "timings")):
            raise ValueError("queries/timings must be lists")
        return result, None
    except (ValueError, OSError, UnicodeError):
        return None, "invalid_result"


def _stop(process):
    """Current workers start no subprocesses; terminate this isolated worker."""
    if process is not None and process.poll() is None:
        process.kill()
        process.wait(timeout=10)


def run_experiment(config_path, output_dir, environment_label, *, worker_command=None):
    """Run each explicit seed once per requested instrumentation mode.

    worker_command is a test injection hook; the public CLI always uses the
    local d4eval.worker. No sampler retry cap, fallback, or seed replacement.
    """
    if not isinstance(environment_label, str) or not environment_label.strip():
        raise ValueError("an explicit environment label is required")
    config_path = Path(config_path).resolve()
    config = read_config(config_path)
    jobs = expand_jobs(config, environment_label)
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=False)
    begun = time.monotonic()
    deadline = begun + float(config["budget_seconds"])
    _write_json(output / "config.original.json", json.loads(config_path.read_text(encoding="utf-8")))
    _write_json(output / "config.resolved.json", config)
    _write_json(output / "environment.json", environment_metadata(config_path, environment_label))
    _write_json(output / "plan.json", {"jobs": jobs, "budget_seconds": config["budget_seconds"],
                                      "sum_per_run_limits_seconds": sum(job["timeout_seconds"] for job in jobs)})
    observations = [{
        "job_id": job["job_id"], "case_id": job["case"]["id"],
        "replicate_id": job["replicate"]["id"], "measurement": job["measurement"],
        "environment_label": environment_label, "status": "pending", "censored": False,
        "backend": job["case"]["backend"], "sampler": job["case"]["sampler"],
        **{key: job["replicate"][key] for key in SEED_KEYS},
        "configured_timeout_seconds": job["timeout_seconds"], "effective_timeout_seconds": None,
        "process_wall_seconds": None, "exit_code": None, "sampled_peak_rss_bytes": None,
        "rss_poll_seconds": config.get("rss_poll_seconds", 0.02), "rss_samples": 0,
        "rss_status": "not_measured_timing_pass" if job["measurement"] == "timing" else "pending",
        "summary": {},
    } for job in jobs]
    results = {}
    _export(output, observations, results)
    interrupted = False
    process = None
    try:
        for job, row in zip(jobs, observations):
            remaining = deadline - time.monotonic()
            if interrupted or remaining <= 0:
                row["status"] = "interrupted_not_run" if interrupted else "budget_not_run"
                row["censored"] = True
                row["rss_status"] = "not_started"
                continue
            folder = output / "jobs" / job["job_id"]
            folder.mkdir(parents=True)
            job_file, result_file = folder / "job.json", folder / "result.json"
            _write_json(job_file, job)
            row["result_path"] = str(result_file.relative_to(output)).replace("\\", "/")
            command = list(worker_command) if worker_command is not None else [sys.executable, "-B", "-m", "d4eval.worker"]
            command += ["--job", str(job_file), "--result", str(result_file)]
            start = time.monotonic()
            remaining = deadline - start
            if remaining <= 0:
                row["status"] = "budget_not_run"
                row["censored"] = True
                row["rss_status"] = "not_started"
                continue
            effective = min(job["timeout_seconds"], remaining)
            row["effective_timeout_seconds"] = effective
            process = None
            monitor = None
            try:
                with (folder / "stdout.txt").open("wb") as stdout, (folder / "stderr.txt").open("wb") as stderr:
                    child_env = dict(os.environ)
                    child_env.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
                    process = subprocess.Popen(command, cwd=FRAMEWORK, stdout=stdout, stderr=stderr, env=child_env)
                    if job["measurement"] in {"memory", "rss"}:
                        try:
                            import psutil
                            monitor = psutil.Process(process.pid)
                            row["rss_status"] = "monitor_ready_no_samples"
                        except ImportError:
                            row["rss_status"] = "unavailable_psutil"
                        except Exception as exc:
                            row["rss_status"] = f"monitor_error:{type(exc).__name__}"
                    while process.poll() is None:
                        if monitor is not None:
                            try:
                                rss = monitor.memory_info().rss
                                row["sampled_peak_rss_bytes"] = max(row["sampled_peak_rss_bytes"] or 0, rss)
                                row["rss_samples"] += 1
                                row["rss_status"] = "sampled"
                            except Exception:
                                pass  # A process exiting between poll and measurement is expected.
                        elapsed = time.monotonic() - start
                        if elapsed >= effective:
                            row["status"] = "budget_timeout" if remaining <= job["timeout_seconds"] else "timeout"
                            row["censored"] = True
                            _stop(process)
                            break
                        time.sleep(min(float(config.get("rss_poll_seconds", 0.02)), effective - elapsed))
                    row["exit_code"] = process.wait()
            except KeyboardInterrupt:
                _stop(process)
                interrupted = True
                row["status"] = "interrupted"
                row["censored"] = True
                row["exit_code"] = process.returncode if process else None
            except OSError as exc:
                _stop(process)
                row["status"] = "launch_error"
                row["error_type"] = type(exc).__name__
                row["error_message"] = str(exc)
            finally:
                row["process_wall_seconds"] = time.monotonic() - start
            result, problem = _read_result(result_file)
            if result is not None:
                results[job["job_id"]] = result
                row["summary"] = result.get("summary", {})
                row["worker_status"] = result.get("status")
                row["worker_reason"] = result.get("reason")
                row["last_phase"] = result.get("phase")
            row["result_read_status"] = problem or "available"
            if row["status"] == "pending":
                if row["exit_code"] != 0:
                    row["status"] = "error"
                elif problem:
                    row["status"] = problem
                else:
                    status = result.get("status", "ok")
                    row["status"] = "ok" if status in {"ok", "success", "completed"} else str(status)
            _export(output, observations, results)
    except KeyboardInterrupt:
        _stop(process)
        interrupted = True
        for pending in observations:
            if pending["status"] == "pending":
                pending["status"] = "interrupted_not_run"
                pending["censored"] = True
                pending["rss_status"] = "not_started"
    _export(output, observations, results)
    counts = {status: sum(row["status"] == status for row in observations)
              for status in sorted({row["status"] for row in observations})}
    summary = {
        "environment_label": environment_label, "tier": config["tier"], "planned_jobs": len(jobs),
        "status_counts": counts, "budget_seconds": config["budget_seconds"],
        "elapsed_wall_seconds": time.monotonic() - begun,
        "interpretation": "All planned seeds are retained. Completed-only timings are conditional observations, not unconditional estimates. Memory passes are separate reruns of the same seeded logical instances; encrypted coins remain fresh. No network latency measured.",
    }
    _write_json(output / "execution-summary.json", summary)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "run"):
        child = sub.add_parser(name)
        child.add_argument("--config", required=True, type=Path)
        if name == "run":
            child.add_argument("--output", required=True, type=Path)
            child.add_argument("--environment-label", required=True)
        else:
            child.add_argument("--full", action="store_true", help="print every expanded job as JSON")
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            config = read_config(args.config)
            jobs = expand_jobs(config, "not-executed")
            total_limits = sum(job["timeout_seconds"] for job in jobs)
            if args.full:
                print(json.dumps({"tier": config["tier"], "planned_jobs": len(jobs),
                                  "budget_seconds": config["budget_seconds"],
                                  "sum_per_run_limits_seconds": total_limits,
                                  "jobs": jobs}, indent=2, ensure_ascii=False))
            else:
                print(f"D4 {config['tier']}: {len(jobs)} planned jobs; "
                      f"overall budget {config['budget_seconds']:g} s; sum of job ceilings {total_limits:g} s")
                print("case | input | N | A | sampler | backend | replicates | measurements | jobs | timeout_s")
                for case in config["cases"]:
                    dataset = case["dataset"]
                    source = dataset.get("source", "synthetic")
                    histogram = dataset.get("histogram")
                    boundaries = dataset.get("boundaries")
                    atoms = (len(histogram) if isinstance(histogram, list) else
                             len(boundaries) - 1 if isinstance(boundaries, list) else "unknown")
                    records = (sum(histogram) if source != "csv" and isinstance(histogram, list)
                               and all(type(value) is int for value in histogram) else "unknown")
                    if source == "csv":
                        source = f"csv(cap={dataset.get('max_records', 'unspecified')})"
                    replicates = len(case["replicates"])
                    measurements = case["measurements"]
                    timeout = float(case.get("timeout_seconds", config["default_timeout_seconds"]))
                    print(" | ".join(map(str, (case["id"], source, records, atoms, case["sampler"],
                                              case["backend"], replicates, ",".join(measurements),
                                              replicates * len(measurements), f"{timeout:g}"))))
                print("No jobs executed. Use --full for expanded seeds/configuration; run also saves all jobs in plan.json.")
        else:
            print(json.dumps(run_experiment(args.config, args.output, args.environment_label),
                             indent=2, ensure_ascii=False))
    except (ValueError, OSError) as exc:
        parser.exit(2, f"D4 configuration/output error: {exc}\n")
    return 0

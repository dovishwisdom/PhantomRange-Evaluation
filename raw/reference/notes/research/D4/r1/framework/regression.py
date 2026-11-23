#!/usr/bin/env python3
"""Run unchanged D1--D3 finite checks under external, bounded timeouts.

This is regression evidence, not a sample from PhantomRange's mirror law and
not a security proof or a performance benchmark. No manuscript files are read
as executable code or changed. Python 3.11+; standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from d4eval.references import APPROVED


CASES = (
    ("D1", "notes/research/D1/r1", "verify_samplers.py",
     "verification-results.json", "verification-output.txt", ("samplers.py",)),
    ("D2", "notes/research/D2/r1", "verify_interface.py",
     "interface-verification.json", "interface-verification.txt", ()),
    ("D3", "notes/research/D3/r1", "verify_bounds.py",
     "verification-results.json", "verification-output.txt", ()),
)


def repository_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "notes/research/D1/r1/samplers.py").is_file():
            return parent
    raise RuntimeError("Run inside the complete checkout or the supplied experiment bundle")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def without_environment(result: dict) -> dict:
    """Exclude only platform metadata; every mathematical field must match."""
    return {key: value for key, value in result.items() if key != "environment"}


def normalized_text(text: str, task: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if task == "D1":
        return "\n".join(line for line in text.split("\n")
                         if not line.startswith("Environment: "))
    # D2 and D3 text files consist of a stable prefix followed by their JSON.
    start = text.index("{\n")
    parsed = json.loads(text[start:])
    return text[:start] + json.dumps(without_environment(parsed), sort_keys=True)


def compare_outputs(task: str, reference: Path, fresh: Path,
                    json_name: str, text_name: str, stdout: bytes) -> dict:
    old_json = json.loads((reference / json_name).read_text(encoding="utf-8"))
    new_json = json.loads((fresh / json_name).read_text(encoding="utf-8"))
    old_text = (reference / text_name).read_text(encoding="utf-8")
    new_text = (fresh / text_name).read_text(encoding="utf-8")
    checks = {
        "json_bytes_equal": (reference / json_name).read_bytes() == (fresh / json_name).read_bytes(),
        "text_bytes_equal": (reference / text_name).read_bytes() == (fresh / text_name).read_bytes(),
        "mathematical_json_equal_excluding_only_environment":
            without_environment(old_json) == without_environment(new_json),
        "text_equal_excluding_only_environment_and_line_endings":
            normalized_text(old_text, task) == normalized_text(new_text, task),
        "stdout_matches_fresh_text_after_line_ending_normalization":
            stdout.decode("utf-8").replace("\r\n", "\n") == new_text,
        "reference_environment": old_json.get("environment"),
        "execution_environment": new_json.get("environment"),
    }
    checks["passed"] = all(checks[k] for k in (
        "mathematical_json_equal_excluding_only_environment",
        "text_equal_excluding_only_environment_and_line_endings",
        "stdout_matches_fresh_text_after_line_ending_normalization"))
    return checks


def run(output: Path, timeout_seconds: float, budget_seconds: float,
        environment_label: str) -> dict:
    if not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 300:
        raise ValueError("timeout-seconds must be positive and at most 300")
    if not math.isfinite(budget_seconds) or not 0 < budget_seconds <= 900:
        raise ValueError("budget-seconds must be positive and at most 900")
    output.mkdir(parents=True, exist_ok=False)
    root = repository_root()
    started = time.perf_counter()
    deadline = started + budget_seconds
    results = {
        "schema_version": 1,
        "purpose": "unchanged finite regression checks; not D1-generated experimental samples",
        "environment_label": environment_label,
        "environment": {"python": platform.python_version(),
                        "implementation": platform.python_implementation(),
                        "platform": platform.platform()},
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "timeout_seconds_per_check": timeout_seconds,
        "overall_budget_seconds": budget_seconds,
        "normalization": "Only environment metadata and platform line endings may differ; all mathematical results must match.",
        "checks": [],
    }
    interrupted = False
    for task, directory, script, json_name, text_name, helpers in CASES:
        target = output / task
        reference = root / directory
        row = {"task": task, "script": f"{directory}/{script}",
               "provenance": "historical_regression_exhaustive_or_constructed",
               "status": "planned", "command": None, "elapsed_seconds": None}
        results["checks"].append(row)
        remaining = deadline - time.perf_counter()
        if interrupted or remaining <= 0:
            row["status"] = "not_run_interrupted" if interrupted else "not_run_budget"
            continue
        try:
            manifest = {}
            for line in (reference / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
                digest, name = line.split(maxsplit=1)
                manifest[name] = digest
            names = (script, json_name, text_name) + helpers
            actual = {name: sha256(reference / name) for name in names}
        except (OSError, UnicodeError, ValueError) as exc:
            row["status"] = "dependency_error"
            row["error"] = f"{type(exc).__name__}: {exc}"
            continue
        row["reference_sha256"] = actual
        if (any(manifest.get(name) != digest for name, digest in actual.items())
                or any(APPROVED[f"{directory}/{name}"] != actual[name] for name in (script,) + helpers)):
            row["status"] = "reference_hash_mismatch"
            continue
        target.mkdir()
        command = [sys.executable, "-B", str(reference / script),
                   "--output-dir", str(target)]
        row["command"] = command
        row["effective_timeout_seconds"] = min(timeout_seconds, remaining)
        before = time.perf_counter()
        stdout = stderr = b""
        process = None
        try:
            child_environment = os.environ.copy()
            child_environment.update(PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
            process = subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, env=child_environment)
            stdout, stderr = process.communicate(timeout=row["effective_timeout_seconds"])
            row["returncode"] = process.returncode
            if process.returncode != 0:
                row["status"] = "failed"
            else:
                row["comparison"] = compare_outputs(task, reference, target,
                                                    json_name, text_name, stdout)
                row["status"] = "passed" if row["comparison"]["passed"] else "result_mismatch"
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate()
            row["status"] = "timeout"
            row["right_censored"] = True
        except KeyboardInterrupt:
            interrupted = True
            if process is not None:
                process.kill()
                stdout, stderr = process.communicate()
            row["status"] = "interrupted"
        except Exception as exc:
            row["status"] = "error"
            row["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            row["elapsed_seconds"] = time.perf_counter() - before
            (target / "stdout.txt").write_bytes(stdout)
            (target / "stderr.txt").write_bytes(stderr)
        (output / "regression.json").write_text(
            json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    results["elapsed_seconds"] = time.perf_counter() - started
    results["passed"] = all(row["status"] == "passed" for row in results["checks"])
    (output / "regression.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", "--output-dir", required=True, type=Path)
    parser.add_argument("--timeout-seconds", type=float, default=60)
    parser.add_argument("--budget-seconds", type=float, default=180)
    parser.add_argument("--environment-label", default="unspecified")
    args = parser.parse_args()
    try:
        result = run(args.output.resolve(), args.timeout_seconds, args.budget_seconds,
                     args.environment_label)
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(2, f"error: {exc}\n")
    print(json.dumps({"passed": result["passed"], "checks":
                     [{"task": row["task"], "status": row["status"]}
                      for row in result["checks"]]}, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

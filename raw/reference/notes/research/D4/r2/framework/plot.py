#!/usr/bin/env python3
"""Render only observed D4 exports; no invented data, pooled trials, or fits.

SVG and 300-dpi PNG are accompanied by the exact plotted tables and a manifest.
Each job remains a separate dataset/mirror pair. Same-index query repetitions
are not independent runs. Timing dots are explicitly conditional on completion.
Python 3.11+; matplotlib is optional until this plotting command is used.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import tempfile
from collections import Counter
from pathlib import Path


IDENTITY = ("job_id", "case_id", "replicate_id", "backend", "sampler",
            "measurement", "environment_label")


def json_lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def csv_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def finite_number(value):
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def safe_name(value: str) -> str:
    """Keep labels in metadata while preventing raw labels becoming paths."""
    value = str(value)
    slug = re.sub(r"[^A-Za-z0-9_.-]", "_", value)[:120]
    return slug + "_" + hashlib.sha256(value.encode()).hexdigest()[:8]


def write_csv(path: Path, rows: list[dict], required=()) -> None:
    keys = list(required)
    for row in rows:
        keys.extend(key for key in row if key not in keys)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=keys)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(value, ensure_ascii=False, sort_keys=True)
                             if isinstance(value, (dict, list)) else value
                             for key, value in row.items()})


def load_complete_run(directory: Path) -> dict:
    if not (directory / "execution-summary.json").is_file():
        raise ValueError("execution-summary.json is required; do not plot an unfinished export")
    runs = json_lines(directory / "runs.jsonl")
    if not runs:
        raise ValueError("runs.jsonl has no planned observations")
    plan = json.loads((directory / "plan.json").read_text(encoding="utf-8"))
    expected = [job["job_id"] for job in plan["jobs"]]
    observed = [row["job_id"] for row in runs]
    if len(set(observed)) != len(observed) or sorted(expected) != sorted(observed):
        raise ValueError("run ledger must contain every planned job exactly once")
    if any(row.get("status") == "pending" for row in runs):
        raise ValueError("pending jobs must be finalized as completed/failure/censored/not-run")
    return {"runs": runs, "queries": csv_rows(directory / "queries.csv"),
            "timings": csv_rows(directory / "timings.csv"),
            "privacy": json_lines(directory / "privacy.jsonl"),
            "environment": json.loads((directory / "environment.json").read_text(encoding="utf-8"))}


def ambiguity_tables(privacy_rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Preserve provenance, exact-vs-bound distinction, and disclosure scope."""
    bounds, disclosures = [], []
    for item in privacy_rows:
        if item.get("measurement") != "timing":
            continue  # Memory replay is not another independent privacy instance.
        data = item.get("privacy", {})
        identity = {key: item.get(key) for key in IDENTITY}
        identity.update(parent_status=item.get("parent_status"),
                        provenance=data.get("input_provenance"))
        enumeration = data.get("enumeration", {})
        uniform = next((p for p in data.get("priors", []) if p.get("kind") == "uniform"), {})
        posterior = uniform.get("before_disclosure", {})
        for bound in data.get("bounds", []):
            bounds.append({**identity, "exact_enumeration_status": enumeration.get("status"),
                           "exact_world_count": enumeration.get("world_count"),
                           "uniform_model_guess_probability": posterior.get("guess_probability"),
                           "uniform_model_pointwise_min_entropy_bits": posterior.get("pointwise_min_entropy_bits"),
                           **bound})
        for prior in data.get("priors", []):
            for disclosure in prior.get("disclosures", []):
                disclosures.append({**identity, "prior": prior["name"], "prior_kind": prior["kind"],
                                    "selection_rule": data.get("disclosure_selection_rule"),
                                    **disclosure})
    return bounds, disclosures


def timing_rows(rows: list[dict]) -> list[dict]:
    """Completed timing pass only; coverage denominator is separately preserved."""
    return [row for row in rows
            if row.get("measurement") == "timing" and row.get("parent_status") == "ok"]


def render(directory: Path, output: Path, detail: bool = False) -> dict:
    data = load_complete_run(directory)
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise RuntimeError("Install matplotlib from the documented requirements before plotting") from exc
    output.mkdir(parents=True, exist_ok=False)
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9,
                         "axes.titlesize": 10, "axes.labelsize": 9,
                         "svg.fonttype": "none", "text.usetex": False,
                         "savefig.dpi": 300, "axes.spines.top": False,
                         "axes.spines.right": False})
    report = {"schema_version": 1, "input_directory": str(directory.resolve()),
              "environment_labels": sorted({str(row.get("environment_label")) for row in data["runs"]}),
              "interpretation": "Observed rows only. No independent-run pooling. Completed timing points are conditional on completion; all planned jobs remain in coverage.csv.",
              "figure_mode": "detail" if detail else "compact",
              "figures": [], "not_rendered": [], "input_sha256": {}}
    for name in ("runs.jsonl", "runs.csv", "queries.csv", "timings.csv", "privacy.jsonl",
                 "environment.json", "plan.json", "execution-summary.json"):
        path = directory / name
        if path.exists():
            report["input_sha256"][name] = hashlib.sha256(path.read_bytes()).hexdigest()

    def save(figure, stem, caption):
        if not detail and "__" in stem:
            plt.close(figure)
            return
        figure.savefig(output / (stem + ".svg"), bbox_inches="tight")
        figure.savefig(output / (stem + ".png"), dpi=300, bbox_inches="tight")
        plt.close(figure)
        report["figures"].append({"stem": stem, "caption": caption})

    rows = data["runs"]
    coverage = [{**{key: row.get(key) for key in IDENTITY},
                 "status": row.get("status"), "censored": row.get("censored"),
                 "configured_timeout_seconds": row.get("configured_timeout_seconds"),
                 "effective_timeout_seconds": row.get("effective_timeout_seconds"),
                 "process_wall_seconds": row.get("process_wall_seconds")}
                for row in rows]
    write_csv(output / "coverage.csv", coverage, IDENTITY)
    status_names = sorted({str(row["status"]) for row in coverage})
    colors = {status: plt.get_cmap("tab10")(i % 10) for i, status in enumerate(status_names)}
    fig, ax = plt.subplots(figsize=(9, max(3, 0.23 * len(coverage))))
    for index, row in enumerate(coverage):
        ax.scatter(status_names.index(str(row["status"])), index,
                   color=colors[str(row["status"])], s=34)
    ax.set(xticks=range(len(status_names)), xticklabels=status_names,
           yticks=range(len(coverage)), yticklabels=[row["job_id"] for row in coverage],
           xlabel="Final observation status; every planned seed/instrumentation pass retained",
           title="Completion ledger | " + ", ".join(report["environment_labels"]))
    ax.invert_yaxis()
    ax.tick_params(axis="x", labelrotation=25)
    save(fig, "F0_completion_coverage", "All planned observations, including failures, externally censored runs and budget-not-run rows. Timing and memory replays are distinct instrumentation modes, not additional independent datasets.")

    bounds, disclosures = ambiguity_tables(data["privacy"])
    write_csv(output / "exact_and_bounds.csv", bounds, IDENTITY + ("name", "status"))
    write_csv(output / "disclosures.csv", disclosures, IDENTITY + ("prior", "known_count"))
    for item in data["privacy"]:
        if item.get("measurement") == "timing" and item.get("privacy", {}).get("enumeration", {}).get("status") != "completed":
            report["not_rendered"].append({"kind": "exact_bound_gap", "job_id": item.get("job_id"),
                                           "reason": "Exact enumeration unavailable; counts/bounds retain their separate statuses in exact_and_bounds.csv"})
    for job in sorted({row["job_id"] for row in bounds} if detail else set()):
        usable = [row for row in bounds if row["job_id"] == job and row.get("parent_status") == "ok"
                  and row.get("exact_enumeration_status") == "completed"
                  and finite_number(row.get("gap_bits_to_exact_count")) is not None]
        if not usable:
            report["not_rendered"].append({"kind": "bound_gap", "job_id": job,
                                           "reason": "Exact completed enumeration and finite gaps are required; bounds alone are not measured entropy."})
            continue
        fig, ax = plt.subplots(figsize=(7.1, max(3.1, 0.28 * len(usable))))
        ax.scatter([row["gap_bits_to_exact_count"] for row in usable], range(len(usable)),
                   color="#146B8C", marker="o")
        ax.set(yticks=range(len(usable)), yticklabels=[row["name"] for row in usable],
               xlabel="log2(exact world count) − log2(count lower bound) [bits]",
               title=f"{job}\n{usable[0]['provenance']} | {usable[0]['backend']} | {usable[0]['environment_label']}")
        ax.invert_yaxis()
        ax.axvline(0, color="#555555", linewidth=0.6)
        save(fig, "F1_bound_gaps__" + safe_name(job),
             "Exact finite candidate family. Bit gaps compare counts; posterior interpretation requires the explicitly stated uniform-mirror and conditional-exchangeable-prior model. Constructed and sampled families are identified separately.")

    for job, prior in sorted({(row["job_id"], row["prior"]) for row in disclosures} if detail else set()):
        selected = [row for row in disclosures if (row["job_id"], row["prior"]) == (job, prior)
                    and row.get("parent_status") == "ok"]
        selected.sort(key=lambda row: row["known_count"])
        if not selected:
            continue
        fig, axes = plt.subplots(1, 2, figsize=(8, 3.1))
        for key, ax, label in (("pointwise_min_entropy_bits", axes[0], "Pointwise posterior min-entropy [bits]"),
                               ("uniquely_determined_undisclosed_count", axes[1], "Undisclosed records uniquely determined")):
            points = [(row["known_count"], finite_number(row.get(key))) for row in selected]
            points = [(x, y) for x, y in points if y is not None]
            if points:
                ax.plot(*zip(*points), marker="o", linewidth=1.2, color="#9D3B44")
            ax.set(xlabel="Number of known records (fixed permutation prefix)", ylabel=label)
        fig.suptitle(f"{job} | prior={prior}\n{selected[0]['environment_label']}", fontsize=10)
        fig.tight_layout()
        save(fig, "F4_disclosure__" + safe_name(job + "__" + prior),
             "Exact posterior recomputed after each disclosed prefix under this named prior. No original or residual-histogram D3 bound is applied after disclosure. Same-family points are not independent experiments.")

    # Additional cost panels use only fields explicitly defined by the worker.
    _cost_panels(data, output, report, plt, save, detail=detail)
    if not detail:
        _compact_panels(data, bounds, disclosures, report, plt, save)
    for item in report["figures"]:
        item["sha256"] = {extension: hashlib.sha256((output / (item["stem"] + extension)).read_bytes()).hexdigest()
                          for extension in (".svg", ".png")}
    (output / "figure-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def _cost_panels(data, output, report, plt, save, detail=False):
    # Kept separate from the exact-posterior path so no missing costs can be
    # manufactured by interpreting a logical count as an encrypted byte metric.
    write_csv(output / "timing_observations_completed_only.csv", timing_rows(data["timings"]), IDENTITY)
    write_csv(output / "query_observations_completed_only.csv", timing_rows(data["queries"]), IDENTITY)
    memory = [{**{key: row.get(key) for key in IDENTITY}, "status": row.get("status"),
               "sampled_peak_rss_bytes": row.get("sampled_peak_rss_bytes"),
               "rss_status": row.get("rss_status"),
               **row.get("summary", {})}
              for row in data["runs"] if row.get("measurement") in {"memory", "rss"}]
    write_csv(output / "memory_observations.csv", memory, IDENTITY)
    structural = []
    for row in data["runs"]:
        if row.get("measurement") != "timing":
            continue
        summary = row.get("summary", {})
        structural.append({**{key: row.get(key) for key in IDENTITY},
                           "status": row.get("status"),
                           "provenance": summary.get("planned_input_provenance") or summary.get("input_provenance"),
                           **summary})
    write_csv(output / "paired_structural_and_setup.csv", structural, IDENTITY + ("status",))
    if not detail:
        return
    # A failed job may not have reached provenance assignment. Group by the
    # planned case identity, never by a success-only derived field; otherwise
    # failures would silently disappear from the cohort denominator.
    cohorts = sorted({(row["case_id"], row["backend"], row["sampler"]) for row in structural})
    for case, backend, sampler in cohorts:
        cohort = [row for row in structural if (row["case_id"], row["backend"], row["sampler"])
                  == (case, backend, sampler)]
        provenance = ", ".join(sorted({str(row["provenance"]) for row in cohort if row.get("provenance")})) or "unavailable"
        completed = [row for row in cohort if row["status"] == "ok"]
        label = f"{case} | {backend} | {sampler} | {provenance}"
        conditions = ", ".join(sorted({str(row["environment_label"]) for row in cohort}))
        observed = [row for row in completed if all(finite_number(row.get(key)) is not None
                    for key in ("baseline_pointers", "phantom_pointers"))]
        if observed:
            fig, ax = plt.subplots(figsize=(7.3, 3.6))
            for index, row in enumerate(observed):
                pair = [row["baseline_pointers"], row["phantom_pointers"]]
                ax.plot([index - .12, index + .12], pair, color="#888888", linewidth=.9)
                ax.scatter(index - .12, pair[0], color="#146B8C", marker="o", label="real-only" if index == 0 else None)
                ax.scatter(index + .12, pair[1], color="#C26922", marker="s", label="PhantomRange" if index == 0 else None)
            ax.set(xticks=range(len(observed)), xticklabels=[row["replicate_id"] for row in observed],
                   ylabel="Logical handle-pointer occurrences",
                   title=f"{label}\n{conditions}; completed {len(completed)}/{len(cohort)} planned timing jobs")
            ax.legend(frameon=False)
            save(fig, "F2_pointers__" + safe_name(label),
                 "Matched dataset/partition/handles; each connected pair is one independent data/mirror replicate. Counts are logical pointers, not encrypted-index bytes or total memory. Failed/censored jobs remain in coverage.csv.")
        else:
            report["not_rendered"].append({"kind": "paired_pointers", "cohort": label,
                                           "reason": "No completed paired pointer observations"})
        timing = [row for row in completed if all(finite_number(row.get(key)) is not None
                  for key in ("baseline_setup_total_ns", "phantom_setup_total_ns"))]
        if timing:
            fig, ax = plt.subplots(figsize=(7.3, 3.6))
            metrics = (("baseline_setup_total_ns", "real-only Setup", "o", "#146B8C"),
                       ("phantom_setup_total_ns", "PR Setup (constructed mirror)" if sampler == "constructed" else "PhantomRange Setup including sampling", "s", "#C26922"),
                       ("sample_mirror_ns", "SampleMirror only", "^", "#5B7859"))
            for offset, (key, title, marker, color) in zip((-.16, 0, .16), metrics):
                points = [(index + offset, finite_number(row.get(key))) for index, row in enumerate(timing)]
                points = [(x, y / 1e6) for x, y in points if y is not None]
                if points:
                    ax.scatter(*zip(*points), marker=marker, color=color, label=title)
            ax.set(xticks=range(len(timing)), xticklabels=[row["replicate_id"] for row in timing],
                   ylabel="Local measured time [ms]",
                   title=f"{label}\n{conditions}; conditional on completion ({len(completed)}/{len(cohort)} planned)")
            ax.legend(frameon=False, fontsize=8)
            save(fig, "F3_setup__" + safe_name(label),
                 "One Setup per completed pair. PhantomRange Setup includes sampler time when sampling runs; constructed fixtures load their explicit mirror instead. SampleMirror is shown separately when measured. Points are completion-conditioned observations, not unconditional estimates. All planned jobs and censors remain in coverage.csv.")
        else:
            report["not_rendered"].append({"kind": "setup", "cohort": label,
                                           "reason": "No complete paired Setup timings; partial stages are retained in raw exports"})

    query_rows = timing_rows(data["queries"])
    query_ids = sorted({row["job_id"] for row in query_rows})
    for job in query_ids:
        selected = [row for row in query_rows if row["job_id"] == job]
        # Exactly one structural observation per query, not per timing replay.
        first = [row for row in selected if row.get("scheme") == "phantomrange"
                 and finite_number(row.get("timing_repetition")) == 0]
        first.sort(key=lambda row: int(row["query_index"]))
        needed = ("exact_matches", "atom_alignment_false_positives", "mirror_added_false_positives")
        if first and all(all(finite_number(row.get(key)) is not None for key in needed) for row in first):
            fig, ax = plt.subplots(figsize=(max(6.5, .25 * len(first)), 3.6))
            bottom = [0.0] * len(first)
            for key, label, color in ((needed[0], "exact matches", "#146B8C"),
                                      (needed[1], "atom-alignment false positives", "#86A8BA"),
                                      (needed[2], "additional mirror false positives", "#C26922")):
                heights = [float(row[key]) for row in first]
                ax.bar(range(len(first)), heights, bottom=bottom, color=color, label=label)
                bottom = [left + right for left, right in zip(bottom, heights)]
            ax.set(xticks=range(len(first)), xticklabels=[row["query_index"] for row in first],
                   xlabel="Fixed query ID (same index; not independent datasets)",
                   ylabel="Distinct fetched records", title=f"{job}\n{first[0]['backend']} | {first[0]['environment_label']}")
            ax.legend(frameon=False, fontsize=8)
            save(fig, "F2_fetch_decomposition__" + safe_name(job),
                 "Structural counts use the first timing replay only. Exact matches plus atom-alignment false positives equal baseline candidates; added mirror false positives complete PhantomRange candidates. Ratios with zero answers are not invented.")
        latency = [row for row in selected if finite_number(row.get("local_pipeline_ns")) is not None]
        if latency:
            pairs = sorted({(int(row["timing_repetition"]), int(row["query_index"])) for row in latency})
            positions = {pair: index for index, pair in enumerate(pairs)}
            fig, ax = plt.subplots(figsize=(max(7, .12 * len(pairs)), 3.6))
            for scheme, color, marker in (("real_only", "#146B8C", "o"), ("phantomrange", "#C26922", "s")):
                points = [(positions[(int(row["timing_repetition"]), int(row["query_index"]))],
                           float(row["local_pipeline_ns"]) / 1e6)
                          for row in latency if row.get("scheme") == scheme]
                if points:
                    ax.scatter(*zip(*points), s=16, color=color, marker=marker, label=scheme)
            ax.set(xlabel="Fixed query/timing-repetition position (raw observations)",
                   ylabel="Local pipeline time [ms]; no network", title=f"{job}\n{latency[0]['backend']} | {latency[0]['environment_label']}")
            ax.legend(frameon=False)
            save(fig, "F5_local_pipeline__" + safe_name(job),
                 "Raw same-index query/timing repeats are shown without treating them as independent datasets. Backend identity separates logical, records-only and encrypted EMM measurements. This is local execution latency; no network is measured.")

    for row in memory:
        if row.get("status") != "ok":
            continue
        points = [(label, finite_number(row.get(key))) for key, label in
                  (("python_tracemalloc_peak_bytes", "Python traced allocation peak"),
                   ("sampled_peak_rss_bytes", "Sampled process RSS peak"))]
        points = [(label, value / 2**20) for label, value in points if value is not None]
        if not points:
            report["not_rendered"].append({"kind": "memory", "job_id": row["job_id"],
                                           "reason": "No available memory observations"})
            continue
        fig, ax = plt.subplots(figsize=(6.3, 2.8))
        ax.barh(range(len(points)), [value for _, value in points], color=["#146B8C", "#C26922"][:len(points)])
        ax.set(yticks=range(len(points)), yticklabels=[label for label, _ in points],
               xlabel="MiB; different instruments, not interchangeable",
               title=f"{row['job_id']}\n{row['backend']} | {row['environment_label']}")
        save(fig, "F5_memory__" + safe_name(row["job_id"]),
             "Separate memory/rss replay of the whole paired worker, including both indexes, raw records, validation and privacy. Only memory mode enables tracemalloc; rss mode does not. Tracemalloc excludes many native allocations. RSS is periodically sampled and is not an absolute process-memory peak. These values are not logical/serialized bytes or per-index memory.")


def _compact_panels(data, bounds, disclosures, report, plt, save):
    """At most four additional figures; facets never pool independent cases."""
    def grid(count, width=5.2, height=3.1, columns=2):
        columns = min(columns, max(1, count))
        rows = math.ceil(count / columns)
        fig, array = plt.subplots(rows, columns, figsize=(width * columns, height * rows), squeeze=False)
        axes = list(array.flat)
        for axis in axes[count:]:
            axis.set_visible(False)
        return fig, axes

    jobs = sorted({row["job_id"] for row in bounds if row.get("parent_status") == "ok"
                   and row.get("exact_enumeration_status") == "completed"
                   and finite_number(row.get("gap_bits_to_exact_count")) is not None})
    if jobs:
        fig, axes = grid(len(jobs), width=6.2, height=3.7)
        for ax, job in zip(axes, jobs):
            selected = [row for row in bounds if row["job_id"] == job
                        and finite_number(row.get("gap_bits_to_exact_count")) is not None]
            ax.scatter([row["gap_bits_to_exact_count"] for row in selected], range(len(selected)),
                       s=18, color="#146B8C")
            ax.set(yticks=range(len(selected)), yticklabels=[row["name"] for row in selected],
                   xlabel="Exact log2(worlds) − log2(bound) [bits]",
                   title=f"{job}\n{selected[0]['provenance']} | {selected[0]['backend']}")
            ax.tick_params(axis="y", labelsize=7)
            ax.invert_yaxis()
            ax.axvline(0, color="#555555", linewidth=.6)
        fig.suptitle("Finite count-bound gaps | " + ", ".join(report["environment_labels"]), fontsize=11)
        fig.tight_layout()
        save(fig, "F1_bound_gaps_compact",
             "Each facet is one exact finite family; constructed and sampled provenance is explicit. No graph-distribution pooling. Gap is log2(exact count)-log2(lower bound), not an independently measured entropy difference. Uniform posterior interpretation requires the stated model.")

    planned = [row for row in data["runs"] if row.get("measurement") == "timing"]
    cohorts = sorted({(row["case_id"], row["backend"], row["sampler"]) for row in planned})
    if cohorts:
        pointer_fig, pointer_axes = grid(len(cohorts), height=3.15)
        setup_fig, setup_axes = grid(len(cohorts), height=3.15)
        for group, pa, sa in zip(cohorts, pointer_axes, setup_axes):
            case, backend, sampler = group
            cohort = [row for row in planned if (row["case_id"], row["backend"], row["sampler"]) == group]
            completed = [row for row in cohort if row["status"] == "ok"]
            title = f"{case}\n{backend} / {sampler}; complete {len(completed)}/{len(cohort)} planned"
            for axis in (pa, sa):
                axis.set_title(title, fontsize=9)
            pp = [row for row in completed if all(finite_number(row.get("summary", {}).get(key)) is not None
                  for key in ("baseline_pointers", "phantom_pointers"))]
            for index, row in enumerate(pp):
                summary = row["summary"]
                pa.plot([index - .12, index + .12], [summary["baseline_pointers"], summary["phantom_pointers"]],
                        color="#888888", linewidth=.7)
                pa.scatter(index - .12, summary["baseline_pointers"], s=24, color="#146B8C", marker="o",
                           label="real-only" if index == 0 else None)
                pa.scatter(index + .12, summary["phantom_pointers"], s=24, color="#C26922", marker="s",
                           label="PhantomRange" if index == 0 else None)
            if pp:
                pa.set(xticks=range(len(pp)), xticklabels=[row["replicate_id"] for row in pp])
                pa.set_xlim(-.5, len(pp) - .5)
                pa.set_ylim(bottom=0)
                pa.legend(frameon=False, fontsize=7)
            else:
                pa.text(.5, .5, "No completed paired observation", ha="center", transform=pa.transAxes, fontsize=8)
                pa.set_xticks([])
                pa.set_yticks([])
            pa.set_ylabel("Logical pointer occurrences")
            tt = [row for row in completed if all(finite_number(row.get("summary", {}).get(key)) is not None
                  for key in ("baseline_setup_total_ns", "phantom_setup_total_ns"))]
            for offset, key, name, color, marker in (
                (-.16, "baseline_setup_total_ns", "real-only Setup", "#146B8C", "o"),
                (0, "phantom_setup_total_ns", "PR Setup (constructed)" if sampler == "constructed" else "PR Setup incl. sampling", "#C26922", "s"),
                (.16, "sample_mirror_ns", "SampleMirror", "#5B7859", "^")):
                points = [(i + offset, finite_number(row["summary"].get(key))) for i, row in enumerate(tt)]
                points = [(x, y / 1e6) for x, y in points if y is not None]
                if points:
                    sa.scatter(*zip(*points), s=24, marker=marker, color=color, label=name)
            if tt:
                sa.set(xticks=range(len(tt)), xticklabels=[row["replicate_id"] for row in tt])
                sa.set_xlim(-.5, len(tt) - .5)
                sa.set_ylim(bottom=0)
                sa.legend(frameon=False, fontsize=7)
            else:
                sa.text(.5, .5, "No completed paired Setup", ha="center", transform=sa.transAxes, fontsize=8)
                sa.set_xticks([])
                sa.set_yticks([])
            sa.set_ylabel("Local time [ms], conditional on completion")
        for fig, title in ((pointer_fig, "Paired logical storage"), (setup_fig, "Setup observations; no unconditional estimate")):
            fig.suptitle(title + " | " + ", ".join(report["environment_labels"]), fontsize=11)
            fig.tight_layout()
        save(pointer_fig, "F2_pointers_compact",
             "Separate facets retain each case/backend/sampler and every planned replicate denominator. Connected points compare matched baseline and PhantomRange logical pointers. They are not encrypted-index bytes. Per-query false-positive decomposition is in the CSV tables and --detail panels.")
        save(setup_fig, "F3_setup_compact",
             "Separate facets show individual completed timing jobs, conditional on completion. All planned jobs remain in each facet denominator and coverage.csv. PR Setup includes sampling; SampleMirror is separately shown when it actually ran. Queries and timing repeats are not independent dataset repetitions.")

    keys = sorted({(row["job_id"], row["prior"]) for row in disclosures if row.get("parent_status") == "ok"})
    if keys:
        fig, axes = grid(len(keys), width=4.5, height=2.65, columns=3)
        for ax, (job, prior) in zip(axes, keys):
            selected = sorted((row for row in disclosures if (row["job_id"], row["prior"]) == (job, prior)
                               and row.get("parent_status") == "ok"), key=lambda row: row["known_count"])
            ax.plot([row["known_count"] for row in selected],
                    [row["pointwise_min_entropy_bits"] for row in selected],
                    color="#9D3B44", marker="o", linewidth=1.1, markersize=3)
            ax.set(xlabel="Known-record prefix length", ylabel="Pointwise min-entropy [bits]",
                   title=f"{job}\n{prior}")
            ax.title.set_fontsize(8)
        fig.suptitle("Explicit-prior disclosure sensitivity | " + ", ".join(report["environment_labels"]), fontsize=11)
        fig.tight_layout()
        save(fig, "F4_disclosure_compact",
             "Each fixed-family/prior facet recomputes the exact posterior after the specified disclosure. No original or residual-histogram D3 bound is applied. Undisclosed singleton counts, support and guessing probability remain in disclosures.csv; --detail adds singleton panels. No cross-family pooling.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--detail", action="store_true",
                        help="render per-job false-positive, local-pipeline and memory panels instead of compact facets")
    args = parser.parse_args()
    try:
        # A standard local installation usually has a writable cache. Isolated
        # environments may not; use a disposable cache only when not configured.
        with tempfile.TemporaryDirectory(prefix="phantomrange-plot-cache-") as cache:
            added = []
            for name, value in (("MPLCONFIGDIR", cache), ("XDG_CACHE_HOME", cache)):
                if name not in os.environ:
                    os.environ[name] = value
                    added.append(name)
            try:
                report = render(args.input.resolve(), args.output.resolve(), detail=args.detail)
            finally:
                for name in added:
                    os.environ.pop(name, None)
    except (ValueError, OSError, RuntimeError, KeyError) as exc:
        parser.exit(2, f"error: {exc}\n")
    print(json.dumps({"figures": len(report["figures"]), "output": str(args.output),
                      "not_rendered": report["not_rendered"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

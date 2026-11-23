#!/usr/bin/env python3
"""Regenerate D4 r4 Table S1 from existing, hash-identified Windows evidence.

This performs arithmetic on saved query observations. It does not import the
benchmark framework or run sampling, encryption, timing, or memory experiments.
Only a new output directory is written; source files are never modified.
"""
from __future__ import annotations

import argparse
import csv
from fractions import Fraction
import hashlib
from pathlib import Path


QUERIES_SHA256 = "6471eff7e80d006f6a7b50f2d8d02a84a696f9bd648c94015c7cb12da2514998"
DERIVED_SHA256 = "e0752036029f6bea9e92f345aad7fe962cb0f10a26021cb7beb1b3a6697502b4"
DERIVED_PATH = "notes/research/D4/r3/derived/costs-query-seed-means.csv"
RAW_PATH = "aesgcm/results/queries.csv"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def checked_rows(path: Path, digest: str) -> list[dict[str, str]]:
    require(hashlib.sha256(path.read_bytes()).hexdigest() == digest,
            f"Input SHA-256 differs from reviewed evidence: {path}")
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def build_rows(queries: Path, seed_means: Path) -> list[dict]:
    raw = checked_rows(queries, QUERIES_SHA256)
    derived = checked_rows(seed_means, DERIVED_SHA256)
    indexed = {(r["job_id"], r["scheme"]): (line, r)
               for line, r in enumerate(derived, 2)
               if r["cohort"] == "aesgcm" and r["measurement"] == "timing"}
    require(len(indexed) == 16, "Expected 16 AES timing scheme/seed means")
    output = []
    for n in (32, 128):
        for backend in ("records", "encrypted"):
            for seed in ("r21", "r22"):
                job_id = f"{backend}_{n}__{seed}__timing"
                row = {
                    "N": n, "A": 4, "backend": backend, "replicate_id": seed,
                    "job_id": job_id, "queries_per_seed": 24,
                    "replays_per_query": 2, "measurement": "timing",
                    "source_derived_csv": DERIVED_PATH, "source_raw_csv": RAW_PATH,
                }
                for scheme in ("real_only", "phantomrange"):
                    line, recorded = indexed[(job_id, scheme)]
                    observations = [(k, r) for k, r in enumerate(raw, 2)
                                    if r["job_id"] == job_id and r["scheme"] == scheme]
                    require(len(observations) == 48, f"Incomplete query observations: {job_id}/{scheme}")
                    require({(int(r["query_index"]), int(r["timing_repetition"]))
                             for _, r in observations} == {(q, t) for q in range(24) for t in range(2)},
                            f"Query/replay identities differ: {job_id}/{scheme}")
                    require(all(r["measurement"] == "timing" and r["parent_status"] == "ok"
                                for _, r in observations), f"Unexpected status/mode: {job_id}/{scheme}")
                    total = sum(int(r["local_pipeline_ns"]) for _, r in observations)
                    mean = Fraction(total, len(observations))
                    require(float(mean) == float(recorded["mean_local_pipeline_ns"]),
                            f"Saved derived mean differs from exact arithmetic: {job_id}/{scheme}")
                    source_lines = ",".join(str(k) for k, _ in observations)
                    require(source_lines == recorded["source_lines"], "Raw line lineage changed")
                    row[f"{scheme}_mean_ns_fraction"] = str(mean)
                    row[f"{scheme}_mean_ms"] = format(float(mean / 1_000_000), ".12f")
                    row[f"{scheme}_derived_line"] = line
                    row[f"{scheme}_raw_lines"] = source_lines
                output.append(row)
    return output


def standalone_tex(rows: list[dict]) -> str:
    lines = []
    for row in rows:
        means = [Fraction(row[f"{scheme}_mean_ns_fraction"]) / 1_000_000
                 for scheme in ("real_only", "phantomrange")]
        scope = "Records" if row["backend"] == "records" else "EMM + records"
        lines.append(f"{row['N']} & {scope} & {row['replicate_id']} & "
                     f"{float(means[0]):.6f} & {float(means[1]):.6f} " + r"\\")
    return r"""% PROPOSED D4 r4 supplementary material. Not integrated into the manuscript.
\documentclass[10pt,letterpaper]{article}
\usepackage[margin=1in]{geometry}
\usepackage{booktabs}
\renewcommand{\thetable}{S\arabic{table}}
\begin{document}
\begin{table}[ht]
\centering
\caption{Individual seed means for local query latency.}
\label{tab:d4-supp-query-seeds}
\begin{tabular}{rllrr}
\toprule
$N$ & Encrypted scope & Seed & Real-only (ms) & PhantomRange (ms) \\
\midrule
""" + "\n".join(lines) + r"""
\bottomrule
\end{tabular}
\end{table}

Each entry is the arithmetic mean of 24 queries replayed twice on one index,
converted from integer nanoseconds to milliseconds. The main-paper query table
then averages the two seed means with equal weights. Records encrypts only the
record store; EMM + records also encrypts postings. All cells have four atoms.
The backends and instrumentation passes reuse the same data, mirror and workload
for a given size and seed. They are not additional independent instances.

For records-only encryption at $N=128$, the PhantomRange seed means are
0.504079 and 0.839675\,ms, giving a two-seed mean of 0.671877\,ms.
These descriptive observations neither identify the cause of variation nor
support confidence intervals, a significance claim, or a conclusion that one
backend is intrinsically faster. No network latency is included.

This table reuses the original Windows AES-GCM timing observations; no new
benchmark was run. The accompanying CSV records exact rational means in
nanoseconds and the source CSV line numbers. The generator validates the raw
and derived input SHA-256 values before producing this table.
\end{document}
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queries", type=Path, required=True,
                        help="Original AES results/queries.csv, extracted without byte changes")
    parser.add_argument("--seed-means", type=Path, required=True,
                        help="Reviewed r3 derived/costs-query-seed-means.csv")
    parser.add_argument("--output", type=Path, required=True,
                        help="New output directory; an existing directory is rejected")
    args = parser.parse_args()
    require(not args.output.exists(), f"Output must be a new directory: {args.output}")
    rows = build_rows(args.queries, args.seed_means)
    args.output.mkdir(parents=True, exist_ok=False)
    with (args.output / "query-seed-means.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (args.output / "query-seed-means.tex").write_text(standalone_tex(rows), encoding="utf-8")
    print("Validated 16 scheme/seed means from 768 saved query rows; generated Table S1 CSV/LaTeX. No benchmark executed.")


if __name__ == "__main__":
    main()

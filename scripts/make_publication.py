"""Generate four compact tables and one figure from audited Windows exports.

Inputs are derived CSVs produced by the read-only audit scripts. This script
never runs a sampler, fills censored values, or treats query replays as seeds.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def table(path, caption, label, columns, header, lines, note="", wide=False):
    env = "table*" if wide else "table"
    path.write_text(
        f"\\begin{{{env}}}[htbp]\n\\caption{{{caption}}}\n\\label{{{label}}}\n"
        "\\centering\n\\footnotesize\n\\setlength{\\tabcolsep}{3pt}\n"
        f"\\begin{{tabular}}{{{columns}}}\n\\toprule\n{header} \\\\\n\\midrule\n" +
        "\n".join(line + r" \\" for line in lines) +
        "\n\\bottomrule\n\\end{tabular}\n" +
        ("\\par\\smallskip\\raggedright " + note + "\n" if note else "") +
        f"\\end{{{env}}}\n", encoding="utf-8")


def extent(values, digits=None):
    low, high = min(values), max(values)
    fmt = (lambda x: f"{x:.{digits}f}") if digits is not None else str
    return fmt(low) if low == high else fmt(low) + "--" + fmt(high)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--derived", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output
    output.mkdir(parents=True, exist_ok=False)
    tables, figures = output / "tables", output / "figures"
    tables.mkdir(); figures.mkdir()
    jobs = read(args.derived / "setup-observations.csv")
    exact = read(args.derived / "uncertainty-compact.csv")
    aes = read(args.derived / "costs-aesgcm-summary.csv")
    assert len(jobs) == 105
    # Table 1: per-cohort coverage, not an independent-sample count.
    protocol = []
    specifications = [
        ("Pilot", "pilot", None, r"8--40", "1--2", "T/M"),
        ("Core", "core", None, r"8--10,000", "3", "T/M"),
        ("Follow-up", "followup", None, r"8, 128", "replay", "T/R"),
        ("Records only", "aesgcm", "records", "32, 128", "2", "T/R"),
        ("EMM + records", "aesgcm", "encrypted", "32, 128", "2", "T/R")]
    lines = []
    for name, cohort, backend, n, reps, modes in specifications:
        rows = [r for r in jobs if r["cohort"] == cohort and (backend is None or r["backend"] == backend)]
        counts = {s: sum(r["status"] == s for r in rows) for s in ("ok", "timeout", "error", "infeasible")}
        protocol.append({"group": name, "N": n, "seed_pairs_per_cell": reps,
                         "instrumentation": modes, "planned": len(rows), **counts})
        lines.append(f"{name} & {n} & {reps} & {modes} & {len(rows)} & " +
                     "/".join(str(counts[s]) for s in ("ok", "timeout", "error", "infeasible")))
    write_csv(tables / "protocol.csv", protocol)
    table(tables / "d4-protocol-r4.tex", "Protocol and original execution coverage.",
          "tab:d4-protocol", "llrlrr", r"Cohort & $N$ & Seeds & Mode & Jobs & C/TO/E/I", lines,
          r"Seeds is the number of replicates per parameter cell; Follow-up reruns Core replicates. "
          r"A slash in Mode separates the modes of separately executed jobs. "
          r"Modes: T, timing; M, allocation tracking plus resident set size (RSS) polling; R, RSS polling only. "
          r"C/TO/E/I: completed/timed-out/error/infeasible jobs. Replayed instrumentation and follow-up runs are not additional independent seeds.")
    # Table 2: the three Core seeds per histogram. A Core seed whose timing pass did not
    # complete is represented by the Follow-up rerun of the same instance (same case and
    # replicate), which the table note states.
    privacy = []; lines = []
    specs = [("unit8", r"\((1^8)\)"), ("balanced8", r"\((2^4)\)"),
             ("skew8", r"\((4,2,1,1)\)"), ("nonpower8", r"\((2,2,0,2,2)\)")]
    for case, label in specs:
        rows = [r for r in exact if r["cohort"] == "core" and r["case_id"] == case]
        core_seeds = {r["replicate_id"] for r in rows}
        reruns = [r for r in exact if r["cohort"] == "followup" and r["case_id"] == case
                  and r["replicate_id"] not in core_seeds]
        rows = sorted(rows + reruns, key=lambda r: r["replicate_id"])
        assert len({r["replicate_id"] for r in rows}) == len(rows) == 3
        assert [r["replicate_id"] for r in reruns] == (["r13"] if case == "nonpower8" else [])
        vals = {k: [int(r[k]) for r in rows] for k in
                ("exact_worlds", "histogram_bound", "support_after_1", "unique_undisclosed_after_1")}
        gaps = [float(r["histogram_gap_bits"]) for r in rows]
        item = {"case_id": case, "seeds_included": len(rows), "seeds_planned": 3,
                "seeds_from_followup_rerun": len(reruns),
                "worlds": extent(vals["exact_worlds"]), "histogram_bound": extent(vals["histogram_bound"]),
                "gap_bits": extent(gaps, 3), "support_after_one": extent(vals["support_after_1"]),
                "additional_determined_after_one": extent(vals["unique_undisclosed_after_1"]),
                "source_jobs": ";".join(r["job_id"] for r in rows)}
        privacy.append(item)
        lines.append(f"{label} & {len(rows)}/3 & {item['worlds']} & {item['histogram_bound']} & "
                     f"{item['gap_bits']} & {item['support_after_one']} & {item['additional_determined_after_one']}")
    write_csv(tables / "uncertainty.csv", privacy)
    table(tables / "d4-uncertainty-r4.tex",
          "Exact consistent-assignment counts for eight-record instances, histogram bounds, and disclosure sensitivity.",
          "tab:d4-uncertainty", "lrrrrrr",
          r"Histogram & Seeds & \(|\mathcal L|\) & \(B_{\mathrm{hist}}\) & Gap & \(|\mathcal L_1|\) & \(U_1\)", lines,
          r"\((c^k)\) denotes \(k\) repeats of \(c\). Seeds gives included/planned Core seeds. "
          r"Ranges span the three Core seeds; they are not confidence intervals. "
          r"For \((2,2,0,2,2)\), the values of the third seed come from the Follow-up rerun of the same instance, "
          r"because its Core timing pass ended with an error. "
          r"Gap is \(\log_2(|\mathcal L|/B_{\mathrm{hist}})\) bits before disclosure. "
          r"\(\mathcal L_1\) contains the consistent assignments that agree with the disclosed real atom of one record. "
          r"\(U_1\) counts additional records whose real atoms are uniquely determined. "
          r"No histogram bound, whether from the original or from the residual histogram, is applied after disclosure.")
    # Table 3: actual encrypted backend per-seed bytes, not logical/system cost.
    storage = []; lines = []
    encrypted = [r for r in jobs if r["cohort"] == "aesgcm" and r["backend"] == "encrypted"
                 and r["measurement"] == "timing" and r["status"] == "ok"]
    assert len(encrypted) == 4
    for r in encrypted:
        item = {k: r[k] for k in ("N", "replicate_id", "baseline_pointers", "phantom_pointers",
                 "baseline_emm_serialized_bytes", "phantom_emm_serialized_bytes",
                 "baseline_three_component_serialized_bytes", "phantom_three_component_serialized_bytes",
                 "baseline_record_store_serialized_bytes", "source_job_result")}
        storage.append(item)
        size = lambda key: f"{int(r[key]):,}"  # thousands separators in byte counts
        lines.append(f"{r['N']} & {r['replicate_id']} & {r['baseline_pointers']}/{r['phantom_pointers']} & "
                     f"{size('baseline_emm_serialized_bytes')}/{size('phantom_emm_serialized_bytes')} & "
                     f"{size('baseline_three_component_serialized_bytes')}/{size('phantom_three_component_serialized_bytes')}")
    write_csv(tables / "encrypted-storage.csv", storage)
    table(tables / "d4-storage-r4.tex", "Paired storage for the EMM + records backend.",
          "tab:d4-storage", "rr r r r", r"\(N\) & Seed & Pointers & EMM bytes & Total bytes", lines,
          r"Entries are Real-only/PhantomRange; r21 and r22 label the two replicates. "
          r"Total is index + record store + public-parameter JSON, excluding runtime objects, filesystem overhead, and network framing. "
          r"The shared record-store size is 5,820 bytes at \(N=32\) and 23,196 bytes at \(N=128\).")
    # Table 4: two seed means; no statistical claim from 96 repeated query rows.
    latency = []; lines = []
    for r in sorted(aes, key=lambda r: (int(r["N"]), r["backend"] != "records")):
        item = {"N": r["N"], "backend": r["backend"], "independent_seeds": 2}
        for scheme in ("real_only", "phantomrange"):
            item[scheme + "_ms"] = float(r[scheme + "_mean_local_pipeline_ns_mean_of_two_seed_means"]) / 1e6
            item[scheme + "_fetches"] = float(r[scheme + "_mean_distinct_fetches_mean_of_two_seed_means"])
        latency.append(item)
        name = "Records only" if r["backend"] == "records" else "EMM + records"
        lines.append(f"{r['N']} & {name} & {item['real_only_ms']:.3f}/{item['phantomrange_ms']:.3f} & "
                     f"{item['real_only_fetches']:.2f}/{item['phantomrange_fetches']:.2f}")
    write_csv(tables / "local-query.csv", latency)
    table(tables / "d4-query-r4.tex", "Paired local query latency and distinct record fetches.",
          "tab:d4-query", "rlrr", r"\(N\) & Encrypted scope & Time (ms) & Fetches", lines,
          r"Entries are Real-only/PhantomRange. "
          r"For each seed, we run each of the 24 queries twice and average the measurements separately for latency and fetch count. "
          r"For each metric, we then take the arithmetic mean of the two seed means. "
          r"Records only encrypts the record store alone; EMM + records also encrypts the posting lists. No network latency is included.")
    # One journal-width figure, separate categorical profiles instead of N-only trends.
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 8, "axes.titlesize": 8, "axes.labelsize": 8,
                         "xtick.labelsize": 7, "ytick.labelsize": 7, "svg.fonttype": "none"})
    panels = [
        ("(a) Logical, conditional", "core", ["conditional32", "conditional128", "coarse128"],
         ["32 / 16\nload 2", "128 / 64\nload 2", "128 / 3\n$(64,32,32)$"]),
        ("(b) Logical, rejection", "core", ["rejection32", "rejection128", "rejection2000", "rejection10000"],
         ["32 / 16", "128 / 64", "2k / 1k", "10k / 5k"]),
        ("(c) AES-GCM, conditional", "aesgcm", ["encrypted_32", "encrypted_128"],
         ["32 / 4\n$(8,8,8,8)$", "128 / 4\n$(32,32,32,32)$"])]
    fig, axes = plt.subplots(1, 3, figsize=(7.16, 3.0), sharey=True)
    fig.subplots_adjust(left=.09, right=.99, bottom=.30, top=.79, wspace=.17)
    plotted = []
    metrics = [("baseline_setup_total_ns", "Real-only Setup", "o", -.23),
               ("phantom_setup_total_ns", "PhantomRange Setup", "^", 0),
               ("sample_mirror_ns", "SampleMirror", "x", .23)]
    for ax, (title, cohort, cases, labels) in zip(axes, panels):
        for x, case in enumerate(cases):
            planned = [r for r in jobs if r["cohort"] == cohort and r["case_id"] == case and r["measurement"] == "timing"]
            complete = [r for r in planned if r["status"] == "ok"]
            assert len(complete) == len(planned)  # Selection uses only fully covered timing cells.
            for index, r in enumerate(complete):
                for key, label, marker, offset in metrics:
                    y = int(r[key]) / 1e6
                    ax.scatter(x + offset + (index - (len(complete)-1)/2)*.055, y,
                               marker=marker, s=18, color="black", linewidths=.8,
                               facecolors="none" if marker != "x" else "black",
                               label=label if x == index == 0 else None)
                    plotted.append({"panel": title, "cohort": cohort, "job_id": r["job_id"],
                                    "case_id": case, "stage": key, "nanoseconds": r[key],
                                    "milliseconds": y, "completed": len(complete), "planned": len(planned),
                                    "source_job_result": r["source_job_result"]})
        ax.set_title(title, pad=8)
        ax.set_xticks(range(len(cases)), labels)
        ax.set_yscale("log")
        ax.set_xlim(-.55, len(cases)-.45)
        ax.grid(axis="y", which="major", linewidth=.4, color=".8")
        ax.set_xlabel("records $N$ / atoms $A$")
    fig.align_xlabels(axes)
    axes[0].set_ylabel("Time (ms; logarithmic scale)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncols=3, frameon=False,
               bbox_to_anchor=(.53, .995), handletextpad=.25, columnspacing=1)
    for suffix in ("svg", "png"):
        fig.savefig(figures / ("d4-setup-r4." + suffix), dpi=600,
                    metadata={"Date": None} if suffix == "svg" else None)
    plt.close(fig)
    write_csv(figures / "setup-points.csv", plotted)
    manifest = {"main_figures": 1, "main_tables": 4,
                "figure_scope": "Only original Windows Core/AES completed timing passes; categorical profiles, no N-only trend. Rejection panel has load two in every atom; other profiles are explicitly labeled.",
                "sampling_units": "Three seed pairs per Core cell; two per AES cell. Other modes/followup never enlarge these counts.",
                "input_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in sorted(args.derived.glob('*.csv'))},
                "outputs": {str(p.relative_to(output)): hashlib.sha256(p.read_bytes()).hexdigest()
                            for p in sorted(output.rglob('*')) if p.is_file()}}
    (output / "publication-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print("Generated 4 tables and 1 figure; all source rows retained in CSVs.")


if __name__ == "__main__":
    main()

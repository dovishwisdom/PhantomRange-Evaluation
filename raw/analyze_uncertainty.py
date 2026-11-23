"""Audit existing Windows privacy exports; never run a sampler or benchmark.

Finite re-enumeration applies only to saved <=16-record instances. Large-instance
bounds are algebraic checks, never entropy measurements. Supplied graph summaries
for large instances cannot independently reconstruct omitted alpha/mirror values.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from fractions import Fraction
import hashlib
import itertools
import json
import math
from pathlib import Path
import random

D3_SHA256 = "fcd0ba6aa3068f40216a7b94b192b36ff4125e49599796eb8c9ff675012cdefe"
COHORTS = {"pilot": "original-pilot/pilot", "core": "original-core/core",
           "followup": "r2-followup/validation-rss", "aesgcm": "aesgcm/results"}


def rational(data):
    def integer(value):
        return int(value["value"], 16) if isinstance(value, dict) else value
    return Fraction(integer(data["numerator"]), integer(data["denominator"]))


def exact(value):
    value = Fraction(value)
    return f"{value.numerator}/{value.denominator}"


def bits(value):
    value = Fraction(value)
    return math.log2(value.numerator) - math.log2(value.denominator)


def degree(n):
    return Fraction(math.prod(math.comb(2*x, x) for x in n), 1 << sum(n))


def permanent(n):
    N = sum(n)
    if not N:
        return Fraction(1)
    result = Fraction(math.factorial(N), N ** N)
    for x in n:
        if x:
            result *= Fraction((2*x)**x, math.factorial(x))
    return result


def ceiling(value):
    return -(-value.numerator // value.denominator)


def histogram_bounds(n):
    S, W = degree(n), permanent(n)
    return {"max_load_cycle": 1 << max(n), "degree_S_raw": S,
            "degree_2ceilS": 2 * ceiling(S), "permanent_W_raw": W,
            "permanent_2ceilW_over2": 2 * ceiling(W / 2),
            "histogram_combined": max(1 << max(n), 2 * ceiling(S), 2 * ceiling(W / 2))}


def components(edges):
    active = set(itertools.chain.from_iterable(edges))
    parts = []
    while active:
        seen = {min(active)}
        while True:
            expanded = seen | {v for edge in edges if seen.intersection(edge) for v in edge}
            if expanded == seen:
                break
            seen = expanded
        parts.append(sorted(seen))
        active -= seen
    return parts


def csv_write(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def check_posterior(recorded, worlds, weights, known):
    selected = [(world, weight) for world, weight in zip(worlds, weights)
                if all(world[i] == atom for i, atom in known.items())]
    assert selected
    mass = sum(weight for _, weight in selected)
    guess = Fraction(max(weight for _, weight in selected), mass)
    unique = [i for i in range(len(worlds[0])) if i not in known
              and len({world[i] for world, _ in selected}) == 1]
    assert recorded["support_size"] == len(selected)
    assert rational(recorded["guess_probability"]) == guess
    assert rational(recorded["conditioning_probability_given_F_and_prior"]) == Fraction(mass, sum(weights))
    assert recorded["uniquely_determined_undisclosed_record_ids_zero_based"] == unique
    assert recorded["uniquely_determined_undisclosed_count"] == len(unique)
    assert math.isclose(recorded["pointwise_min_entropy_bits"], -bits(guess), abs_tol=1e-12)
    assert math.isclose(recorded["support_log2_bits"], math.log2(len(selected)), abs_tol=1e-12)
    assert rational(recorded["pointwise_min_entropy_exact_log2_ratio"]) == 1 / guess
    assert recorded["support_log2_exact_argument"] == len(selected)
    for marginal in recorded["marginals"]:
        i = marginal["record_id_zero_based"]
        counts = {}
        for world, weight in selected:
            counts[world[i]] = counts.get(world[i], 0) + weight
        assert {x["atom"]: rational(x["probability"]) for x in marginal["probabilities"]} == {
            atom: Fraction(total, mass) for atom, total in counts.items()}
    return {"support": len(selected), "guess_probability_exact": exact(guess),
            "pointwise_min_entropy_bits": -bits(guess),
            "unique_undisclosed": len(unique), "unique_record_ids": json.dumps(unique),
            "conditioning_probability_exact": exact(Fraction(mass, sum(weights)))}


def audit(evidence_root, repo_root, output):
    code = repo_root / "notes/research/D3/r1/verify_bounds.py"
    assert hashlib.sha256(code.read_bytes()).hexdigest() == D3_SHA256
    output.mkdir(parents=True, exist_ok=True)
    all_bounds, all_posteriors, compact, inputs, job_checks = [], [], [], [], []
    counters = Counter()
    for cohort, rel in COHORTS.items():
        root = evidence_root / rel
        runs = {x["job_id"]: x for x in map(json.loads, (root / "runs.jsonl").read_text(encoding="utf-8").splitlines())}
        rows = list(map(json.loads, (root / "privacy.jsonl").read_text(encoding="utf-8").splitlines()))
        assert len(rows) == len(runs)
        for name in ("privacy.jsonl", "runs.jsonl", "config.resolved.json"):
            p = root / name
            inputs.append({"path": f"{rel}/{name}", "sha256": hashlib.sha256(p.read_bytes()).hexdigest()})
        for row in rows:
            job_id, privacy = row["job_id"], row["privacy"]
            run = runs[job_id]
            result_path = root / run["result_path"]
            result = json.loads(result_path.read_text(encoding="utf-8"))
            assert row["parent_status"] == run["status"]
            assert result.get("privacy", {}) == privacy
            provenance = {"cohort": cohort, "job_id": job_id, "case_id": row["case_id"],
                          "replicate_id": row["replicate_id"], "mode": row["measurement"],
                          "sampler": row["sampler"], "experiment_provenance": privacy.get("input_provenance"),
                          "parent_status": run["status"], "source": f"{rel}/privacy.jsonl",
                          "source_job_result": f"{rel}/{run['result_path']}"}
            if not privacy:
                counters["missing_privacy_preserved"] += 1
                job_checks.append({**provenance, "status": "no_privacy_checkpoint", "not_replaced": True})
                continue
            counters["privacy_exports_checked"] += 1
            n = tuple(privacy["histogram"])
            N, A = sum(n), len(n)
            assert N > 0 and all(type(x) is int and x >= 0 for x in n) and 2 * max(n) <= N
            job = json.loads((root / "jobs" / job_id / "job.json").read_text(encoding="utf-8"))
            assert list(n) == job["case"]["dataset"]["histogram"]
            assert N == privacy["records"] and A == privacy["atom_count"]
            assert json.loads(result["summary"]["histogram_json"]) == list(n)
            assert privacy["enumeration"]["status"] in {"completed", "not_run_limit"}
            values = {"max_load_cycle": 1 << max(n)}
            if N <= privacy["limits_used"]["max_bound_records"]:
                values.update(histogram_bounds(n))
            structure = privacy["structural"]
            if structure["status"] == "computed":
                parts = structure["components_with_edges"]
                assert sorted(itertools.chain.from_iterable(parts)) == [a for a, x in enumerate(n) if x]
                cycles = structure["cycle_record_indices_zero_based"]
                assert len(cycles) == structure["cycle_count"]
                assert sorted(itertools.chain.from_iterable(cycles)) == list(range(N))
                assert all(len(cycle) >= 2 for cycle in cycles)
                values["component_max_load"] = 1 << sum(max(n[a] for a in part) for part in parts)
                values["cycle_decomposition"] = 1 << len(cycles)
                if N <= privacy["limits_used"]["max_bound_records"]:
                    values["component_histogram_product"] = math.prod(
                        histogram_bounds(tuple(n[a] for a in part))["histogram_combined"] for part in parts)
                    values["component_degree_2cS"] = (1 << len(parts)) * degree(n)
            worlds = None
            if privacy["enumeration"]["status"] == "completed":
                small = result["small_instance"]
                alpha, mirror = tuple(small["alpha"]), tuple(small["mirror"])
                assert N <= 16 and 1 << N <= 65536
                assert len(alpha) == len(mirror) == N and all(a != b for a, b in zip(alpha, mirror))
                assert Counter(alpha) == Counter(mirror) == Counter({a: x for a, x in enumerate(n) if x})
                edges = tuple(tuple(sorted((a, b))) for a, b in zip(alpha, mirror))
                worlds = [candidate for candidate in itertools.product(*edges)
                          if tuple(Counter(candidate)[a] for a in range(A)) == n]
                assert len(set(worlds)) == len(worlds) == privacy["enumeration"]["world_count"]
                assert alpha in worlds and mirror in worlds
                assert privacy["enumeration"]["endpoint_choices"] == 1 << N
                assert components(edges) == structure["components_with_edges"]
                # Reconstruct each recorded directed cycle and every permitted reversal.
                for cycle in cycles:
                    arcs = [(mirror[i], alpha[i]) for i in cycle]
                    assert len({a for a, _ in arcs}) == len(arcs)
                    assert all(arcs[i][1] == arcs[(i+1) % len(arcs)][0] for i in range(len(arcs)))
                if structure["cycle_family_materialization"] == "completed":
                    assert 1 << len(cycles) <= privacy["limits_used"]["max_cycle_family"]
                    reversed_worlds = set()
                    for choices in itertools.product((False, True), repeat=len(cycles)):
                        candidate = list(alpha)
                        for flip, cycle in zip(choices, cycles):
                            if flip:
                                for i in cycle:
                                    candidate[i] = mirror[i]
                        reversed_worlds.add(tuple(candidate))
                    assert len(reversed_worlds) == structure["materialized_cycle_family_size"] == 1 << len(cycles)
                    assert reversed_worlds <= set(worlds)
                counters["small_instances_independently_reenumerated_including_replays"] += 1
            for bound in privacy["bounds"]:
                name = bound["name"]
                value = None
                if bound["status"] == "computed":
                    value = rational(bound["value"]) if bound["value"] is not None else Fraction(1 << bound["power_of_two_exponent"])
                    assert value == values[name], (job_id, name)
                    assert math.isclose(bound["log2_value"], bits(value), abs_tol=1e-10)
                    if worlds is not None:
                        assert value <= len(worlds)
                        assert math.isclose(bound["gap_bits_to_exact_count"], math.log2(len(worlds)) - bits(value), abs_tol=1e-10)
                    else:
                        assert bound["gap_bits_to_exact_count"] is None
                    counters["computed_bounds_checked"] += 1
                else:
                    assert name not in values and bound["value"] is None
                all_bounds.append({**provenance, "N": N, "A": A, "histogram": json.dumps(n),
                                   "bound_name": name, "status": bound["status"],
                                   "lower_bound_exact": exact(value) if value is not None else None,
                                   "lower_bound_bits": bits(value) if value is not None else None,
                                   "exact_worlds": len(worlds) if worlds is not None else None,
                                   "gap_bits": bound["gap_bits_to_exact_count"],
                                   "source_field": f"privacy.bounds[name={name}]"})
            if worlds is None:
                assert all(p["status"] == "not_run_limit" for p in privacy["priors"])
                assert privacy["enumeration"]["world_count"] is None
            else:
                seed = job["replicate"]["disclosure_seed"]
                assert seed == privacy["disclosure_seed"] == privacy["disclosure_selection"]["seed"]
                order = list(range(N)); random.Random(seed).shuffle(order)
                assert privacy["disclosure_selection"]["record_order_zero_based"] == order
                before_by_name, after_by_name = {}, {}
                for prior in privacy["priors"]:
                    assert prior["status"] == "completed"
                    if prior["kind"] == "uniform":
                        weights = [1] * len(worlds)
                        assert prior["d3_privacy_applicable_before_disclosure"]
                    else:
                        matrix = [[4 if a == i % A else 1 for a in range(A)] for i in range(N)]
                        assert prior["weights"] == matrix
                        weights = [math.prod(matrix[i][a] for i, a in enumerate(world)) for world in worlds]
                        assert not prior["d3_privacy_applicable_before_disclosure"]
                    before = check_posterior(prior["before_disclosure"], worlds, weights, {})
                    before_by_name[prior["kind"]] = before
                    all_posteriors.append({**provenance, "prior": prior["kind"], "known_count": "before",
                                           **before, "source_field": f"privacy.priors[name={prior['name']}].before_disclosure"})
                    after_by_name[prior["kind"]] = {}
                    for d in prior["disclosures"]:
                        k = d["known_count"]
                        assert d["known_record_ids_zero_based"] == order[:k]
                        assert d["disclosed_atoms"] == [alpha[i] for i in order[:k]]
                        assert d["bounds_after_disclosure"] is None and not d["d3_original_or_residual_bound_applied"]
                        after = check_posterior(d, worlds, weights, {i: alpha[i] for i in order[:k]})
                        all_posteriors.append({**provenance, "prior": prior["kind"], "known_count": k,
                                               **after, "source_field": f"privacy.priors[name={prior['name']}].disclosures[known_count={k}]"})
                        after_by_name[prior["kind"]][k] = after
                        counters["conditioned_posteriors_recomputed"] += 1
                if row["measurement"] == "timing":
                    histbound = values["histogram_combined"]
                    strongest = max(values.values())
                    compact.append({**provenance, "N": N, "A": A, "histogram": json.dumps(n),
                                    "exact_worlds": len(worlds), "histogram_bound": histbound,
                                    "histogram_gap_bits": math.log2(len(worlds)) - bits(histbound),
                                    "strongest_computed_structural_bound": strongest,
                                    "uniform_guess": before_by_name["uniform"]["guess_probability_exact"],
                                    "uniform_min_entropy_bits": before_by_name["uniform"]["pointwise_min_entropy_bits"],
                                    "weighted_guess": before_by_name["record_weighted"]["guess_probability_exact"],
                                    "support_after_1": after_by_name["uniform"][1]["support"],
                                    "support_after_2": after_by_name["uniform"][2]["support"],
                                    "unique_undisclosed_after_1": after_by_name["uniform"][1]["unique_undisclosed"],
                                    "unique_undisclosed_after_2": after_by_name["uniform"][2]["unique_undisclosed"]})
            job_checks.append({**provenance, "status": "checked", "exact_worlds_recomputed": worlds is not None,
                               "large_graph_reconstructed": False if worlds is None else None,
                               "bound_scope": "histogram formulas and supplied structural summaries; no claim of large exact counts"})
    csv_write(output / "uncertainty-bounds.csv", all_bounds)
    csv_write(output / "uncertainty-posteriors.csv", all_posteriors)
    csv_write(output / "uncertainty-compact.csv", compact)
    aes_arithmetic = []
    for n, claimed in [((8,) * 4, 23180874),
                       ((32,) * 4, 236392481831020456809068937072853620)]:
        computed = histogram_bounds(n)
        assert computed["histogram_combined"] == claimed
        source_rows = [x for x in all_bounds if x["cohort"] == "aesgcm"
                       and x["histogram"] == json.dumps(n) and x["bound_name"] == "histogram_combined"]
        assert len(source_rows) == 8
        assert all(x["lower_bound_exact"] == exact(claimed) and x["exact_worlds"] is None for x in source_rows)
        aes_arithmetic.append({"raw_verified_histogram": list(n),
                               "bound": computed["histogram_combined"],
                               "log2_bound": bits(computed["histogram_combined"]),
                               "arithmetic_matches_secondary_report": True,
                               "matching_raw_job_ids": [x["job_id"] for x in source_rows],
                               "actual_exact_world_count_available": False})
    (output / "uncertainty-secondary-aes-arithmetic.json").write_text(
        json.dumps({"scope": "Algebraic D3 bounds verified against all AES raw jobs; not exact entropy measurements",
                    "cases": aes_arithmetic}, indent=2) + "\n", encoding="utf-8")
    summary = {"status": "PASS for supplied Pilot/Core/followup/AES-GCM privacy exports",
               "method": "Independent labeled endpoint products and Fraction arithmetic; no new samples/benchmarks",
               "D3_reference_sha256": D3_SHA256, "input_sources": inputs, "counts": dict(counters),
               "primary_exact_timing_instances": sum(x["cohort"] == "core" for x in compact),
               "followup_exact_timing_instances_separate": sum(x["cohort"] == "followup" for x in compact),
               "job_checks": job_checks,
               "limitations": ["Original failed/censored/infeasible jobs retained; absent privacy not replaced by replay.",
                   "Memory/RSS/followup repetitions do not increase independent dataset sample size.",
                   "Large alpha/mirror assignments are not saved, so graph summaries are checked algebraically, not independently reconstructed.",
                   "Pointwise posterior calculations use specified priors and exact-uniform sampling assumption; not security proof or arbitrary-prior privacy."]}
    (output / "uncertainty-audit.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k:v for k,v in summary.items() if k not in {"job_checks", "input_sources"}}, indent=2))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--evidence-root", type=Path, required=True)
    p.add_argument("--repo-root", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    audit(a.evidence_root, a.repo_root, a.output)


if __name__ == "__main__":
    main()

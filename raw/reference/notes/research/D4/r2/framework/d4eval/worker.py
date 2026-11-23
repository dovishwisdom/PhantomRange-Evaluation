"""One paired experiment in a disposable subprocess. No internal sampler cap.

All seed streams are benchmark PRNG streams, not cryptographic security claims.
Timeouts and overall budgets are enforced by the parent, never by a biased
sampler fallback. Query outcomes never affect the pre-generated workload.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import random
import time
import tracemalloc

from . import logical
from .checkpoint import write_checkpoint
from .references import load_d1
from .uncertainty import analyze


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def serialize_plain_store(handles, store):
    """Actual comparison encoding: magic8, width4, padded-length8, count8, entries."""
    fields = [b"PRD4PLN1", len(handles[0]).to_bytes(4, "big"),
              len(store[handles[0]]).to_bytes(8, "big"), len(handles).to_bytes(8, "big")]
    for handle in handles:
        fields.extend((handle, len(store[handle]).to_bytes(8, "big"), store[handle]))
    return b"".join(fields)


def serialize_response(fetched, handle_width):
    """Actual response encoding for byte measurement, not a network transport."""
    fields = [b"PRD4RSP1", handle_width.to_bytes(4, "big"), len(fetched).to_bytes(8, "big")]
    for handle, content in fetched:
        fields.extend((handle, len(content).to_bytes(8, "big"), content))
    return b"".join(fields)


def execute(job, result_path):
    case, seeds = job["case"], job["replicate"]
    limits = job.get("limits", {})
    mode = job["measurement"]
    if mode not in {"timing", "memory", "rss"}:
        raise ValueError("measurement must be timing, memory or rss")
    if tracemalloc.is_tracing():
        raise RuntimeError("tracemalloc is already active; remove PYTHONTRACEMALLOC/-X tracemalloc so the measurement mode controls instrumentation")
    result = {"status": "running", "phase": "dataset", "summary": {
                  "python_tracemalloc_enabled": mode == "memory",
                  "python_tracemalloc_current_bytes": None,
                  "python_tracemalloc_peak_bytes": None,
                  "python_tracemalloc_metadata_bytes": None,
                  "memory_scope": "paired worker including generation, both indexes, raw records, validation and privacy"},
              "queries": [], "timings": [], "privacy": {},
              "randomness": {"data_mirror_queries_handles": "separate seeded random.Random streams; benchmark only",
                             "crypto": "fresh OS keys/nonces; not seeded and not exported"}}
    if mode == "memory":
        tracemalloc.start()

    def checkpoint(phase):
        result["phase"] = phase
        write_checkpoint(result_path, result)

    def measured(stage, fn, scheme="shared", **extra):
        started = time.perf_counter_ns()
        value = fn()
        duration = time.perf_counter_ns() - started
        result["timings"].append({"stage": stage, "scheme": scheme,
                                  "duration_ns": duration, "measurement": mode, **extra})
        return value, duration

    def finish(status="ok"):
        result["status"] = status
        if mode == "memory":
            current, peak = tracemalloc.get_traced_memory()
            result["summary"].update(python_tracemalloc_current_bytes=current,
                                      python_tracemalloc_peak_bytes=peak,
                                      python_tracemalloc_metadata_bytes=tracemalloc.get_tracemalloc_memory())
            tracemalloc.stop()
        else:
            result["summary"]["python_tracemalloc_peak_bytes"] = None
        checkpoint("finished")
        return result

    checkpoint("dataset")
    dataset, _ = measured("dataset_generation_excluded_from_setup", lambda: logical.generate_dataset(case["dataset"], seeds["data_seed"]))
    values, records, alpha = dataset["values"], dataset["records"], dataset["alpha"]
    histogram, boundaries = dataset["histogram"], dataset["boundaries"]
    n, atoms = len(alpha), len(histogram)
    backend, sampler = case.get("backend", "logical"), case["sampler"]
    if backend not in {"logical", "records", "encrypted"}:
        raise ValueError("unknown backend; no silent fallback")
    if sampler not in {"conditional", "rejection", "constructed"}:
        raise ValueError("unknown sampler; no silent fallback")
    if sampler == "constructed" and "constructed_mirror" not in case:
        raise ValueError("constructed cases require explicit mirror")
    pad_bytes = case.get("pad_bytes", 128)
    query_spec = case.get("queries", {})
    queries = logical.generate_queries(boundaries, query_spec.get("count", 8), seeds["query_seed"], query_spec)
    result["dataset"] = dataset["metadata"]
    result["workload"] = {"queries": queries, "sha256": _digest(queries),
                           "selection": "public boundaries, query spec, independent query seed only; fixed before Setup"}
    provenance = ("constructed_boundary" if sampler == "constructed" else
                  "d1_sample_on_csv" if dataset["metadata"]["source"] == "csv" else "d1_sample")
    result["summary"].update(N=n, A=atoms, histogram_json=json.dumps(histogram),
                              backend=backend, sampler=sampler, planned_input_provenance=provenance,
                              input_provenance=None, sample_status="not_completed",
                              dataset_sha256=dataset["metadata"]["dataset_sha256"],
                              workload_sha256=_digest(queries), pad_bytes=pad_bytes,
                              actual_network_latency_ns=None,
                              rng_profile="seeded_benchmark_not_cryptographic_assurance")
    # Pre-load reference/dependencies outside measured Setup; not a warm-up run.
    d1 = load_d1()
    encrypted = None
    if backend != "logical":
        from . import encrypted
        try:
            encrypted._aesgcm(b"\x00" * 32)
        except encrypted.OptionalDependencyMissing as error:
            result["reason"] = str(error)
            return finish("unavailable")
    indexes, stores, emms, all_handles = {}, {}, {}, {}
    mirror = None
    order = ["real_only", "phantomrange"] if seeds["data_seed"] % 2 == 0 else ["phantomrange", "real_only"]
    result["setup_order"] = order
    for scheme in order:
        checkpoint(scheme + "_setup")
        start = time.perf_counter_ns()
        def assignment_and_histogram():
            current = tuple(logical.atom_for_value(v, boundaries) for v in values)
            counter = Counter(current)
            return current, tuple(counter[a] for a in range(atoms))
        (current_alpha, current_hist), _ = measured("assignment_and_histogram", assignment_and_histogram, scheme)
        assert current_alpha == alpha and current_hist == histogram
        if scheme == "phantomrange":
            if 2 * max(histogram) > n:
                result["summary"]["phantom_setup_rejection_ns"] = time.perf_counter_ns() - start
                result["reason"] = "infeasible histogram: 2*max(n_a)>N; no sampler attempted"
                return finish("infeasible")
            draws = {"randbelow_calls": 0, "bit_calls": 0}
            rng = random.Random(seeds["mirror_seed"])
            def bits(width):
                draws["bit_calls"] += 1
                return rng.getrandbits(width)
            def randbelow(bound):
                draws["randbelow_calls"] += 1
                return d1.exact_randbelow(bound, bits)
            def sample():
                if sampler == "constructed":
                    return tuple(case["constructed_mirror"])
                fn = d1.sample_conditional if sampler == "conditional" else d1.sample_rejection
                return fn(alpha, atoms, randbelow)
            mirror, sample_ns = measured("sample_mirror" if sampler != "constructed" else "load_constructed_mirror", sample, scheme)
            if len(mirror) != n or Counter(mirror) != Counter(alpha) or any(a == b for a, b in zip(alpha, mirror)):
                raise AssertionError("invalid mirror returned")
            result["summary"].update(input_provenance=provenance, sample_status="completed", sample_mirror_ns=sample_ns if sampler != "constructed" else None,
                                      sampler_randbelow_calls=draws["randbelow_calls"],
                                      sampler_bit_calls=draws["bit_calls"], mirror_sha256=_digest(mirror),
                                      rejection_attempts=(draws["randbelow_calls"] // (n - 1)) if sampler == "rejection" else None)
        handles, _ = measured("generate_handles", lambda: logical.make_handles(n, seeds["handle_seed"]), scheme)
        padded, _ = measured("pad_records", lambda: tuple(logical.pad_record(r, pad_bytes) for r in records), scheme)
        if backend == "logical":
            store, _ = measured("plaintext_record_store", lambda: dict(zip(handles, padded)), scheme)
        else:
            store, _ = measured("record_encryption", lambda: encrypted.EncryptedRecordStore.encrypt(handles, padded), scheme)
        index, _ = measured("logical_index", lambda: logical.build_index(alpha, mirror if scheme == "phantomrange" else None, handles, boundaries), scheme)
        emm = None
        if backend == "encrypted":
            emm, _ = measured("encrypted_emm_setup", lambda: encrypted.EncryptedEMM.setup(index.postings, handle_width=len(handles[0])), scheme)
        total = time.perf_counter_ns() - start
        result["timings"].append({"stage": "setup_total_including_sampler", "scheme": scheme, "duration_ns": total, "measurement": mode})
        prefix = "baseline" if scheme == "real_only" else "phantom"
        result["summary"].update({prefix + "_setup_total_ns": total,
                                   prefix + "_pointers": index.pointer_count,
                                   prefix + "_pointer_bytes": index.logical_handle_bytes,
                                   prefix + "_map_serialized_bytes": len(index.serialize()),
                                   prefix + "_emm_serialized_bytes": len(emm.server.serialize()) if emm else None,
                                   prefix + "_record_ciphertext_bytes": sum(map(len, store.ciphertexts.values())) if backend != "logical" else None,
                                   prefix + "_record_store_serialized_bytes": len(store.serialize()) if backend != "logical" else len(serialize_plain_store(handles, store))})
        indexes[scheme], stores[scheme], emms[scheme], all_handles[scheme] = index, store, emm, handles
        checkpoint(scheme + "_setup_complete")
    assert mirror is not None
    handles = all_handles["real_only"]
    assert handles == all_handles["phantomrange"]
    baseline, phantom = indexes["real_only"], indexes["phantomrange"]
    assert baseline.pointer_count == n * (baseline.depth + 1)
    assert phantom.pointer_count <= n * (2 * baseline.depth + 1)
    assert phantom.pointer_count - baseline.pointer_count <= n * baseline.depth
    result["summary"]["handle_bytes"] = len(handles[0])
    pp = {"N": n, "boundaries": boundaries, "histogram": histogram,
          "tree_depth": baseline.depth, "padding_bits": 8 * pad_bytes}
    pp_bytes = len(json.dumps(pp, separators=(",", ":"), sort_keys=True).encode())
    result["summary"]["public_parameters_json_bytes"] = pp_bytes
    for prefix in ("baseline", "phantom"):
        index_key = prefix + ("_emm_serialized_bytes" if backend == "encrypted" else "_map_serialized_bytes")
        result["summary"][prefix + "_three_component_serialized_bytes"] = (result["summary"][index_key]
            + result["summary"][prefix + "_record_store_serialized_bytes"] + pp_bytes)
    result["summary"]["serialized_scope"] = "explicit index + record-store encodings + pp JSON; excludes Python objects/filesystem/network framing"
    checkpoint("query_pipeline")
    repetitions = case.get("query_repetitions", 2)
    if not isinstance(repetitions, int) or isinstance(repetitions, bool) or not 1 <= repetitions <= 100:
        raise ValueError("query_repetitions must be 1..100")
    for repetition in range(repetitions):
        for query_index, q in enumerate(queries):
            candidates, rows = {}, {}
            query_order = order if (query_index + repetition) % 2 == 0 else list(reversed(order))
            for scheme in query_order:
                index, store, emm = indexes[scheme], stores[scheme], emms[scheme]
                extra = {"query_index": query_index, "timing_repetition": repetition}
                started = time.perf_counter_ns()
                def token_gen():
                    labels = logical.cover_labels(index, q)
                    return labels, tuple(emm.token(label) for label in labels) if emm else labels
                (labels, tokens), token_ns = measured("token_gen", token_gen, scheme, **extra)
                lists, search_ns = measured("posting_search", lambda: tuple(emm.search(t) for t in tokens) if emm else tuple(index.postings[label] for label in labels), scheme, **extra)
                selected, union_ns = measured("handle_union", lambda: tuple(sorted({h for posting in lists for h in posting})), scheme, **extra)
                fetched, fetch_ns = measured("record_fetch", lambda: store.fetch(selected) if backend != "logical" else tuple((h, store[h]) for h in selected), scheme, **extra)
                def client_filter():
                    decoded = {}
                    for h, data in fetched:
                        padded = store.decrypt_ciphertext(data) if backend != "logical" else data
                        decoded[h] = logical.unpad_record(padded)
                    return logical.filter_records(decoded, selected, q)
                filtered, filter_ns = measured("decrypt_unpad_filter" if backend != "logical" else "unpad_filter", client_filter, scheme, **extra)
                total_ns = time.perf_counter_ns() - started
                expected = tuple(sorted(h for h, v in zip(handles, values) if q[0] <= v <= q[1]))
                assert filtered == expected
                assert len(fetched) == len(set(selected))
                if backend != "logical":
                    assert all(data is store.ciphertexts[h] for h, data in fetched)
                occurrences = sum(map(len, lists))
                selected_atoms = set(logical.aligned_atoms(boundaries, q))
                direct_candidates = tuple(sorted(h for i, h in enumerate(handles)
                    if alpha[i] in selected_atoms or (scheme == "phantomrange" and mirror[i] in selected_atoms)))
                assert selected == direct_candidates
                aligned = sum(histogram[a] for a in selected_atoms)
                assert (occurrences == aligned) if scheme == "real_only" else (occurrences <= 2 * aligned)
                assert aligned <= len(selected) <= min(n, 2 * aligned)
                candidates[scheme] = selected
                rows[scheme] = {"scheme": scheme, "backend": backend, "query_index": query_index,
                                "timing_repetition": repetition, "q_low": q[0], "q_high": q[1],
                                "query_width": q[1] - q[0] + 1,
                                "public_domain_fraction": (q[1] - q[0] + 1) / (boundaries[-1] - boundaries[0]),
                                "workload_role": "public_boundary_case" if query_spec.get("include_public_edges", query_spec.get("mode", "mixed") == "mixed") and query_index < (5 if atoms > 1 else 3) else "public_random_range",
                                "cover_nodes": len(labels), "posting_occurrences": occurrences,
                                "distinct_fetches": len(selected), "exact_matches": len(expected),
                                "token_gen_ns": token_ns, "posting_search_ns": search_ns,
                                "union_ns": union_ns, "record_fetch_ns": fetch_ns,
                                "decrypt_unpad_filter_ns": filter_ns, "local_pipeline_ns": total_ns,
                                "network_latency_ns": None,
                                "token_payload_bytes": sum(len(t.serialize()) for t in tokens) if emm else None,
                                "record_ciphertext_response_bytes": sum(len(c) for _, c in fetched) if backend != "logical" else None,
                                "response_serialized_bytes": len(serialize_response(fetched, len(handles[0]))),
                                "correct": True}
            fp = logical.false_positive_metrics(values, alpha, handles, q, candidates["real_only"], candidates["phantomrange"])
            for scheme in query_order:
                rows[scheme].update(fp)
                result["queries"].append(rows[scheme])
    result["summary"].update(query_count=len(queries), query_repetitions=repetitions, correctness=True,
                              pointer_ratio=phantom.pointer_count / baseline.pointer_count)
    checkpoint("uncertainty_analysis_excluded_from_setup_query_timings")
    priors = [{"name": "exchangeable_uniform", "kind": "uniform"}]
    if case.get("prior", {}).get("weighted", True) and n <= limits.get("max_records", 16):
        priors.append({"name": "public_record_preference_4", "kind": "record_weighted",
                       "weights": [[4 if a == i % atoms else 1 for a in range(atoms)] for i in range(n)]})
    result["privacy"] = analyze(alpha, mirror, atoms, limits=limits,
                                disclosure_counts=case.get("disclosure_counts", [0, 1, 2]),
                                disclosure_seed=seeds["disclosure_seed"], prior_specs=priors,
                                provenance=provenance)
    result["privacy"]["interpretation"] = "Pointwise prior sensitivity on this fixed F. Weighted prior is not the data-generation distribution. Seeded D1 samples are not a proof of uniformity."
    result["privacy"]["observed_distribution"] = provenance
    # Small-instance replay evidence; large input is reproducible from config + seeds.
    if n <= limits.get("max_records", 16):
        result["small_instance"] = {"alpha": alpha, "mirror": mirror, "histogram": histogram}
    return finish()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--job", required=True, type=Path)
    parser.add_argument("--result", required=True, type=Path)
    args = parser.parse_args()
    job = json.loads(args.job.read_text(encoding="utf-8"))
    execute(job, args.result)


if __name__ == "__main__":
    main()

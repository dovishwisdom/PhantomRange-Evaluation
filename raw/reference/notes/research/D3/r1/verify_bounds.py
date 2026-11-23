#!/usr/bin/env python3
"""Exact finite checks for the proposed D3 bounds; not a general proof.

Each edge occurrence is a distinct labeled record. Exhaustive graph generation
uses one canonical ordering of these labels for each edge-multiplicity vector;
other record-label permutations give bijective orientation sets. Orientation
counts enumerate all endpoint choices and do NOT use the VI-A grouped formula.
All numeric comparisons use integers or fractions.Fraction, never floats.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import platform
from collections import Counter
from fractions import Fraction
from pathlib import Path


Edge = tuple[int, int]


def histogram(atoms: int, edges: tuple[Edge, ...]) -> tuple[int, ...]:
    degrees = [0] * atoms
    for u, v in edges:
        assert 0 <= u < v < atoms, (u, v, atoms)
        degrees[u] += 1
        degrees[v] += 1
    assert all(d % 2 == 0 for d in degrees), degrees
    return tuple(d // 2 for d in degrees)


def valid_masks(atoms: int, edges: tuple[Edge, ...], n: tuple[int, ...]) -> list[int]:
    """Enumerate 2^N labeled endpoint choices; bit 0 selects u, bit 1 v."""
    assert len(n) == atoms and sum(n) == len(edges)
    result = []
    for mask in range(1 << len(edges)):
        counts = [0] * atoms
        for i, (u, v) in enumerate(edges):
            counts[v if (mask >> i) & 1 else u] += 1
        if tuple(counts) == n:
            result.append(mask)
    return result


def components(atoms: int, edges: tuple[Edge, ...]) -> list[tuple[int, ...]]:
    """Return only components containing edges; isolated atoms are omitted."""
    neighbors = [set() for _ in range(atoms)]
    for u, v in edges:
        neighbors[u].add(v)
        neighbors[v].add(u)
    unseen = {v for v in range(atoms) if neighbors[v]}
    result = []
    while unseen:
        seen = {min(unseen)}
        frontier = list(seen)
        while frontier:
            for w in sorted(neighbors[frontier.pop()]):
                if w not in seen:
                    seen.add(w)
                    frontier.append(w)
        unseen -= seen
        result.append(tuple(sorted(seen)))
    return result


def directed_cycles(edges: tuple[Edge, ...], mask: int) -> list[tuple[int, ...]]:
    """Partition a balanced orientation into simple cycles, including 2-cycles.

    Arrows point toward the selected assignment atom, as in manuscript VI-A.
    Hence this orientation is mirror-to-real; globally reversing it gives the
    equally balanced real-to-mirror orientation suggested in the task prompt.
    """
    arcs = [(u, v) if (mask >> i) & 1 else (v, u)
            for i, (u, v) in enumerate(edges)]
    remaining = set(range(len(edges)))
    cycles = []
    while remaining:
        vertex = arcs[min(remaining)][0]
        visited = {}
        walk = []
        while vertex not in visited:
            visited[vertex] = len(walk)
            choices = [i for i in remaining if arcs[i][0] == vertex]
            assert choices, "A balanced residual digraph cannot dead-end"
            i = min(choices)
            walk.append(i)
            vertex = arcs[i][1]
        cycle = tuple(walk[visited[vertex]:])
        assert len(cycle) >= 2
        assert len({arcs[i][0] for i in cycle}) == len(cycle)
        assert all(arcs[cycle[j]][1] == arcs[cycle[(j + 1) % len(cycle)]][0]
                   for j in range(len(cycle)))
        cycles.append(cycle)
        remaining.difference_update(cycle)
    assert sorted(i for cycle in cycles for i in cycle) == list(range(len(edges)))
    return cycles


def reversal_family(base: int, cycles: list[tuple[int, ...]]) -> set[int]:
    family = {base}
    for cycle in cycles:
        flip = sum(1 << i for i in cycle)
        reversed_family = {mask ^ flip for mask in family}
        assert family.isdisjoint(reversed_family), "Reversal choices must inject"
        family |= reversed_family
    assert len(family) == 1 << len(cycles)
    return family


def fraction_json(value: Fraction) -> dict[str, int]:
    return {"numerator": value.numerator, "denominator": value.denominator}


def degree_bound(n: tuple[int, ...]) -> Fraction:
    return Fraction(math.prod(math.comb(2 * x, x) for x in n), 1 << sum(n))


def permanent_bound(n: tuple[int, ...]) -> Fraction:
    records = sum(n)
    if records == 0:
        return Fraction(1)
    value = Fraction(math.factorial(records), records ** records)
    for x in n:
        if x:
            value *= Fraction((2 * x) ** x, math.factorial(x))
    return value


def ceiling(value: Fraction) -> int:
    return (value.numerator + value.denominator - 1) // value.denominator


def verify_graph(atoms: int, edges: tuple[Edge, ...], *, base_mask: int | None = None
                 ) -> dict:
    n = histogram(atoms, edges)
    masks = valid_masks(atoms, edges, n)
    assert masks, "Even loopless degree graph must have a balanced orientation"
    total = len(masks)
    connected_parts = components(atoms, edges)
    m = max(n, default=0)
    component_exponent = sum(max(n[v] for v in part) for part in connected_parts)
    assert 2 * m <= len(edges) or not edges
    assert total >= (1 << m)
    assert total >= (1 << component_exponent)
    sch = degree_bound(n)
    assert total >= sch
    refined = (1 << len(connected_parts)) * sch
    assert total >= refined
    vdw = permanent_bound(n)
    assert total >= vdw
    histogram_integer_bound = (max(1 << m, 2 * ceiling(sch), 2 * ceiling(vdw / 2))
                               if edges else 1)
    assert total >= histogram_integer_bound
    if edges:
        assert total % (1 << len(connected_parts)) == 0
        assert total >= (1 << len(connected_parts)) * ceiling(sch)
    selected = masks[0] if base_mask is None else base_mask
    assert selected in masks
    cycles = directed_cycles(edges, selected)
    assert len(cycles) >= component_exponent
    generated = reversal_family(selected, cycles)
    assert generated <= set(masks)
    # Independently factor direct endpoint counts over actual graph components.
    product = 1
    component_integer_bound = 1
    for part in connected_parts:
        relabel = {old: new for new, old in enumerate(part)}
        local_edges = tuple((relabel[u], relabel[v]) for u, v in edges if u in relabel)
        local_n = tuple(n[v] for v in part)
        product *= len(valid_masks(len(part), local_edges, local_n))
        component_integer_bound *= max(1 << max(local_n), 2 * ceiling(degree_bound(local_n)),
                                       2 * ceiling(permanent_bound(local_n) / 2))
    assert product == total
    assert total >= component_integer_bound >= histogram_integer_bound
    assert Fraction(1, total) <= Fraction(1, histogram_integer_bound)
    return {
        "atoms": atoms, "records": len(edges), "histogram": list(n),
        "record_labeled_edges": [list(e) for e in edges],
        "consistent_assignments": total,
        "uniform_guess_probability": fraction_json(Fraction(1, total)),
        "histogram_guess_upper_bound": fraction_json(Fraction(1, histogram_integer_bound)),
        "cycle_witness_guess_upper_bound": fraction_json(Fraction(1, len(generated))),
        "max_load_exponent": m, "max_load_bound": 1 << m,
        "component_max_exponent": component_exponent,
        "component_max_bound": 1 << component_exponent,
        "degree_product_bound": fraction_json(sch),
        "component_factor_degree_bound": fraction_json(refined),
        "incidence_permanent_bound": fraction_json(vdw),
        "histogram_integer_bound": histogram_integer_bound,
        "component_integer_product_bound": component_integer_bound,
        "components_with_edges": [list(p) for p in connected_parts],
        "base_orientation_mask": selected,
        "cycle_record_indices_zero_based": [list(c) for c in cycles],
        "cycle_reversal_family_size": len(generated),
        "checks": "PASS",
    }


def windmill(m: int, leaves: int) -> tuple[Edge, ...]:
    """m cycles sharing only atom 0, distributing k>=m unit-load atoms."""
    assert 1 <= m <= leaves
    groups = [[i] for i in range(1, m + 1)]
    groups[-1].extend(range(m + 1, leaves + 1))
    edges = []
    for group in groups:
        path = [0] + group + [0]
        edges.extend(tuple(sorted((u, v))) for u, v in zip(path, path[1:]))
    return tuple(sorted(edges))


def run_checks() -> dict:
    totals = Counter()
    by_size = Counter()
    minimum_by_histogram = {}
    witness_histograms = {}
    for atoms in range(2, 6):
        edge_types = tuple(itertools.combinations(range(atoms), 2))
        for records in range(2, 9):
            for indices in itertools.combinations_with_replacement(range(len(edge_types)), records):
                totals["edge_multiplicity_vectors_examined"] += 1
                edges = tuple(edge_types[i] for i in indices)
                degrees = [0] * atoms
                for u, v in edges:
                    degrees[u] += 1
                    degrees[v] += 1
                if any(d == 0 or d % 2 for d in degrees):
                    continue
                item = verify_graph(atoms, edges)
                totals["even_positive_degree_multigraphs"] += 1
                totals["direct_endpoint_choices_checked"] += 1 << records
                totals["consistent_assignments_counted"] += item["consistent_assignments"]
                totals["cycle_reversal_assignments_checked"] += item["cycle_reversal_family_size"]
                totals["cycle_components_checked"] += len(item["cycle_record_indices_zero_based"])
                totals["max_load_equalities"] += item["consistent_assignments"] == item["max_load_bound"]
                totals["component_bound_equalities"] += item["consistent_assignments"] == item["component_max_bound"]
                totals["histogram_integer_bound_equalities"] += (
                    item["consistent_assignments"] == item["histogram_integer_bound"])
                totals["component_integer_bound_equalities"] += (
                    item["consistent_assignments"] == item["component_integer_product_bound"])
                totals["component_factor_degree_equalities"] += (Fraction(
                    item["component_factor_degree_bound"]["numerator"],
                    item["component_factor_degree_bound"]["denominator"])
                    == item["consistent_assignments"])
                by_size[(atoms, records)] += 1
                # Atom-renaming symmetry lets the report group histograms sorted.
                key = tuple(sorted(item["histogram"], reverse=True))
                old = minimum_by_histogram.get(key)
                if old is None or item["consistent_assignments"] < old:
                    minimum_by_histogram[key] = item["consistent_assignments"]
                    witness_histograms[key] = item

    examples = {}
    # Preserve the paper's actual record order 1,...,8, not canonical edge order.
    # Atoms a_1,...,a_4 are encoded as Python indices 0,...,3.
    alpha = (0, 0, 1, 1, 2, 2, 3, 3)
    mu = (1, 3, 0, 2, 1, 3, 0, 2)
    doubled_cycle = ((0, 1), (0, 3), (0, 1), (1, 2),
                     (1, 2), (2, 3), (0, 3), (2, 3))
    assert doubled_cycle == tuple(tuple(sorted(pair)) for pair in zip(alpha, mu))
    alpha_mask = sum((a == v) << i for i, (a, (u, v)) in enumerate(zip(alpha, doubled_cycle)))
    assert alpha_mask == 212
    assert tuple(v if (alpha_mask >> i) & 1 else u
                 for i, (u, v) in enumerate(doubled_cycle)) == alpha
    mirror_mask = alpha_mask ^ ((1 << len(doubled_cycle)) - 1)
    assert tuple(v if (mirror_mask >> i) & 1 else u
                 for i, (u, v) in enumerate(doubled_cycle)) == mu
    assert mirror_mask in valid_masks(4, doubled_cycle, (2, 2, 2, 2))
    examples["eight_record_double_four_cycle"] = verify_graph(4, doubled_cycle, base_mask=alpha_mask)
    examples["eight_record_double_four_cycle"].update({
        "manuscript_source": "manuscript/Figure/Real and Mirror Assignments.tex",
        "index_convention": "Array positions are manuscript records 1,...,8; atom a_j is encoded as j-1",
        "real_assignment_zero_based": list(alpha),
        "mirror_assignment_zero_based": list(mu),
        "mirror_orientation_mask": mirror_mask,
    })
    assert examples["eight_record_double_four_cycle"]["consistent_assignments"] == 18
    assert examples["eight_record_double_four_cycle"]["cycle_reversal_family_size"] == 16
    assert len(examples["eight_record_double_four_cycle"]["cycle_record_indices_zero_based"]) == 4
    assert all(len(c) == 2 for c in examples["eight_record_double_four_cycle"]["cycle_record_indices_zero_based"])
    examples["eight_record_with_two_isolated_atoms"] = verify_graph(6, doubled_cycle, base_mask=alpha_mask)
    examples["eight_record_with_two_isolated_atoms"].update({
        "base_example": "eight_record_double_four_cycle",
        "added_isolated_atom_indices_zero_based": [4, 5],
        "real_assignment_zero_based": list(alpha),
        "mirror_assignment_zero_based": list(mu),
    })
    assert examples["eight_record_with_two_isolated_atoms"]["consistent_assignments"] == 18
    examples["disjoint_two_cycles"] = verify_graph(4, ((0, 1), (0, 1), (2, 3), (2, 3)))
    examples["empty_graph_combinatorial_boundary_only"] = verify_graph(3, ())
    examples["complete_graph_K5"] = verify_graph(5, tuple(itertools.combinations(range(5), 2)))
    assert examples["complete_graph_K5"]["consistent_assignments"] == 24

    tight_family = []
    for m in range(1, 6):
        for leaves in range(m, m + 5):
            item = verify_graph(leaves + 1, windmill(m, leaves))
            assert item["histogram"] == [m] + [1] * leaves
            assert item["consistent_assignments"] == 1 << m
            tight_family.append({"m": m, "unit_load_atoms": leaves,
                                 "records": m + leaves, "exact_count": item["consistent_assignments"]})

    unit_cycles = []
    for atoms in range(2, 9):
        edges = tuple(sorted(tuple(sorted((i, (i + 1) % atoms))) for i in range(atoms)))
        item = verify_graph(atoms, edges)
        assert item["histogram"] == [1] * atoms and item["consistent_assignments"] == 2
        unit_cycles.append({"atoms": atoms, "records": atoms, "exact_count": 2})

    two_atom_cases = []
    for m in range(1, 7):
        item = verify_graph(2, ((0, 1),) * (2 * m))
        assert item["consistent_assignments"] == math.comb(2 * m, m)
        assert permanent_bound((m, m)) == item["consistent_assignments"]
        assert item["histogram_integer_bound"] == item["consistent_assignments"]
        two_atom_cases.append({"histogram": [m, m], "exact_count": item["consistent_assignments"],
                               "max_load_bound": 1 << m,
                               "incidence_permanent_bound": fraction_json(permanent_bound((m, m))),
                               "histogram_integer_bound": item["histogram_integer_bound"]})

    histogram_rows = []
    for n in sorted(minimum_by_histogram, key=lambda t: (sum(t), len(t), t)):
        witness = witness_histograms[n]
        histogram_rows.append({"histogram_sorted": list(n), "records": sum(n),
                               "minimum_exact_count_in_enumerated_graphs": minimum_by_histogram[n],
                               "max_load_bound": 1 << max(n),
                               "degree_product_bound": fraction_json(degree_bound(n)),
                               "incidence_permanent_bound": fraction_json(permanent_bound(n)),
                               "histogram_integer_bound": max(1 << max(n), 2 * ceiling(degree_bound(n)),
                                                              2 * ceiling(permanent_bound(n) / 2)),
                               "witness_record_labeled_edges": witness["record_labeled_edges"],
                               "witness_histogram_in_atom_order": witness["histogram"]})

    return {
        "status": "PASS — finite exact checks, not a general proof",
        "proposal_status": "D3 r1 — PROPOSED, NOT APPLIED",
        "command": "python3 -B notes/research/D3/r1/verify_bounds.py --output-dir notes/research/D3/r1",
        "environment": {"python": platform.python_version(), "implementation": platform.python_implementation(),
                        "system": platform.system()},
        "configuration": {"active_atom_counts_inclusive": [2, 5], "record_counts_inclusive": [2, 8],
                          "graph_type": "loopless multigraph; all active degrees positive and even",
                          "parallel_edges": "Every occurrence is a distinct record; no quotient of endpoint choices",
                          "graph_generation": "Every multiplicity vector on unordered pairs of labeled atoms; one canonical record-label order",
                          "exact_count_method": "Enumerate all 2^N labeled endpoint assignments; retain histogram n",
                          "numeric_arithmetic": "arbitrary-precision integers and Fraction; no floating point",
                          "random_seed": None, "randomized_steps": False},
        "totals_scope": "Exhaustive sweep only; primary orientation enumeration, excluding component recounts and the additional explicit/family checks below",
        "totals": dict(sorted(totals.items())),
        "graph_counts_by_atoms_records": [{"atoms": a, "records": n, "graphs": count}
                                          for (a, n), count in sorted(by_size.items())],
        "minimum_counts_by_histogram": histogram_rows,
        "explicit_examples": examples,
        "windmill_tightness_checks": tight_family,
        "connected_unit_load_cycles": unit_cycles,
        "two_atom_checks": two_atom_cases,
        "counterexamples_to_unclaimed_strengthenings": {
            "cycle_space_dimension_is_an_orientation_exponent": {
                "graph": "K5", "records": 10, "active_atoms": 5, "components": 1,
                "histogram": [2, 2, 2, 2, 2], "exact_count": 24,
                "incorrect_2_to_N_minus_K_plus_c": 64,
                "incorrect_2_to_N_over_2": 32},
            "record_independence": {"graph": "connected four-cycle, one record per edge",
                                    "histogram": [1, 1, 1, 1], "exact_count": 2,
                                    "incorrect_independent_count": 16,
                                    "uniform_guessing_probability": fraction_json(Fraction(1, 2)),
                                    "incorrect_product_guessing_probability": fraction_json(Fraction(1, 16))},
            "max_load_bound_is_exact_for_every_histogram": {"histogram": [2, 2],
                                                           "exact_count": 6, "max_load_bound": 4}},
        "interpretation_limits": [
            "Enumeration supports but does not prove the general bounds.",
            "The degree-product and incidence-permanent expressions are checked numerically here; literature applicability and proofs are established separately in the research report.",
            "Minimum tables are exact only for the enumerated ranges; they are not extrapolated to larger inputs.",
            "The empty graph is a combinatorial boundary test, not an admitted PhantomRange database (N>=1).",
            "No claim of per-record independence, arbitrary-prior min-entropy, arbitrary auxiliary-information security, or encrypted-view posterior exactness is tested.",
            "No sampler, EMM implementation, cryptographic reduction, runtime benchmark, or manuscript compilation is performed.",
        ],
    }


def render(result: dict) -> str:
    return ("D3 r1 — PROPOSED, NOT APPLIED\n"
            "PASS: independent exact finite enumeration; not a general theorem proof.\n"
            + json.dumps(result, ensure_ascii=False, indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    result = run_checks()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "verification-results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    output = render(result)
    (args.output_dir / "verification-output.txt").write_text(output)
    print(output, end="")


if __name__ == "__main__":
    main()

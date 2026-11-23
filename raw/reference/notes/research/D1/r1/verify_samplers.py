"""Bounded exact checks for PROPOSED D1 r1; not a general proof or benchmark.

Run from the repository root with:
  python3 -B notes/research/D1/r1/verify_samplers.py --output-dir notes/research/D1/r1
Only Python standard-library integers and Fraction probabilities are used.
Seeded random runs below are execution smoke tests, not uniformity evidence.
"""

import argparse
from collections import Counter
from fractions import Fraction
from functools import lru_cache
from itertools import product
import json
from math import factorial, prod
from pathlib import Path
import platform
import random

from samplers import count_completions, exact_randbelow
from samplers import sample_conditional, sample_rejection


def compositions(total, dimension):
    if dimension == 0:
        if total == 0:
            yield ()
        return
    if dimension == 1:
        yield (total,)
        return
    for first in range(total + 1):
        for rest in compositions(total - first, dimension - 1):
            yield (first,) + rest


def expand(counts):
    return tuple(a for a, count in enumerate(counts) for _ in range(count))


def unique_assignments(counts):
    """Enumerate atom-label sequences, without using the count formula."""
    counts = list(counts)
    prefix = []

    def visit():
        if not any(counts):
            yield tuple(prefix)
            return
        for atom in range(len(counts)):
            if counts[atom]:
                counts[atom] -= 1
                prefix.append(atom)
                yield from visit()
                prefix.pop()
                counts[atom] += 1
    yield from visit()


@lru_cache(None)
def recurrence_oracle(r, s):
    """Independent recursive count, used only for small verification states."""
    if min(r + s, default=0) < 0 or sum(r) != sum(s):
        return 0
    if not sum(r):
        return 1
    a = next(a for a, count in enumerate(r) if count)
    reduced = list(r)
    reduced[a] -= 1
    total = 0
    for b, capacity in enumerate(s):
        if b != a and capacity:
            child = list(s)
            child[b] -= 1
            total += recurrence_oracle(tuple(reduced), tuple(child))
    return total


def conditional_leaf_law(alpha, histogram):
    """Enumerate target-atom branches with their exact Fraction products."""
    leaves = {}

    def visit(i, r, s, prefix, mass):
        if i == len(alpha):
            assert not any(r) and not any(s)
            leaves[tuple(prefix)] = mass
            return
        parent = count_completions(r, s)
        reduced = list(r)
        reduced[alpha[i]] -= 1
        child_counts = []
        for b, capacity in enumerate(s):
            if b == alpha[i] or not capacity:
                continue
            child = list(s)
            child[b] -= 1
            weight = count_completions(reduced, child)
            child_counts.append(weight)
            if weight:
                visit(i + 1, tuple(reduced), tuple(child), prefix + [b],
                      mass * Fraction(weight, parent))
        assert sum(child_counts) == parent
    visit(0, histogram, histogram, [], Fraction(1))
    return leaves


def fisher_yates_positions(n):
    """Every integer-choice path, each of probability 1/n!, without RNG."""
    for choices in product(*(range(i + 1) for i in range(n - 1, 0, -1))):
        positions = list(range(n))
        for i, j in zip(range(n - 1, 0, -1), choices):
            positions[i], positions[j] = positions[j], positions[i]
        yield tuple(positions)


def actual_conditional_oracle_law(alpha, atom_count):
    """Enumerate all adaptive integer-draw paths of the actual implementation."""
    class NeedDraw(Exception):
        def __init__(self, bound):
            self.bound = bound

    outcomes = Counter()
    draws = 0

    def visit(answers, mass):
        nonlocal draws
        cursor = 0

        def oracle(bound):
            nonlocal cursor
            if cursor == len(answers):
                raise NeedDraw(bound)
            value = answers[cursor]
            cursor += 1
            assert value < bound
            return value
        try:
            mirror = sample_conditional(alpha, atom_count, oracle)
        except NeedDraw as missing:
            draws += 1
            for value in range(missing.bound):
                visit(answers + [value], mass / missing.bound)
        else:
            assert cursor == len(answers)
            outcomes[mirror] += mass
    visit([], Fraction(1))
    return outcomes, draws


def expect_raises(kind, call):
    try:
        call()
    except kind:
        return
    raise AssertionError(f"expected {kind.__name__}")


def verify():
    residual_states = 0
    brute_assignments_checked = 0
    zero_states = 0
    for atoms in range(5):
        for remaining in range(7):
            vectors = list(compositions(remaining, atoms))
            for s in vectors:
                all_mirrors = list(unique_assignments(s))
                for r in vectors:
                    alpha = expand(r)
                    explicit = sum(all(a != b for a, b in zip(alpha, mirror))
                                   for mirror in all_mirrors)
                    rook = count_completions(r, s)
                    assert rook == explicit == recurrence_oracle(r, s)
                    assert (rook > 0) == all(a + b <= remaining
                                            for a, b in zip(r, s))
                    residual_states += 1
                    brute_assignments_checked += len(all_mirrors)
                    zero_states += rook == 0

    conditional_cases = conditional_leaves = equality_cases = zero_atom_cases = 0
    histogram_cases = infeasible_cases = 0
    for atoms in range(1, 5):
        for n in range(1, 8):
            for histogram in compositions(n, atoms):
                histogram_cases += 1
                alpha = expand(histogram)
                feasible = 2 * max(histogram) <= n
                if not feasible:
                    assert count_completions(histogram, histogram) == 0
                    for sampler in (sample_conditional, sample_rejection):
                        expect_raises(ValueError, lambda f=sampler: f(alpha, atoms))
                    infeasible_cases += 1
                    continue
                law = conditional_leaf_law(alpha, histogram)
                explicit = {mirror for mirror in unique_assignments(histogram)
                            if all(a != b for a, b in zip(alpha, mirror))}
                count = count_completions(histogram, histogram)
                assert set(law) == explicit and len(law) == count
                assert set(law.values()) == {Fraction(1, count)}
                assert sum(law.values()) == 1
                conditional_cases += 1
                conditional_leaves += len(law)
                equality_cases += 2 * max(histogram) == n
                zero_atom_cases += 0 in histogram

    shuffle_paths = shuffle_cases = shuffle_feasible_cases = 0
    for n in range(1, 7):
        paths = list(fisher_yates_positions(n))
        assert len(paths) == len(set(paths)) == factorial(n)
        shuffle_paths += len(paths)
        for atoms in range(1, 5):
            for histogram in compositions(n, atoms):
                alpha = expand(histogram)
                counts = Counter(tuple(alpha[i] for i in path) for path in paths)
                multiplicity = prod(factorial(count) for count in histogram)
                assert set(counts.values()) == {multiplicity}
                assert len(counts) == factorial(n) // multiplicity
                accepted = {mirror: count for mirror, count in counts.items()
                            if all(a != b for a, b in zip(alpha, mirror))}
                valid = count_completions(histogram, histogram)
                assert len(accepted) == valid
                if valid:
                    total = sum(accepted.values())
                    assert {Fraction(c, total) for c in accepted.values()} == {Fraction(1, valid)}
                    shuffle_feasible_cases += 1
                shuffle_cases += 1

    actual_laws = []
    for alpha, atoms in [((0, 1), 2), ((0, 1, 2), 3),
                         ((0, 1, 2, 3), 4), ((0, 0, 1, 2), 3),
                         ((1, 3, 1, 2), 5)]:
        law, calls = actual_conditional_oracle_law(alpha, atoms)
        h = tuple(alpha.count(a) for a in range(atoms))
        count = count_completions(h, h)
        assert len(law) == count and set(law.values()) == {Fraction(1, count)}
        actual_laws.append({"alpha": alpha, "atom_count": atoms, "outputs": count,
                            "every_output_probability": str(Fraction(1, count)),
                            "adaptive_draw_nodes": calls})

    # Bounded bit-oracle checks include a rejected bit block and powers of two.
    consumed = []
    stream = iter([7, 5, 4])
    def bits(k):
        consumed.append(k)
        return next(stream)
    assert exact_randbelow(5, bits) == 4 and consumed == [3, 3, 3]
    assert exact_randbelow(1, lambda k: (_ for _ in ()).throw(AssertionError())) == 0
    assert exact_randbelow(8, lambda k: 7 if k == 3 else -1) == 7
    bit_support_checks = 0
    for bound in range(2, 65):
        width = (bound - 1).bit_length()
        accepted = [value for value in range(1 << width) if value < bound]
        assert accepted == list(range(bound))
        assert Fraction(bound, 1 << width) > Fraction(1, 2)
        for value in accepted:
            assert exact_randbelow(bound, lambda k, v=value: v) == value
        bit_support_checks += 1
    expect_raises(ValueError, lambda: exact_randbelow(0))
    expect_raises(ValueError, lambda: exact_randbelow(3, lambda k: 4))
    expect_raises(TypeError, lambda: exact_randbelow(True))
    assert count_completions((), ()) == 1
    assert count_completions((0, 0), (0, 0)) == 1
    assert count_completions((-1, 1), (0, 0)) == 0
    assert count_completions((1, 0), (0, 0)) == 0
    expect_raises(ValueError, lambda: count_completions((1,), (1, 0)))
    expect_raises(TypeError, lambda: count_completions((1.0,), (1,)))
    # A labeled-record transition has no extra target-slot multiplicity s_b.
    # Here the current record's real atom is 3 and its residual count is removed.
    multiplicity_parent = count_completions((1, 1, 1, 1), (2, 1, 1, 0))
    multiplicity_children = [count_completions((1, 1, 1, 0), target)
                             for target in [(1, 1, 1, 0), (2, 0, 1, 0), (2, 1, 0, 0)]]
    assert multiplicity_parent == 4 and multiplicity_children == [2, 1, 1]
    assert sum(multiplicity_children) == multiplicity_parent
    assert sum(s * c for s, c in zip((2, 1, 1), multiplicity_children)) != multiplicity_parent
    for sampler in (sample_conditional, sample_rejection):
        expect_raises(ValueError, lambda f=sampler: f((), 1))
        expect_raises(ValueError, lambda f=sampler: f((0,), 1))
        expect_raises(ValueError, lambda f=sampler: f((0, 2), 2))
        expect_raises(TypeError, lambda f=sampler: f((True, 1), 2))
        expect_raises(ValueError, lambda f=sampler: f((0, 1), 2, lambda m: m))

    smoke = []
    # Seeds are fixed for reproducibility; these rows do not test uniformity.
    for sampler in (sample_conditional, sample_rejection):
        for seed, alpha, atoms in [
                (20261026, (0, 0, 1, 1, 2, 2), 3),
                (20261027, (0, 0, 0, 1, 1, 1), 2),
                (20261028, (1, 4, 1, 3, 4, 3), 6),
                (20261029, tuple(range(8)), 8)]:
            rng = random.Random(seed)
            mirror = sampler(alpha, atoms, lambda m: exact_randbelow(m, rng.getrandbits))
            assert Counter(mirror) == Counter(alpha)
            assert all(a != b for a, b in zip(alpha, mirror))
            smoke.append({"sampler": sampler.__name__, "seed": seed,
                          "alpha": alpha, "atom_count": atoms, "mirror": mirror})

    examples = []
    for histogram in [(1, 1), (1,) * 4, (1,) * 8, (2, 2), (2,) * 3,
                      (2,) * 4, (2,) * 8, (2,) * 16, (3, 3), (5, 5),
                      (10, 10), (20, 20), (3, 2, 1), (4, 2, 2),
                      (0, 2, 0, 2)]:
        n = sum(histogram)
        total = factorial(n) // prod(factorial(c) for c in histogram)
        valid = count_completions(histogram, histogram)
        probability = Fraction(valid, total)
        examples.append({"histogram": histogram, "N": n, "valid_mirrors": valid,
                         "multiset_assignments": total, "acceptance_probability": str(probability),
                         "expected_attempts": str(1 / probability),
                         "expected_forbidden_matches": str(Fraction(sum(c*c for c in histogram), n))})

    return {
        "status": "PASS — bounded exact verification; not a general proof or deployment benchmark",
        "environment": {"python": platform.python_version(), "implementation": platform.python_implementation(),
                        "system": platform.system(), "machine": platform.machine()},
        "command": "python3 -B notes/research/D1/r1/verify_samplers.py --output-dir notes/research/D1/r1",
        "limits": {"residual_atoms_inclusive": [0, 4], "residual_R_inclusive": [0, 6],
                   "full_histogram_atoms_inclusive": [1, 4], "full_histogram_N_inclusive": [1, 7],
                   "fisher_yates_N_inclusive": [1, 6], "randbelow_bounds_inclusive": [2, 64]},
        "residual_checks": {"states": residual_states, "explicit_assignment_checks": brute_assignments_checked,
                            "zero_count_states": zero_states, "methods": ["rook formula", "independent recurrence", "explicit multiset sequences"],
                            "residual_Hall_equivalence": True},
        "conditional_checks": {"histograms_examined": histogram_cases, "feasible_histograms": conditional_cases,
                               "infeasible_histograms_rejected": infeasible_cases, "complete_mirror_leaves": conditional_leaves,
                               "boundary_equality_histograms": equality_cases, "histograms_with_zero_atoms": zero_atom_cases,
                               "all_leaf_probabilities_exactly_inverse_count": True,
                               "record_order_note": "All histogram cases use canonical real-record order; arbitrary orders follow the general labeled-record proof, not this finite check."},
        "shuffle_checks": {"distinct_labeled_choice_paths": shuffle_paths, "histogram_cases": shuffle_cases,
                           "feasible_histogram_cases": shuffle_feasible_cases,
                           "every_multiset_assignment_preimages_equal_product_factorials": True,
                           "accepted_one_trial_law_exactly_uniform": True},
        "actual_conditional_implementation_oracle_laws": actual_laws,
        "bit_oracle_checks": {"bounds_checked": bit_support_checks, "rejected_blocks_before_acceptance": 2,
                              "bound_one_consumes_no_bits": True, "power_of_two_has_no_rejection": True},
        "seeded_execution_smoke_tests_not_uniformity_tests": smoke,
        "exact_acceptance_examples": examples,
        "excluded_claims": ["No timings or deployment performance measurements", "No empirical median-attempt claim",
                            "No Poisson approximation asserted exact", "No mathematical proof inferred solely from these tests",
                            "No D2/full-view security, D3 uncertainty bound, or D4 evaluation result"],
    }


def render(result):
    lines = [result["status"], "Environment: " + json.dumps(result["environment"], sort_keys=True),
             "Command: " + result["command"], ""]
    for key in ["limits", "residual_checks", "conditional_checks", "shuffle_checks", "bit_oracle_checks"]:
        lines += [key + ":", json.dumps(result[key], indent=2, sort_keys=True), ""]
    lines += ["Actual conditional implementation: exhaustive adaptive integer-oracle paths"]
    lines += [json.dumps(row, sort_keys=True) for row in result["actual_conditional_implementation_oracle_laws"]]
    lines += ["", "Seeded execution smoke tests ONLY (not uniformity tests)"]
    lines += [json.dumps(row, sort_keys=True) for row in result["seeded_execution_smoke_tests_not_uniformity_tests"]]
    lines += ["", "Exact acceptance examples (no approximations):", "histogram | valid mirrors | multiset assignments | p_accept | E[attempts] | E[forbidden matches]"]
    for row in result["exact_acceptance_examples"]:
        lines.append(f"{row['histogram']} | {row['valid_mirrors']} | {row['multiset_assignments']} | "
                     f"{row['acceptance_probability']} | {row['expected_attempts']} | {row['expected_forbidden_matches']}")
    lines += ["", "Scope exclusions:"] + result["excluded_claims"]
    return "\n".join(lines) + "\n"


def save_identical_or_new(path, content):
    encoded = content.encode("utf-8")
    if path.exists():
        if path.read_bytes() != encoded:
            raise FileExistsError(f"Refusing to overwrite differing prior output: {path}")
    else:
        with path.open("xb") as stream:
            stream.write(encoded)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()
    result = verify()
    output = render(result)
    if args.output_dir:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        save_identical_or_new(args.output_dir / "verification-results.json",
                              json.dumps(result, indent=2, ensure_ascii=False) + "\n")
        save_identical_or_new(args.output_dir / "verification-output.txt", output)
    print(output, end="")


if __name__ == "__main__":
    main()

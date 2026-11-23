"""Bounded exact assignment analysis; not an empirical privacy estimator.

D3's approved implementation supplies enumeration, count bounds and cycle
operations. This adapter adds explicit resource gates and exact conditioning.
Every posterior below assumes exact-uniform valid-mirror sampling. Its prior is
specified separately. Deterministic graph fixtures are fixed observations, not
draws from the distribution induced by PhantomRange.
"""
from __future__ import annotations

import math
import random
from fractions import Fraction

from .references import load_d3


DEFAULT_LIMITS = {
    "max_records": 16,
    "max_endpoint_choices": 65536,
    "cycle_max_records": 2000,
    "max_cycle_family": 4096,
    "max_bound_records": 1000,
}
# Configurations can reduce or increase defaults only within these safety caps.
HARD_LIMITS = {
    "max_records": 20,
    "max_endpoint_choices": 1 << 20,
    "cycle_max_records": 5000,
    "max_cycle_family": 65536,
    "max_bound_records": 4096,
}


def _integer(value, name, minimum=0):
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")
    return value


def _limits(overrides):
    result = dict(DEFAULT_LIMITS)
    if overrides:
        unknown = set(overrides) - set(result)
        if unknown:
            raise ValueError(f"unknown uncertainty limits: {sorted(unknown)}")
        result.update(overrides)
    for name, value in result.items():
        _integer(value, name)
        if value > HARD_LIMITS[name]:
            raise ValueError(f"{name} exceeds hard cap {HARD_LIMITS[name]}")
    return result


def _json_integer(value):
    # Avoid Python's decimal integer conversion limit for large exact bounds.
    return value if value.bit_length() <= 4096 else {"encoding": "hex", "value": hex(value)}


def _rational(value):
    value = Fraction(value)
    return {"numerator": _json_integer(value.numerator),
            "denominator": _json_integer(value.denominator)}


def _log2(value):
    value = Fraction(value)
    return math.log2(value.numerator) - math.log2(value.denominator)


def _bound(name, value=None, *, exponent=None, reason=None):
    row = {"name": name, "kind": "count_lower_bound", "status": "computed",
           "value": None, "log2_value": None, "gap_bits_to_exact_count": None}
    if reason:
        row.update(status="not_computed_limit", reason=reason)
    elif exponent is not None:
        row["power_of_two_exponent"] = exponent
        row["log2_value"] = exponent
        row["exact_expression"] = f"2^{exponent}"
        if exponent <= 4096:
            row["value"] = _rational(1 << exponent)
        else:
            row["value_encoding_note"] = "Exact exponent retained; integer not materialized."
    else:
        value = Fraction(value)
        row["value"] = _rational(value)
        row["log2_value"] = _log2(value)
    return row


def _posterior(masks, weights, edges, atoms, known):
    """Condition existing exact weights; never use a D3 bound after disclosure."""
    surviving = [(mask, weight) for mask, weight in zip(masks, weights)
                 if all(edges[i][(mask >> i) & 1] == atom for i, atom in known.items())]
    if not surviving:
        raise ValueError("disclosure has zero probability under the selected prior")
    mass = sum(weight for _, weight in surviving)
    guess = Fraction(max(weight for _, weight in surviving), mass)
    marginals = []
    unique = []
    for i in range(len(edges)):
        totals = {}
        for mask, weight in surviving:
            atom = edges[i][(mask >> i) & 1]
            totals[atom] = totals.get(atom, 0) + weight
        if i not in known and len(totals) == 1:
            unique.append(i)
        marginals.append({"record_id_zero_based": i,
                          "probabilities": [{"atom": atom, "probability": _rational(Fraction(w, mass))}
                                            for atom, w in sorted(totals.items())]})
    return {
        "support_size": len(surviving),
        "guess_probability": _rational(guess),
        "pointwise_min_entropy_bits": -_log2(guess),
        "pointwise_min_entropy_exact_log2_ratio": {
            "numerator": _json_integer(guess.denominator),
            "denominator": _json_integer(guess.numerator),
        },
        "entropy_semantics": "pointwise posterior min-entropy; not Shannon or averaged conditional entropy",
        "support_log2_bits": math.log2(len(surviving)),
        "support_log2_exact_argument": len(surviving),
        "conditioning_probability_given_F_and_prior": _rational(Fraction(mass, sum(weights))),
        "uniquely_determined_undisclosed_count": len(unique),
        "uniquely_determined_undisclosed_record_ids_zero_based": unique,
        "marginals": marginals,
    }


def _priors(specs, records, atoms):
    specs = [{"name": "uniform", "kind": "uniform"}] if specs is None else list(specs)
    if not specs or len(specs) > 4:
        raise ValueError("provide 1 to 4 explicit priors")
    names = set()
    for spec in specs:
        name = spec.get("name", spec.get("kind"))
        if not isinstance(name, str) or not name or name in names:
            raise ValueError("prior names must be nonempty and unique")
        names.add(name)
        kind = spec.get("kind")
        if kind == "uniform":
            if "weights" in spec:
                raise ValueError("uniform prior cannot specify record weights")
            yield name, kind, None
        elif kind == "record_weighted":
            weights = spec.get("weights")
            if not isinstance(weights, (list, tuple)) or len(weights) != records:
                raise ValueError("record_weighted prior needs one row per record")
            for row in weights:
                if not isinstance(row, (list, tuple)) or len(row) != atoms:
                    raise ValueError("prior weight rows must cover every declared atom")
                for weight in row:
                    _integer(weight, "prior weight", 1)
                    if weight > 1_000_000:
                        raise ValueError("prior weight exceeds bounded experiment limit")
            yield name, kind, weights
        else:
            raise ValueError(f"unsupported prior kind: {kind!r}")


def analyze(alpha, mirror, atom_count, limits=None, disclosure_counts=(0,),
            disclosure_seed=0, prior_specs=None, provenance="d1_sample"):
    """Analyze one fixed candidate family with exact arithmetic and hard caps.

    ``record_weighted`` specifies pi(beta|pp) proportional to the product of
    positive record/atom weights, restricted to Omega_n. This is a deliberately
    nonexchangeable sensitivity prior, not a D3 privacy theorem assumption.
    Known records are prefixes of a separately seeded, value-independent
    permutation of record labels; their disclosed atoms are the actual alpha.
    Bound values use Fraction, whereas displayed bit values are float logs.
    """
    alpha, mirror = tuple(alpha), tuple(mirror)
    atoms = _integer(atom_count, "atom_count", 1)
    records = len(alpha)
    if records < 1 or len(mirror) != records:
        raise ValueError("nonempty equal-length real and mirror assignments required")
    counts = [0] * atoms
    mirror_counts = [0] * atoms
    for real, other in zip(alpha, mirror):
        _integer(real, "real atom")
        _integer(other, "mirror atom")
        if real >= atoms or other >= atoms or real == other:
            raise ValueError("record endpoints must be distinct declared atoms")
        counts[real] += 1
        mirror_counts[other] += 1
    if counts != mirror_counts:
        raise ValueError("mirror does not preserve the real histogram")
    limits = _limits(limits)
    _integer(disclosure_seed, "disclosure_seed")
    if not isinstance(provenance, str) or not provenance:
        raise ValueError("explicit nonempty input provenance required")
    disclosures = list(disclosure_counts)
    if len(disclosures) > 16 or len(set(disclosures)) != len(disclosures):
        raise ValueError("at most 16 distinct disclosure counts are allowed")
    for k in disclosures:
        _integer(k, "disclosure count")
        if k > records:
            raise ValueError("disclosure count exceeds number of records")
    priors = list(_priors(prior_specs, records, atoms))
    ref = load_d3()
    n = tuple(counts)
    edges = tuple(tuple(sorted((a, b))) for a, b in zip(alpha, mirror))
    base_mask = sum((a == v) << i for i, (a, (_, v)) in enumerate(zip(alpha, edges)))
    assert ref.histogram(atoms, edges) == n
    bounds = [_bound("max_load_cycle", exponent=max(n))]
    result = {
        "schema_version": 1, "input_provenance": provenance,
        "observation_semantics": "fixed candidate family; graph enumeration is not the PhantomRange sampling distribution",
        "records": records, "atom_count": atoms, "histogram": list(n),
        "limits_used": limits,
        "requested_disclosure_counts": disclosures,
        "disclosure_seed": disclosure_seed,
        "disclosure_selection_rule": "prefix of a separately seeded permutation of record labels, independent of atom values",
        "conditioning": "F, all public parameters; additional disclosure only where explicitly recorded",
        "sampling_assumption_for_posteriors": "exact-uniform valid mirror sampling, positive-probability observation",
        "numeric_semantics": "exact integer/rational counts and probabilities; bit values are floating-point logarithms for presentation",
        "bounds": bounds, "structural": {}, "priors": [],
    }
    if records <= limits["max_bound_records"]:
        s, w = ref.degree_bound(n), ref.permanent_bound(n)
        sr, wr = 2 * ref.ceiling(s), 2 * ref.ceiling(w / 2)
        histogram_bound = max(1 << max(n), sr, wr)
        bounds.extend([
            _bound("degree_S_raw", s), _bound("degree_2ceilS", sr),
            _bound("permanent_W_raw", w), _bound("permanent_2ceilW_over2", wr),
            _bound("histogram_combined", histogram_bound),
        ])
    else:
        reason = "records exceed max_bound_records; no floating-point substitute"
        bounds.extend(_bound(name, reason=reason) for name in
                      ["degree_S_raw", "degree_2ceilS", "permanent_W_raw",
                       "permanent_2ceilW_over2", "histogram_combined"])

    family = None
    if records <= limits["cycle_max_records"]:
        parts = ref.components(atoms, edges)
        exponent = sum(max(n[a] for a in part) for part in parts)
        bounds.append(_bound("component_max_load", exponent=exponent))
        cycles = ref.directed_cycles(edges, base_mask)
        bounds.append(_bound("cycle_decomposition", exponent=len(cycles)))
        # Do not even construct 2^t when testing the cap.
        can_materialize = (limits["max_cycle_family"] > 0 and
                           len(cycles) < limits["max_cycle_family"].bit_length())
        if can_materialize:
            family = ref.reversal_family(base_mask, cycles)
        result["structural"] = {
            "status": "computed", "components_with_edges": [list(part) for part in parts],
            "cycle_count": len(cycles),
            "cycle_record_indices_zero_based": [list(cycle) for cycle in cycles],
            "cycle_family_materialization": "completed" if can_materialize else "not_run_limit",
            "materialized_cycle_family_size": len(family) if family is not None else None,
            "cycle_decomposition_note": "one deterministic decomposition; not an optimized maximum-cycle count",
        }
        if records <= limits["max_bound_records"]:
            component_product = 1
            for part in parts:
                local = tuple(n[a] for a in part)
                component_product *= max(1 << max(local), 2 * ref.ceiling(ref.degree_bound(local)),
                                         2 * ref.ceiling(ref.permanent_bound(local) / 2))
            bounds.append(_bound("component_histogram_product", component_product))
            bounds.append(_bound("component_degree_2cS", (1 << len(parts)) * s))
        else:
            for name in ["component_histogram_product", "component_degree_2cS"]:
                bounds.append(_bound(name, reason="records exceed max_bound_records"))
    else:
        result["structural"] = {"status": "not_run_limit", "reason": "records exceed cycle_max_records"}
        for name in ["component_max_load", "cycle_decomposition", "component_histogram_product", "component_degree_2cS"]:
            bounds.append(_bound(name, reason="records exceed cycle_max_records"))

    # Check the exponent before constructing or enumerating endpoint choices.
    can_enumerate = (records <= limits["max_records"] and limits["max_endpoint_choices"] > 0
                     and records < limits["max_endpoint_choices"].bit_length())
    if not can_enumerate:
        result["enumeration"] = {
            "status": "not_run_limit", "world_count": None,
            "endpoint_choices": (1 << records) if records <= 20 else None,
            "endpoint_choices_exact_expression": f"2^{records}",
            "reason": "records or endpoint choices exceed declared exact-enumeration limits",
        }
        result["priors"] = [{"name": name, "kind": kind, "status": "not_run_limit",
                             "reason": "exact worlds unavailable; no posterior estimated from bounds"}
                            for name, kind, _ in priors]
        return result

    masks = ref.valid_masks(atoms, edges, n)
    assert base_mask in masks and masks
    count = len(masks)
    if family is not None:
        assert family <= set(masks)
    result["enumeration"] = {"status": "completed", "world_count": count,
                             "endpoint_choices": 1 << records,
                             "method": "approved D3 direct labeled endpoint enumeration"}
    support_bits = math.log2(count)
    for row in bounds:
        if row["status"] == "computed":
            # General validity is established in D3, not by this finite check.
            exponent = row.get("power_of_two_exponent")
            if exponent is not None:
                assert count >= 1 << exponent
            else:
                numerator, denominator = row["value"]["numerator"], row["value"]["denominator"]
                assert isinstance(numerator, int) and isinstance(denominator, int)
                assert count * denominator >= numerator
            row["gap_bits_to_exact_count"] = max(0.0, support_bits - row["log2_value"])
    order = list(range(records))
    random.Random(disclosure_seed).shuffle(order)
    result["disclosure_selection"] = {
        "rule": "prefix of a seeded permutation of record labels, independent of atom values",
        "seed": disclosure_seed, "record_order_zero_based": order,
        "revealed_value": "actual alpha of each selected labeled record",
    }
    for name, kind, matrix in priors:
        weights = [1 if matrix is None else math.prod(matrix[i][edge[(mask >> i) & 1]]
                   for i, edge in enumerate(edges)) for mask in masks]
        prior = {
            "name": name, "kind": kind, "status": "completed",
            "definition": ("uniform on Omega_n conditional on all public parameters" if matrix is None else
                           "pi(beta|pp) proportional to product_i weights[i][beta(i)] on Omega_n"),
            "weights": matrix,
            "d3_privacy_applicable_before_disclosure": matrix is None,
            "before_disclosure": _posterior(masks, weights, edges, atoms, {}),
            "disclosures": [],
        }
        for k in disclosures:
            known = {i: alpha[i] for i in order[:k]}
            item = _posterior(masks, weights, edges, atoms, known)
            item.update(known_count=k, known_record_ids_zero_based=order[:k],
                        disclosed_atoms=[alpha[i] for i in order[:k]],
                        d3_original_or_residual_bound_applied=False,
                        bounds_after_disclosure=None)
            prior["disclosures"].append(item)
        result["priors"].append(prior)
    return result

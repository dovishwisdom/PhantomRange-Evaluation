"""Reproduce exact assignment counts for the four balanced AES-GCM instances.

Run with Python 3.12 from a checkout. The original archive supplies the seeds
and replay checkpoints. Only the four encrypted timing jobs are needed: the
other backend and instrumentation passes reuse the same instances.
"""
import csv
import hashlib
import json
from collections import Counter, defaultdict
from itertools import combinations
from math import comb, factorial, log2, prod
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "original-zips" / "D4-r2-crypto-20261029-171048.zip"
OUTPUT = ROOT / "data" / "exact-assignment-counts.csv"


def mirror_completions(real_left, mirror_left):
    """Count remaining mirror sequences using the forbidden rook blocks (D1)."""
    n = sum(real_left)
    if any(r + m > n for r, m in zip(real_left, mirror_left)):
        return 0
    # r rows and m labeled slots of the same atom form one forbidden block.
    # Choosing k nonattacking rooks there contributes C(r,k) C(m,k) k!.
    counts = [1]
    for r, m in zip(real_left, mirror_left):
        block = [comb(r, k) * comb(m, k) * factorial(k) for k in range(min(r, m) + 1)]
        product_counts = [0] * (len(counts) + len(block) - 1)
        for i, left in enumerate(counts):
            for j, right in enumerate(block):
                product_counts[i + j] += left * right
        counts = product_counts
    labeled = sum((-1) ** k * c * factorial(n - k) for k, c in enumerate(counts))
    # Permuting slots within any mirror atom leaves its sequence unchanged.
    sequences, remainder = divmod(labeled, prod(factorial(m) for m in mirror_left))
    if sequences < 0 or remainder:
        raise ArithmeticError("invalid residual mirror-completion count")
    return sequences


def replay_assignments(histogram, data_seed, mirror_seed):
    """Replay the archived synthetic data shuffle and conditional sampler."""
    alpha = [atom for atom, size in enumerate(histogram) for _ in range(size)]
    Random(data_seed).shuffle(alpha)
    rng = Random(mirror_seed)
    real_left = list(histogram)
    mirror_left = list(histogram)
    mirror = []
    randbelow_calls = bit_calls = 0
    for real in alpha:
        real_left[real] -= 1
        weights = []
        for atom, capacity in enumerate(mirror_left):
            if atom == real or capacity == 0:
                weights.append(0)
            else:
                child = mirror_left.copy()
                child[atom] -= 1
                weights.append(mirror_completions(real_left, child))

        total = sum(weights)
        if total <= 0:
            raise ValueError("no valid mirror completion during replay")
        # One randbelow call per record, including bound 1 (zero bit calls).
        randbelow_calls += 1
        ticket = 0
        if total > 1:
            width = (total - 1).bit_length()
            while True:
                bit_calls += 1
                ticket = rng.getrandbits(width)
                if ticket < total:
                    break
        for atom, weight in enumerate(weights):
            if ticket < weight:
                mirror.append(atom)
                mirror_left[atom] -= 1
                break
            ticket -= weight

    encoded = json.dumps(mirror, separators=(",", ":")).encode("ascii")
    return alpha, mirror, {
        "mirror_sha256": hashlib.sha256(encoded).hexdigest(),
        "sampler_randbelow_calls": randbelow_calls,
        "sampler_bit_calls": bit_calls,
    }


def count_by_pair_groups(pairs, histogram):
    """Equation (17): group labeled records by unordered pair {u,v}."""
    groups = sorted(Counter(pairs).items())
    binomials = [[comb(m, x) for x in range(m + 1)] for _, m in groups]
    # After the last pair touching an atom, its remaining quota must be zero.
    last = {atom: i for i, (pair, _) in enumerate(groups) for atom in pair}

    def tally(i, quota):
        if i == len(groups):
            return int(not any(quota))
        (u, v), m = groups[i]
        low, high = max(0, m - quota[v]), min(m, quota[u])
        if i == last[u]:
            low = max(low, quota[u])
        if i == last[v]:
            high = min(high, m - quota[v])
        total = 0
        for x in range(low, high + 1):
            child = quota.copy()
            child[u] -= x
            child[v] -= m - x
            total += binomials[i][x] * tally(i + 1, child)
        return total

    return tally(0, list(histogram))


def count_by_record(alpha, mirror, histogram):
    """Separate DP: choose an endpoint for each labeled record, in order."""
    states = {(0,) * len(histogram): 1}
    for real, other in zip(alpha, mirror, strict=True):
        next_states = defaultdict(int)
        for used, ways in states.items():
            for atom in (real, other):
                if used[atom] < histogram[atom]:
                    new = list(used)
                    new[atom] += 1
                    next_states[tuple(new)] += ways
        states = next_states
    return states.get(tuple(histogram), 0)


def count_instance(archive, members, size, replicate):
    job_id = f"encrypted_{size}__{replicate}__timing"
    prefix = f"results/jobs/{job_id}/"
    job = json.loads(archive.read(members[prefix + "job.json"]))
    result = json.loads(archive.read(members[prefix + "result.json"]))
    histogram = job["case"]["dataset"]["histogram"]
    seeds = job["replicate"]
    summary = result["summary"]
    if (job["job_id"] != job_id or seeds["id"] != replicate
            or result["status"] != "ok" or summary["sample_status"] != "completed"
            or job["case"]["sampler"] != "conditional" or histogram != [size // 4] * 4):
        raise ValueError(f"{job_id}: unexpected job configuration or status")

    alpha, mirror, stats = replay_assignments(histogram, seeds["data_seed"], seeds["mirror_seed"])
    for key, observed in stats.items():
        if observed != summary[key]:
            raise ValueError(f"{job_id}: {key} mismatch: replay={observed}, archive={summary[key]}")

    pairs = [tuple(sorted((a, b))) for a, b in zip(alpha, mirror, strict=True)]
    expected = Counter(dict(enumerate(histogram)))
    if Counter(alpha) != expected or Counter(mirror) != expected or any(a == b for a, b in pairs):
        raise ValueError(f"{job_id}: reconstructed assignments violate the model")
    grouped = count_by_pair_groups(pairs, histogram)
    by_record = count_by_record(alpha, mirror, histogram)
    if grouped != by_record or grouped < 1:
        raise ValueError(f"{job_id}: count check failed: Eq. (17)={grouped}, DP={by_record}")

    # m01, ..., m23 count records with each unordered pair of zero-based atoms.
    multiplicities = Counter(pairs)
    return {
        "job_id": job_id, "N": size, "replicate_id": replicate,
        "data_seed": seeds["data_seed"], "mirror_seed": seeds["mirror_seed"], **stats,
        **{f"m{u}{v}": multiplicities[u, v] for u, v in combinations(range(4), 2)},
        "exact_world_count": grouped, "dp_world_count": by_record,
        "log2_world_count": f"{log2(grouped):.9f}",
    }


def main():
    checksum_file = ARCHIVE.parent / "SHA256SUMS"
    checksums = {}
    for line in checksum_file.read_text(encoding="ascii").splitlines():
        digest, name = line.split()
        checksums[name] = digest
    with ARCHIVE.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != checksums[ARCHIVE.name]:
            raise ValueError(f"{ARCHIVE.name}: archive SHA-256 mismatch")
    with ZipFile(ARCHIVE) as archive:
        # zipfile can expose the Windows archive's backslashes as slashes.
        # Look up a portable name, then read the original ZipInfo entry.
        entries = archive.infolist()
        members = {entry.filename.replace("\\", "/"): entry for entry in entries}
        if len(members) != len(entries):
            raise ValueError(f"{ARCHIVE.name}: ambiguous member paths")
        rows = [count_instance(archive, members, size, rep)
                for size in (32, 128) for rep in ("r21", "r22")]

    # Complete all four comparisons before replacing a previously verified CSV.
    with TemporaryDirectory(dir=OUTPUT.parent) as temp:
        staged = Path(temp) / OUTPUT.name
        with staged.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        staged.replace(OUTPUT)
    for row in rows:
        print(f"{row['job_id']}: {row['exact_world_count']}")
    print(f"Verified four mirror replays and both exact counts; wrote {OUTPUT.name}.")


if __name__ == "__main__":
    main()

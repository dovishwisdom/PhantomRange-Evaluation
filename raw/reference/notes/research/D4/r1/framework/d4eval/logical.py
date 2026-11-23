"""D4 proposed logical prototype: deterministic dyadic maps, not a secure EMM.

Atoms are integer intervals [boundary[a], boundary[a+1]); queries are closed.
Seeded random.Random is a reproducibility device, not deployment randomness.
"""
from __future__ import annotations

import bisect
import csv
import hashlib
import random
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence


_RECORD_MAGIC = b"PRD4\x01"


def _int(value: object, name: str, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value


def validate_boundaries(boundaries: Sequence[int]) -> tuple[int, ...]:
    result = tuple(_int(x, "atom boundary") for x in boundaries)
    if len(result) < 2 or any(x >= y for x, y in zip(result, result[1:])):
        raise ValueError("at least two strictly increasing integer boundaries required")
    if result[0] < -(1 << 63) or result[-1] > (1 << 63):
        raise ValueError("record values must fit the signed 64-bit encoding")
    return result


def atom_for_value(value: int, boundaries: Sequence[int]) -> int:
    value = _int(value, "record value")
    if not boundaries[0] <= value < boundaries[-1]:
        raise ValueError(f"value {value} is outside the public atom domain")
    return bisect.bisect_right(boundaries, value) - 1


def encode_record(value: int, payload: bytes = b"") -> bytes:
    """Public canonical record encoding, with a searchable signed integer."""
    _int(value, "record value")
    if not -(1 << 63) <= value < (1 << 63):
        raise ValueError("record value does not fit int64")
    if not isinstance(payload, bytes):
        raise TypeError("payload must be bytes")
    return _RECORD_MAGIC + value.to_bytes(8, "big", signed=True) + payload


def decode_record(record: bytes) -> tuple[int, bytes]:
    if not isinstance(record, bytes) or not record.startswith(_RECORD_MAGIC):
        raise ValueError("invalid D4 record encoding")
    if len(record) < len(_RECORD_MAGIC) + 8:
        raise ValueError("truncated D4 record")
    offset = len(_RECORD_MAGIC)
    return int.from_bytes(record[offset:offset + 8], "big", signed=True), record[offset + 8:]


def pad_record(record: bytes, pad_bytes: int) -> bytes:
    """Manuscript Pad_L for byte-aligned L: t-bit length, record, zero tail.

    L=8*pad_bytes and t=ceil(log2(L+1))=L.bit_length(). Record length is in
    bits. All operations are public and injective; oversized inputs fail.
    """
    _int(pad_bytes, "pad_bytes", 1)
    if not isinstance(record, bytes):
        raise TypeError("record must be bytes")
    length_bits = len(record) * 8
    total_bits = pad_bytes * 8
    t = total_bits.bit_length()
    if length_bits > total_bits - t:
        raise ValueError("record exceeds public padding capacity")
    tail_bits = total_bits - t - length_bits
    encoded = (length_bits << (total_bits - t)) | (int.from_bytes(record, "big") << tail_bits)
    return encoded.to_bytes(pad_bytes, "big")


def unpad_record(padded: bytes) -> bytes:
    if not isinstance(padded, bytes) or not padded:
        raise ValueError("nonempty byte-aligned padded record required")
    total_bits = len(padded) * 8
    t = total_bits.bit_length()
    encoded = int.from_bytes(padded, "big")
    length_bits = encoded >> (total_bits - t)
    if length_bits % 8 or length_bits > total_bits - t:
        raise ValueError("invalid padded record length")
    tail_bits = total_bits - t - length_bits
    if encoded & ((1 << tail_bits) - 1):
        raise ValueError("nonzero padding tail")
    payload = (encoded >> tail_bits) & ((1 << length_bits) - 1)
    return payload.to_bytes(length_bits // 8, "big")


def minimum_padding_bytes(records: Sequence[bytes]) -> int:
    maximum = max((len(r) for r in records), default=0)
    size = max(1, maximum)
    while 8 * maximum > 8 * size - (8 * size).bit_length():
        size += 1
    return size


def _dataset_boundaries(case: Mapping) -> tuple[int, ...]:
    if "boundaries" in case:
        return validate_boundaries(case["boundaries"])
    histogram = case.get("histogram")
    if histogram is None:
        raise ValueError("CSV input requires explicit public boundaries")
    width = _int(case.get("atom_width", 100), "atom_width", 1)
    start = _int(case.get("domain_start", 0), "domain_start")
    return validate_boundaries(tuple(start + width * a for a in range(len(histogram) + 1)))


def generate_dataset(case: Mapping, data_seed: int) -> dict:
    """Construct one labeled dataset; never infer atoms/queries from data.

    Synthetic source: uniform shuffled atom-label multiset under ideal draws,
    independent uniform integer values within their assigned atoms. CSV source:
    exact input row order, strict integer value column, explicit file/row limits;
    no truncation, quantiles, or inferred partition. CSV priors are not asserted.
    """
    seed = _int(data_seed, "data_seed")
    bounds = _dataset_boundaries(case)
    atoms = len(bounds) - 1
    payload_bytes = _int(case.get("payload_bytes", 16), "payload_bytes", 0)
    if payload_bytes > 1_048_576:
        raise ValueError("payload_bytes exceeds the 1 MiB per-record safety limit")
    rng = random.Random(seed)
    source = case.get("source", "synthetic")
    metadata = {"source": source, "data_seed": seed, "rng": "random.Random/MT19937; reproducible, not cryptographic",
                "record_encoding": "PRD4-v1: 5-byte magic, int64 big-endian signed value, payload bytes"}
    if source == "synthetic":
        hist = tuple(_int(x, "histogram entry", 0) for x in case["histogram"])
        if len(hist) != atoms or not sum(hist):
            raise ValueError("histogram must have one entry per atom and N>=1")
        max_records = _int(case.get("max_records", 1_000_000), "max_records", 1)
        if sum(hist) > max_records:
            raise ValueError("synthetic record count exceeds explicit/configured max_records")
        if "alpha" in case:
            alpha = [_int(a, "constructed real atom", 0) for a in case["alpha"]]
            actual = Counter(alpha)
            if len(alpha) != sum(hist) or any(a >= atoms for a in alpha) or tuple(actual[a] for a in range(atoms)) != hist:
                raise ValueError("constructed alpha does not match declared histogram")
            metadata["prior_generation"] = "constructed fixed assignment; not a sampled assignment distribution"
            metadata["constructed_alpha"] = True
        else:
            alpha = [a for a, count in enumerate(hist) for _ in range(count)]
            rng.shuffle(alpha)
            metadata["prior_generation"] = "uniform multiset permutation under ideal draws; seeded PRNG experiment"
            metadata["constructed_alpha"] = False
        values = [rng.randrange(bounds[a], bounds[a + 1]) for a in alpha]
    elif source == "csv":
        path = Path(case["csv_path"])
        column = case["value_column"]
        max_records = _int(case["max_records"], "max_records", 1)
        max_input_bytes = _int(case.get("max_input_bytes", 64 * 1024 * 1024), "max_input_bytes", 1)
        if path.stat().st_size > max_input_bytes:
            raise ValueError("CSV exceeds max_input_bytes; not truncated")
        raw = path.read_bytes()
        metadata.update({"input_sha256": hashlib.sha256(raw).hexdigest(), "input_bytes": len(raw),
                         "input_name": path.name, "value_column": column, "prior_generation": "observed CSV; no exchangeability claim"})
        # utf-8-sig also handles Excel's UTF-8 BOM on Windows.
        import io
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
        if not reader.fieldnames or column not in reader.fieldnames:
            raise ValueError("configured value_column is absent from CSV header")
        values = []
        for row_number, row in enumerate(reader, start=2):
            if len(values) >= max_records:
                raise ValueError("CSV exceeds max_records; not truncated")
            field = row.get(column)
            if field is None or not field.strip():
                raise ValueError(f"missing integer at CSV row {row_number}")
            try:
                value = int(field.strip(), 10)
            except ValueError as error:
                raise ValueError(f"noninteger value at CSV row {row_number}") from error
            values.append(value)
        if not values:
            raise ValueError("CSV contains no records")
        alpha = [atom_for_value(value, bounds) for value in values]
        counter = Counter(alpha)
        hist = tuple(counter[a] for a in range(atoms))
        if "histogram" in case and tuple(case["histogram"]) != hist:
            raise ValueError("CSV histogram does not match declared histogram")
    else:
        raise ValueError("source must be synthetic or csv")
    records = [encode_record(value, rng.getrandbits(payload_bytes * 8).to_bytes(payload_bytes, "big"))
               for value in values]
    metadata["dataset_sha256"] = hashlib.sha256(b"".join(len(r).to_bytes(8, "big") + r for r in records)).hexdigest()
    return {"values": values, "records": records, "alpha": tuple(alpha), "histogram": hist,
            "boundaries": bounds, "metadata": metadata}


def generate_queries(boundaries: Sequence[int], count: int, seed: int, spec: Mapping | None = None
                     ) -> list[tuple[int, int]]:
    """Public-domain-only workload, fixed before seeing assignments/responses."""
    bounds = validate_boundaries(boundaries)
    _int(count, "query count", 0)
    _int(seed, "query seed")
    spec = {} if spec is None else dict(spec)
    rng = random.Random(seed)
    low, high = bounds[0], bounds[-1] - 1
    span = high - low + 1
    widths = tuple(_int(x, "query width", 1) for x in spec.get("widths", [1, max(1, span // 10), span]))
    if not widths or any(w > span for w in widths):
        raise ValueError("query widths must be nonempty and at most the public domain size")
    mode = spec.get("mode", "mixed")
    if mode not in {"mixed", "uniform"}:
        raise ValueError("query mode must be mixed or uniform")
    queries = []
    if spec.get("include_public_edges", mode == "mixed"):
        public = [(low, high), (low, low), (high, high)]
        if len(bounds) > 2:
            middle = bounds[len(bounds) // 2]
            public.extend([(middle, middle), (middle - 1, middle)])
        queries.extend(public[:count])
    while len(queries) < count:
        width = widths[rng.randrange(len(widths))]
        first = rng.randrange(low, high - width + 2)
        queries.append((first, first + width - 1))
    return queries


def make_handles(n: int, seed: int, width: int | None = None, security_bits: int = 128
                 ) -> tuple[bytes, ...]:
    """Seeded without-replacement handles independent of records/assignments.

    Default width is manuscript p. This seeded implementation is only the
    reproducibility path; it is not a cryptographic deployment generator.
    """
    _int(n, "record count", 1)
    _int(seed, "handle seed")
    _int(security_bits, "security_bits", 1)
    if width is None:
        extra = (max(n, 2) - 1).bit_length()
        width = (security_bits + extra + 7) // 8
    _int(width, "handle width", 1)
    if n > (1 << (8 * width)):
        raise ValueError("handle space smaller than requested tuple")
    rng = random.Random(seed)
    result, used = [], set()
    while len(result) < n:
        handle = rng.getrandbits(8 * width).to_bytes(width, "big")
        if handle not in used:
            used.add(handle)
            result.append(handle)
    return tuple(result)


@dataclass(frozen=True)
class Node:
    depth: int
    position: int
    start: int
    stop: int
    label: bytes


@dataclass
class LogicalIndex:
    boundaries: tuple[int, ...]
    nodes: tuple[Node, ...]
    postings: dict[bytes, tuple[bytes, ...]]
    handles: tuple[bytes, ...]
    depth: int
    scheme: str
    nodes_by_id: dict[tuple[int, int], Node]

    @property
    def pointer_count(self) -> int:
        return sum(len(posting) for posting in self.postings.values())

    @property
    def logical_handle_bytes(self) -> int:
        return self.pointer_count * (len(self.handles[0]) if self.handles else 0)

    def serialize(self) -> bytes:
        """Canonical plaintext map encoding; not an encrypted-index byte count."""
        return serialize_map(self.postings)


def dyadic_nodes(atom_count: int) -> tuple[Node, ...]:
    _int(atom_count, "atom_count", 1)
    depth = (atom_count - 1).bit_length()
    padded = 1 << depth
    depth_width = max(1, (depth.bit_length() + 7) // 8)
    position_width = max(1, (depth + 7) // 8)
    nodes = []
    for level in range(depth + 1):
        size = padded >> level
        for position in range((atom_count + size - 1) // size):
            start = position * size
            stop = min(atom_count, start + size)
            label = level.to_bytes(depth_width, "big") + position.to_bytes(position_width, "big")
            nodes.append(Node(level, position, start, stop, label))
    return tuple(nodes)


def build_index(alpha: Sequence[int], mirror_or_None: Sequence[int] | None,
                handles: Sequence[bytes], boundaries: Sequence[int]) -> LogicalIndex:
    bounds = validate_boundaries(boundaries)
    atoms = len(bounds) - 1
    alpha = tuple(_int(a, "real atom", 0) for a in alpha)
    handles = tuple(handles)
    if not alpha or len(alpha) != len(handles) or any(a >= atoms for a in alpha):
        raise ValueError("invalid assignment/handle dimensions")
    if any(not isinstance(h, bytes) or not h for h in handles) or len(set(handles)) != len(handles):
        raise ValueError("handles must be distinct nonempty byte strings")
    if len({len(h) for h in handles}) != 1:
        raise ValueError("handles must have fixed width")
    mirror = None if mirror_or_None is None else tuple(_int(a, "mirror atom", 0) for a in mirror_or_None)
    if mirror is not None:
        if len(mirror) != len(alpha) or any(a >= atoms for a in mirror):
            raise ValueError("invalid mirror dimensions")
        if Counter(alpha) != Counter(mirror) or any(a == b for a, b in zip(alpha, mirror)):
            raise ValueError("mirror must preserve histogram and avoid every real atom")
    nodes = dyadic_nodes(atoms)
    depth = (atoms - 1).bit_length()
    labels = {(node.depth, node.position): node.label for node in nodes}
    sets = {node.label: set() for node in nodes}
    for i, real in enumerate(alpha):
        record_atoms = (real,) if mirror is None else (real, mirror[i])
        for atom in record_atoms:
            for level in range(depth + 1):
                position = atom >> (depth - level)
                sets[labels[level, position]].add(handles[i])
    postings = {node.label: tuple(sorted(sets[node.label])) for node in nodes}
    return LogicalIndex(bounds, nodes, postings, handles, depth, "real_only" if mirror is None else "phantomrange",
                        {(node.depth, node.position): node for node in nodes})


def _aligned_interval(boundaries: Sequence[int], q: Sequence[int]) -> tuple[int, int]:
    if len(q) != 2:
        raise ValueError("query must contain two closed integer endpoints")
    lo, hi = (_int(x, "query endpoint") for x in q)
    if lo > hi:
        raise ValueError("query low endpoint exceeds high endpoint")
    if hi < boundaries[0] or lo >= boundaries[-1]:
        return 0, 0
    first = max(0, bisect.bisect_right(boundaries, lo) - 1)
    last = min(len(boundaries) - 2, bisect.bisect_right(boundaries, hi) - 1)
    return first, last + 1


def aligned_atoms(boundaries: Sequence[int], q: Sequence[int]) -> tuple[int, ...]:
    first, stop = _aligned_interval(boundaries, q)
    return tuple(range(first, stop))


def cover(index: LogicalIndex, q: Sequence[int]) -> tuple[Node, ...]:
    first, stop = _aligned_interval(index.boundaries, q)
    if first == stop:
        return ()
    by_id = index.nodes_by_id
    chosen = []
    def visit(level: int, position: int) -> None:
        node = by_id.get((level, position))
        if node is None or node.stop <= first or node.start >= stop:
            return
        if first <= node.start and node.stop <= stop:
            chosen.append(node)
        else:
            visit(level + 1, 2 * position)
            visit(level + 1, 2 * position + 1)
    visit(0, 0)
    return tuple(sorted(chosen, key=lambda node: (node.start, node.depth, node.position)))


def cover_labels(index: LogicalIndex, q: Sequence[int]) -> tuple[bytes, ...]:
    """Logical TokenGen input labels in the manuscript's public cover order."""
    return tuple(node.label for node in cover(index, q))


def query(index: LogicalIndex, q: Sequence[int]) -> dict:
    nodes = cover(index, q)
    postings = [index.postings[node.label] for node in nodes]
    handles = tuple(sorted({h for posting in postings for h in posting}))
    return {"handles": handles, "posting_occurrences": sum(map(len, postings)),
            "cover_nodes": tuple(node.label for node in nodes),
            "aligned_atoms": aligned_atoms(index.boundaries, q)}


def serialize_map(postings: Mapping[bytes, Sequence[bytes]]) -> bytes:
    """PRM1 + u64 entry count + (u32 label bytes + u64 count + u32 width + handles).

    Length fields are big-endian; keys and handles are lexicographically sorted.
    This serializes a logical map only and excludes Python/process overhead.
    """
    result = bytearray(b"PRM1" + len(postings).to_bytes(8, "big"))
    for label in sorted(postings):
        if not isinstance(label, bytes):
            raise TypeError("map labels must be bytes")
        posting = tuple(sorted(postings[label]))
        if len(set(posting)) != len(posting):
            raise ValueError("posting must be a set of handles")
        widths = {len(handle) for handle in posting}
        if len(widths) > 1:
            raise ValueError("posting handles must have fixed width")
        width = next(iter(widths), 0)
        result += len(label).to_bytes(4, "big") + label
        result += len(posting).to_bytes(8, "big") + width.to_bytes(4, "big")
        result += b"".join(posting)
    return bytes(result)


def filter_records(store: Mapping[bytes, bytes], handles: Sequence[bytes], q: Sequence[int],
                   *, padded: bool = False) -> tuple[bytes, ...]:
    """Local filtering only; no feedback/follow-up fetch is sent to a server."""
    if len(set(handles)) != len(handles):
        raise ValueError("fetch handles must have been deduplicated")
    lo, hi = q
    result = []
    for handle in handles:
        record = unpad_record(store[handle]) if padded else store[handle]
        value, _ = decode_record(record)
        if lo <= value <= hi:
            result.append(handle)
    return tuple(result)


def false_positive_metrics(values: Sequence[int], alpha: Sequence[int], handles: Sequence[bytes],
                           q: Sequence[int], baseline_candidates: Sequence[bytes],
                           pr_candidates: Sequence[bytes]) -> dict:
    """Disjoint false-positive counts for a paired baseline/PR query.

    baseline_candidates must be the real-only B(q) union; PR must contain it.
    Atom-alignment FP = baseline minus exact; mirror-added FP = PR minus baseline.
    """
    if len(values) != len(alpha) or len(values) != len(handles):
        raise ValueError("record dimensions differ")
    exact = {h for h, value in zip(handles, values) if q[0] <= value <= q[1]}
    baseline, phantom = set(baseline_candidates), set(pr_candidates)
    if not exact <= baseline <= phantom:
        raise AssertionError("paired candidate inclusion failed")
    return {"exact_matches": len(exact), "real_aligned_candidates": len(baseline),
            "pr_candidates": len(phantom), "atom_alignment_false_positives": len(baseline - exact),
            "mirror_added_false_positives": len(phantom - baseline),
            "total_false_positives": len(phantom - exact)}

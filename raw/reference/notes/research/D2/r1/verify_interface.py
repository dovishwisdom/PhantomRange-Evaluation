#!/usr/bin/env python3
"""PROPOSED D2 r1: finite structural checks, not a cryptographic proof.

No encryption primitive or sampler is implemented here. The checks compare
the original real/mirror membership rule with reconstruction from (pp,H,F,Q),
using the proposed node-identity, serialization, and reversible-padding rules.
All inputs are enumerated deterministically; no randomness or timings are used.
"""

import argparse
import itertools
import json
import platform
from pathlib import Path


def tree(atom_count):
    depth = (atom_count - 1).bit_length()
    nodes = {}
    for level in range(depth + 1):
        width = 1 << (depth - level)
        for index in range(1 << level):
            atoms = frozenset(range(index * width,
                                    min((index + 1) * width, atom_count)))
            if atoms:
                nodes[(level, index)] = atoms
    return depth, nodes


def encode_node(node, depth):
    level, index = node
    # Public fixed widths; neither field depends on record values.
    return (format(level, f"0{max(1, depth.bit_length())}b")
            + format(index, f"0{max(1, depth)}b"))


def cover(nodes, query_atoms):
    selected = []
    for node, atoms in nodes.items():
        if not atoms <= query_atoms:
            continue
        level, index = node
        parent = (level - 1, index // 2)
        if level == 0 or not nodes[parent] <= query_atoms:
            selected.append(node)
    return tuple(sorted(selected,
                        key=lambda node: (min(nodes[node]), node)))


def original_map(nodes, alpha, mirror, handles):
    return {node: tuple(sorted(handles[i] for i in range(len(alpha))
                              if alpha[i] in atoms or mirror[i] in atoms))
            for node, atoms in nodes.items()}


def reconstructed_map(nodes, family, handles):
    return {node: tuple(sorted(handles[i] for i, pair in enumerate(family)
                              if pair & atoms))
            for node, atoms in nodes.items()}


def query_transcript(mapping, labels):
    responses = tuple(mapping[node] for node in labels)
    fetches = tuple(sorted(set().union(*map(set, responses))))
    return responses, fetches


def pad(bits, total_length):
    prefix_length = total_length.bit_length()
    if total_length < 1 or len(bits) > total_length - prefix_length:
        raise ValueError("inadmissible message length")
    if any(bit not in "01" for bit in bits):
        raise ValueError("message must be a bit string")
    return (format(len(bits), f"0{prefix_length}b") + bits
            + "0" * (total_length - prefix_length - len(bits)))


def unpad(encoded):
    total_length = len(encoded)
    if total_length < 1 or any(bit not in "01" for bit in encoded):
        raise ValueError("invalid encoding")
    prefix_length = total_length.bit_length()
    message_length = int(encoded[:prefix_length], 2)
    if message_length > total_length - prefix_length:
        raise ValueError("invalid length prefix")
    tail = encoded[prefix_length + message_length:]
    if any(bit != "0" for bit in tail):
        raise ValueError("nonzero padding")
    return encoded[prefix_length:prefix_length + message_length]


def check():
    counts = dict(tree_sizes=0, interval_covers=0, real_assignments=0,
                  valid_ordered_real_mirror_pairs=0, distinct_families=0,
                  repeated_family_comparisons=0, query_transcripts=0,
                  empty_posting_list_occurrences=0,
                  padding_round_trips=0, malformed_padding_rejections=0)
    for atoms_count in range(1, 5):
        depth, nodes = tree(atoms_count)
        encodings = [encode_node(node, depth) for node in nodes]
        assert len(encodings) == len(set(encodings))
        assert len(set(map(len, encodings))) == 1
        assert all(nodes.values())
        queries = [frozenset()]
        queries += [frozenset(range(left, right + 1))
                    for left in range(atoms_count)
                    for right in range(left, atoms_count)]
        for query in queries:
            labels = cover(nodes, query)
            covered = [atom for node in labels for atom in nodes[node]]
            assert len(covered) == len(set(covered))
            assert set(covered) == query
            assert len(labels) <= (2 * depth if atoms_count > 1 else 1)
            counts["interval_covers"] += 1
        counts["tree_sizes"] += 1
        for record_count in range(1, 5):
            # Deliberately not in lexicographic record order.
            handles = tuple((17 * (record_count - i) + 3).to_bytes(2, "big")
                            for i in range(record_count))
            by_histogram = {}
            for alpha in itertools.product(range(atoms_count),
                                           repeat=record_count):
                histogram = tuple(alpha.count(atom)
                                  for atom in range(atoms_count))
                by_histogram.setdefault(histogram, []).append(alpha)
                counts["real_assignments"] += 1
            seen = {}
            for histogram, assignments in by_histogram.items():
                for alpha in assignments:
                    found = 0
                    for mirror in assignments:
                        if any(a == b for a, b in zip(alpha, mirror)):
                            continue
                        found += 1
                        family = tuple(frozenset((a, b))
                                       for a, b in zip(alpha, mirror))
                        direct = original_map(nodes, alpha, mirror, handles)
                        rebuilt = reconstructed_map(nodes, family, handles)
                        assert direct == rebuilt
                        assert sum(map(len, direct.values())) <= record_count * (2 * depth + 1)
                        counts["valid_ordered_real_mirror_pairs"] += 1
                        counts["empty_posting_list_occurrences"] += sum(
                            not posting for posting in direct.values())
                        signature = (histogram, family)
                        if signature in seen:
                            assert seen[signature] == rebuilt
                            counts["repeated_family_comparisons"] += 1
                        else:
                            seen[signature] = rebuilt
                            counts["distinct_families"] += 1
                        for query in queries:
                            labels = cover(nodes, query)
                            assert query_transcript(direct, labels) == query_transcript(rebuilt, labels)
                            responses, fetches = query_transcript(rebuilt, labels)
                            expected = tuple(sorted(handles[i] for i, pair
                                                    in enumerate(family)
                                                    if pair & query))
                            assert fetches == expected
                            assert len(fetches) == len(set(fetches))
                            assert all(handles[i] in fetches for i, a
                                       in enumerate(alpha) if a in query)
                            matched_atom_records = sum(histogram[a] for a in query)
                            assert sum(map(len, responses)) <= 2 * matched_atom_records
                            counts["query_transcripts"] += 1
                    assert bool(found) == (2 * max(histogram) <= record_count)

    depth, nodes = tree(3)
    alpha = (0, 1, 2)
    distinct_node_pointers = sum(sum(a in atoms for a in alpha)
                                 for atoms in nodes.values())
    merged_atomset_pointers = sum(sum(a in atoms for a in alpha)
                                  for atoms in set(nodes.values()))
    assert distinct_node_pointers == 9 and merged_atomset_pointers == 8
    alias_nodes = [node for node, atoms in nodes.items() if atoms == {2}]
    assert alias_nodes == [(1, 1), (2, 2)]
    assert cover(nodes, frozenset({2})) == ((1, 1),)

    for length in range(1, 13):
        capacity = length - length.bit_length()
        encoded_messages = set()
        for message_length in range(capacity + 1):
            for values in itertools.product("01", repeat=message_length):
                message = "".join(values)
                encoded = pad(message, length)
                assert len(encoded) == length and unpad(encoded) == message
                assert encoded not in encoded_messages
                encoded_messages.add(encoded)
                counts["padding_round_trips"] += 1
        try:
            pad("0" * (capacity + 1), length)
        except ValueError:
            pass
        else:
            raise AssertionError("oversize input accepted")
        for values in itertools.product("01", repeat=length):
            encoded = "".join(values)
            if encoded in encoded_messages:
                continue
            try:
                unpad(encoded)
            except ValueError:
                counts["malformed_padding_rejections"] += 1
            else:
                raise AssertionError("malformed padding accepted")
    return {
        "status": "PASS — finite structural checks only",
        "proposal_status": "PROPOSED — NOT APPLIED",
        "environment": {"python": platform.python_version(),
                        "implementation": platform.python_implementation(),
                        "system": platform.system()},
        "command": "python3 -B notes/research/D2/r1/verify_interface.py --output-dir notes/research/D2/r1",
        "limits": {"atoms_inclusive": [1, 4], "records_inclusive": [1, 4],
                   "padding_bit_lengths_inclusive": [1, 12]},
        "counts": counts,
        "A3_alias_example": {"histogram": [1, 1, 1],
                             "distinct_node_pointers": distinct_node_pointers,
                             "merged_atomset_pointers": merged_atomset_pointers,
                             "alias_nodes": alias_nodes,
                             "singleton_cover": [(1, 1)]},
        "scope": [
            "Logical map and ordered query/fetch reconstruction from public tree, H, F, and Q",
            "Fixed-width injective node labels; placeholder-only nodes omitted",
            "Same-family decomposition invariance and logical occurrence bounds",
            "Exact length-prefix padding injectivity, inversion, and rejection of invalid encodings",
            "No EMM implementation, encryption test, runtime benchmark, or cryptographic proof",
            "No test of real handle randomness, adaptive security, or posterior guarantees",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    result = check()
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "interface-verification.json").write_text(rendered)
    text = ("PROPOSED D2 r1 — NOT APPLIED\n"
            "PASS: exact finite structural checks; not a general or cryptographic proof.\n"
            + rendered)
    (args.output_dir / "interface-verification.txt").write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()

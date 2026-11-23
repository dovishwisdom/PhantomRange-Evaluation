"""Meaningful tests of the logical contract, not performance claims."""
import hashlib
import tempfile
import unittest
from pathlib import Path

from d4eval import logical as L


class LogicalContractTests(unittest.TestCase):
    def test_non_power_two_node_identity_and_maximal_cover(self):
        # For A=3, depth1/right and depth2/leaf2 have equal actual atom sets,
        # but distinct public labels. The maximal ancestor is used by Cover.
        index = L.build_index((0, 1, 2), (1, 2, 0), (b'a', b'b', b'c'), (0, 10, 20, 30))
        same_sets = [n for n in index.nodes if (n.start, n.stop) == (2, 3)]
        self.assertEqual(len(same_sets), 2)
        self.assertNotEqual(same_sets[0].label, same_sets[1].label)
        self.assertEqual(L.cover(index, (20, 29)), (same_sets[0],))
        self.assertEqual(len(index.nodes), 6)  # only placeholder leaf omitted
        real = L.build_index((0, 1, 2), None, (b'a', b'b', b'c'), (0, 10, 20, 30))
        self.assertEqual(real.pointer_count, 3 * 3)
        self.assertLessEqual(index.pointer_count, 3 * 5)

    def test_all_small_closed_queries_against_direct_predicates(self):
        bounds = (-10, 0, 5, 9, 12, 20)
        alpha = (0, 0, 1, 2, 3, 4)
        mirror = (1, 2, 0, 3, 4, 0)
        values = (-10, -1, 0, 8, 10, 19)
        handles = tuple(bytes([i]) for i in range(6))
        records = [L.encode_record(v, b'x') for v in values]
        store = dict(zip(handles, records))
        real = L.build_index(alpha, None, handles, bounds)
        phantom = L.build_index(alpha, mirror, handles, bounds)
        for lo in range(-12, 22):
            for hi in range(lo, 22):
                q = lo, hi
                atoms = set(L.aligned_atoms(bounds, q))
                r = L.query(real, q)
                p = L.query(phantom, q)
                expected_real = {h for h, a in zip(handles, alpha) if a in atoms}
                expected_pr = {h for h, a, m in zip(handles, alpha, mirror) if a in atoms or m in atoms}
                exact = tuple(sorted(h for h, v in zip(handles, values) if lo <= v <= hi))
                self.assertEqual(set(r['handles']), expected_real)
                self.assertEqual(set(p['handles']), expected_pr)
                self.assertEqual(L.filter_records(store, p['handles'], q), exact)
                self.assertLessEqual(p['posting_occurrences'], 2 * len(expected_real))
                self.assertLessEqual(len(p['handles']), min(len(handles), 2 * len(expected_real)))
                metrics = L.false_positive_metrics(values, alpha, handles, q, r['handles'], p['handles'])
                self.assertEqual(metrics['total_false_positives'], metrics['atom_alignment_false_positives'] + metrics['mirror_added_false_positives'])
                cover = L.cover(phantom, q)
                covered = [a for node in cover for a in range(node.start, node.stop)]
                self.assertEqual(covered, sorted(atoms))

    def test_empty_atoms_and_repeated_occurrences_are_not_repeat_fetches(self):
        # Query cover over atoms0..2 has two nodes, so a crossing mirror
        # creates repeated posting-list occurrences but only one fetched handle.
        alpha, mu = (0, 0, 2, 2), (2, 2, 0, 0)
        handles = (b'a', b'b', b'c', b'd')
        index = L.build_index(alpha, mu, handles, (0, 10, 20, 30, 40))
        self.assertEqual(L.query(index, (10, 19))['handles'], ())
        result = L.query(index, (0, 29))
        self.assertEqual(result['posting_occurrences'], 8)
        self.assertEqual(result['handles'], handles)
        self.assertTrue(any(not p for p in index.postings.values()))

    def test_reversible_bit_header_padding_and_invalid_tail(self):
        for raw in (b'', b'\x00', b'\x00\x00\xff', L.encode_record(-7, b'\x00')):
            size = L.minimum_padding_bytes([raw])
            padded = L.pad_record(raw, size)
            self.assertEqual(len(padded), size)
            self.assertEqual(L.unpad_record(padded), raw)
            with self.assertRaises(ValueError):
                L.unpad_record(padded[:-1] + bytes([padded[-1] | 1]))
        with self.assertRaises(ValueError):
            L.pad_record(b'x', 1)
        with self.assertRaises(ValueError):
            L.unpad_record(b'')

    def test_synthetic_reproducibility_and_public_only_queries(self):
        case = {'histogram': [2, 0, 2], 'boundaries': [-10, 0, 8, 20], 'payload_bytes': 4}
        one = L.generate_dataset(case, 100)
        two = L.generate_dataset(case, 100)
        other = L.generate_dataset(case, 101)
        self.assertEqual(one, two)
        self.assertEqual(one['histogram'], (2, 0, 2))
        self.assertNotEqual(one['metadata']['dataset_sha256'], other['metadata']['dataset_sha256'])
        q = L.generate_queries(one['boundaries'], 20, 700)
        self.assertEqual(q, L.generate_queries(other['boundaries'], 20, 700))
        self.assertTrue(all(-10 <= lo <= hi < 20 for lo, hi in q))
        for v, a, raw in zip(one['values'], one['alpha'], one['records']):
            self.assertEqual(L.atom_for_value(v, one['boundaries']), a)
            self.assertEqual(L.decode_record(raw)[0], v)

    def test_constructed_assignment_is_explicit_and_validated(self):
        config = {'histogram': [2, 2], 'alpha': [0, 0, 1, 1]}
        data = L.generate_dataset(config, 1)
        self.assertEqual(data['alpha'], (0, 0, 1, 1))
        self.assertTrue(data['metadata']['constructed_alpha'])
        self.assertIn('constructed', data['metadata']['prior_generation'])
        with self.assertRaises(ValueError):
            L.generate_dataset(dict(config, alpha=[0, 1, 1, 1]), 1)
        index = L.build_index((0, 1), (1, 0), (b'a', b'b'), (0, 1, 2))
        self.assertEqual(L.cover_labels(index, (0, 0)), tuple(n.label for n in L.cover(index, (0, 0))))

    def test_csv_strict_integer_ingestion_and_no_silent_truncation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'data.csv'
            raw = b'ignored,value\nfoo,0\nbar,9\nbaz,10\n'
            path.write_bytes(raw)
            config = {'source': 'csv', 'csv_path': str(path), 'value_column': 'value',
                      'max_records': 3, 'boundaries': [0, 10, 20]}
            data = L.generate_dataset(config, 2)
            self.assertEqual(data['histogram'], (2, 1))
            self.assertEqual(data['metadata']['input_sha256'], hashlib.sha256(raw).hexdigest())
            with self.assertRaisesRegex(ValueError, 'not truncated'):
                L.generate_dataset(dict(config, max_records=2), 2)
            with self.assertRaises(ValueError):
                L.generate_dataset(dict(config, boundaries=[0, 9, 10]), 2)
            path.write_text('value\n1.2\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'noninteger'):
                L.generate_dataset(config, 2)

    def test_handle_and_assignment_validation(self):
        handles = L.make_handles(20, 44)
        self.assertEqual(handles, L.make_handles(20, 44))
        self.assertEqual(len(set(handles)), 20)
        self.assertEqual(len(handles[0]), 17)  # lambda128 + ceil(log2N)=5
        with self.assertRaises(ValueError):
            L.build_index((0, 1), (1, 0), (b'a', b'a'), (0, 1, 2))
        with self.assertRaises(ValueError):
            L.build_index((0, 1), (0, 1), (b'a', b'b'), (0, 1, 2))
        with self.assertRaises(ValueError):
            L.make_handles(257, 1, width=1)
        with self.assertRaises(TypeError):
            L.generate_dataset({'histogram': [True, 1]}, 1)

    def test_serialization_deterministic_under_dictionary_order(self):
        left = {b'bb': (b'c', b'a'), b'aa': ()}
        right = {b'aa': (), b'bb': (b'a', b'c')}
        self.assertEqual(L.serialize_map(left), L.serialize_map(right))
        self.assertTrue(L.serialize_map(left).startswith(b'PRM1'))
        with self.assertRaises(ValueError):
            L.serialize_map({b'x': (b'a', b'a')})


if __name__ == '__main__':
    unittest.main()

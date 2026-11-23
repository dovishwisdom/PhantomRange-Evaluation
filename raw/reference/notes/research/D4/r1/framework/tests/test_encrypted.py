"""Functional/encoding checks, not cryptographic security experiments."""

import importlib.util
import struct
import unittest
from unittest.mock import patch

from d4eval.encrypted import (
    EncryptedEMM, EncryptedRecordStore, PostingToken, KEY_BYTES,
)


AVAILABLE = importlib.util.find_spec("cryptography") is not None


@unittest.skipUnless(AVAILABLE, "optional cryptography dependency unavailable")
class EncryptedTests(unittest.TestCase):
    def setUp(self):
        self.h0, self.h1, self.h2 = b"aa", b"bb", b"cc"
        self.mapping = {
            b"\x00\x00": (self.h0, self.h1, self.h2),
            b"\x01\x00": (self.h0, self.h2),
            b"\x01\x01": (),
        }

    def test_handle_output_empty_absent_and_repeated_tokens(self):
        emm = EncryptedEMM.setup(self.mapping, handle_width=2)
        for label, expected in self.mapping.items():
            token = emm.token(label)
            self.assertEqual(emm.search(token), expected)
            self.assertEqual(token, emm.token(label))
            self.assertEqual(emm.search(token), emm.search(token))
        self.assertEqual(emm.search(emm.token(b"\x02\x00")), ())

    def test_address_digest_collision_cannot_merge_distinct_labels(self):
        with patch("d4eval.encrypted._digest", return_value=b"\x00" * KEY_BYTES):
            emm = EncryptedEMM.setup(self.mapping, handle_width=2)
            self.assertEqual(len(emm.server.entries), len(self.mapping))
            for label, expected in self.mapping.items():
                self.assertEqual(emm.search(emm.token(label)), expected)

    def test_records_fixed_lengths_fetch_once_and_ciphertext_reuse(self):
        handles = (self.h2, self.h0, self.h1)
        clear = (b"a" * 32, b"b" * 32, b"c" * 32)
        store = EncryptedRecordStore.encrypt(handles, clear)
        self.assertEqual(store.handles, handles)
        self.assertEqual(set(map(len, store.ciphertexts.values())), {60})
        response = store.fetch((self.h2, self.h0, self.h2))
        self.assertEqual(tuple(h for h, _ in response), (self.h0, self.h2))
        for h, cipher in response:
            self.assertIs(cipher, store.ciphertexts[h])
            self.assertEqual(store.decrypt_ciphertext(cipher), clear[handles.index(h)])
        self.assertEqual(response, store.fetch((self.h0, self.h2)))
        self.assertEqual(tuple(store.decrypt(h) for h in handles), clear)

    def test_serialization_includes_all_framed_server_values(self):
        emm = EncryptedEMM.setup(self.mapping, handle_width=2)
        blob = emm.server.serialize()
        self.assertEqual(blob[:8], b"PRD4EMM1")
        self.assertEqual(struct.unpack(">IIQ", blob[8:24]), (2, 2, 3))
        # Each entry: u32 address size + 34-byte address + u64 cipher size
        # + 12-byte nonce + 8-byte count + 2p pointer bytes + 16-byte tag.
        expected = 24 + sum(4 + 34 + 8 + 36 + 2 * len(v)
                            for v in self.mapping.values())
        self.assertEqual(len(blob), expected)
        self.assertEqual(emm.server.metrics()["encrypted_index_serialized_bytes"], expected)
        for address, ciphertext in emm.server.entries.items():
            self.assertIn(address, blob)
            self.assertIn(ciphertext, blob)
        token = emm.token(b"\x00\x00")
        self.assertEqual(len(token.serialize()), 4 + 34 + 32)
        records = EncryptedRecordStore.encrypt((self.h0, self.h1), (b"a" * 9, b"b" * 9))
        self.assertEqual(len(records.serialize()), 28 + 2 * (2 + 8 + 37))
        self.assertEqual(records.metrics()["record_store_serialized_bytes"], len(records.serialize()))
        self.assertNotIn("client_key", records.metrics())

    def test_wrong_token_key_rejected_and_invalid_input_not_silently_repaired(self):
        emm = EncryptedEMM.setup(self.mapping, handle_width=2)
        token = emm.token(b"\x00\x00")
        from cryptography.exceptions import InvalidTag
        with self.assertRaises(InvalidTag):
            emm.search(PostingToken(token.address, bytes([token.posting_key[0] ^ 1])
                                    + token.posting_key[1:]))
        with self.assertRaises(ValueError):
            EncryptedEMM.setup({b"x": (b"bb", b"aa")}, handle_width=2)
        with self.assertRaises(ValueError):
            EncryptedEMM.setup({b"x": (b"aa", b"aa")}, handle_width=2)
        with self.assertRaises(ValueError):
            EncryptedRecordStore.encrypt((b"aa", b"aa"), (b"one", b"two"))
        with self.assertRaises(ValueError):
            EncryptedRecordStore.encrypt((b"aa", b"bb"), (b"one", b"four"))

    def test_paired_nonpower_two_pipeline_filters_original_predicate(self):
        from d4eval.logical import (build_index, cover_labels, query, encode_record,
                                    decode_record, pad_record, unpad_record)
        values = (1, 8, 12, 19, 21, 29)
        alpha, mirror = (0, 0, 1, 1, 2, 2), (1, 2, 0, 2, 0, 1)
        handles = tuple(i.to_bytes(2, "big") for i in range(6))
        padded = tuple(pad_record(encode_record(v), 32) for v in values)
        for chosen_mirror in (None, mirror):
            index = build_index(alpha, chosen_mirror, handles, (0, 10, 20, 30))
            emm = EncryptedEMM.setup(index.postings, handle_width=2)
            store = EncryptedRecordStore.encrypt(handles, padded)
            for q in ((8, 12), (21, 21), (-10, -1), (0, 29)):
                native = [emm.search(emm.token(label)) for label in cover_labels(index, q)]
                union = tuple(sorted({h for listing in native for h in listing}))
                self.assertEqual(union, query(index, q)["handles"])
                fetched = store.fetch(union)
                filtered = tuple(h for h, cipher in fetched
                                 if q[0] <= decode_record(unpad_record(
                                     store.decrypt_ciphertext(cipher)))[0] <= q[1])
                expected = tuple(h for h, value in zip(handles, values)
                                 if q[0] <= value <= q[1])
                self.assertEqual(filtered, expected)


if __name__ == "__main__":
    unittest.main()

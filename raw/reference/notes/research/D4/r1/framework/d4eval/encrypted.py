"""Optional encrypted-list backend for D4; not a production SSE library.

The public node label is deliberately present in every address. Posting lists
are AES-256-GCM ciphertexts and a search token releases only that list's key.
This conservative profile is compatible with D2's *full-map* re-encoding
contract; it makes no stronger EMM, label-hiding, or volume-hiding claim.
Actual cryptographic keys/nonces always come from the OS, not benchmark seeds.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import struct
from dataclasses import dataclass
from typing import Mapping, Sequence


KEY_BYTES = 32
NONCE_BYTES = 12
TAG_BYTES = 16
RECORD_AAD = b"PhantomRange-D4-record-v1"
POSTING_AAD = b"PhantomRange-D4-posting-v1"


class OptionalDependencyMissing(RuntimeError):
    """The encrypted tier was requested without its explicit dependency."""


def _aesgcm(key: bytes):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as error:
        raise OptionalDependencyMissing(
            "Encrypted measurements require cryptography; install the documented "
            "optional requirements. No plaintext fallback was used."
        ) from error
    return AESGCM(key)


def _u32(value: int) -> bytes:
    if not 0 <= value < 2**32:
        raise ValueError("serialization field exceeds the 32-bit format")
    return struct.pack(">I", value)


def _u64(value: int) -> bytes:
    if not 0 <= value < 2**64:
        raise ValueError("serialization field exceeds the 64-bit format")
    return struct.pack(">Q", value)


def _digest(key: bytes, domain: bytes, label: bytes) -> bytes:
    return hmac.new(key, domain + label, hashlib.sha256).digest()


def _encrypt(key: bytes, message: bytes, aad: bytes) -> bytes:
    # One fresh draw, no unbounded nonce-rejection loop. Standard randomized
    # AES-GCM security has the usual nonce-collision term; see compatibility note.
    nonce = secrets.token_bytes(NONCE_BYTES)
    return nonce + _aesgcm(key).encrypt(nonce, message, aad)


def _decrypt(key: bytes, ciphertext: bytes, aad: bytes) -> bytes:
    if len(ciphertext) < NONCE_BYTES + TAG_BYTES:
        raise ValueError("truncated AES-GCM ciphertext")
    return _aesgcm(key).decrypt(
        ciphertext[:NONCE_BYTES], ciphertext[NONCE_BYTES:], aad
    )


def _encode_posting(handles: Sequence[bytes], width: int) -> bytes:
    if any(not isinstance(h, bytes) or len(h) != width for h in handles):
        raise ValueError("posting handles must have the declared fixed width")
    if tuple(handles) != tuple(sorted(set(handles))):
        raise ValueError("posting handles must already be sorted and distinct")
    return _u64(len(handles)) + b"".join(handles)


def _decode_posting(encoded: bytes, width: int) -> tuple[bytes, ...]:
    if len(encoded) < 8:
        raise ValueError("truncated posting serialization")
    count = struct.unpack(">Q", encoded[:8])[0]
    if len(encoded) != 8 + count * width:
        raise ValueError("posting length does not match its count")
    handles = tuple(encoded[i:i + width] for i in range(8, len(encoded), width))
    if handles != tuple(sorted(set(handles))):
        raise ValueError("decoded posting is not canonical")
    return handles


@dataclass(frozen=True)
class PostingToken:
    address: bytes
    posting_key: bytes

    def serialize(self) -> bytes:
        """Public wire format, including the released per-list decryption key."""
        return _u32(len(self.address)) + self.address + self.posting_key


@dataclass
class EncryptedIndex:
    """Only the encrypted server index and its public encoding parameters."""

    entries: dict[bytes, bytes]
    handle_width: int
    label_width: int

    def search(self, token: PostingToken) -> tuple[bytes, ...]:
        if len(token.posting_key) != KEY_BYTES:
            raise ValueError("invalid posting-key length")
        if len(token.address) != KEY_BYTES + self.label_width:
            raise ValueError("invalid token-address length")
        ciphertext = self.entries.get(token.address)
        if ciphertext is None:
            return ()
        clear = _decrypt(token.posting_key, ciphertext, POSTING_AAD + token.address)
        return _decode_posting(clear, self.handle_width)

    def serialize(self) -> bytes:
        """An explicit file/wire encoding, not Python object/process memory."""
        fields = [b"PRD4EMM1", _u32(self.label_width), _u32(self.handle_width),
                  _u64(len(self.entries))]
        # Insertion order is the canonical node-label order used at setup.
        for address, ciphertext in self.entries.items():
            fields.extend((_u32(len(address)), address,
                           _u64(len(ciphertext)), ciphertext))
        return b"".join(fields)

    def metrics(self) -> dict[str, int | str]:
        return {
            "backend": "aes256gcm_encrypted_lists_public_labels_v1",
            "encrypted_entries": len(self.entries),
            "encrypted_posting_ciphertext_bytes": sum(map(len, self.entries.values())),
            "encrypted_address_bytes": sum(map(len, self.entries)),
            "encrypted_index_serialized_bytes": len(self.serialize()),
            "label_bytes": self.label_width,
            "handle_bytes": self.handle_width,
        }


@dataclass
class EMMClient:
    address_key: bytes
    posting_master_key: bytes
    label_width: int

    def token(self, label: bytes) -> PostingToken:
        if not isinstance(label, bytes) or len(label) != self.label_width:
            raise ValueError("label must have the declared fixed width")
        # Concatenating the public injective label gives exact collision
        # separation, even if the HMAC prefixes collide. No retry or abort.
        address = _digest(self.address_key, b"address\x00", label) + label
        key = _digest(self.posting_master_key, b"posting-key\x00", label)
        return PostingToken(address, key)


@dataclass
class EncryptedEMM:
    """Convenient in-process client/server wrapper; metrics expose no keys."""

    client: EMMClient
    server: EncryptedIndex

    @classmethod
    def setup(cls, mapping: Mapping[bytes, Sequence[bytes]], *,
              handle_width: int) -> "EncryptedEMM":
        if not mapping:
            raise ValueError("the public dyadic map must contain at least its root")
        if isinstance(handle_width, bool) or not isinstance(handle_width, int) or handle_width < 1:
            raise ValueError("positive integer handle_width required")
        labels = tuple(sorted(mapping))
        width = len(labels[0])
        if width < 1 or any(not isinstance(label, bytes) or len(label) != width
                            for label in labels):
            raise ValueError("all node labels must be nonempty fixed-width bytes")
        # Validate optional dependency before generating state.
        _aesgcm(b"\x00" * KEY_BYTES)
        client = EMMClient(secrets.token_bytes(KEY_BYTES),
                           secrets.token_bytes(KEY_BYTES), width)
        entries: dict[bytes, bytes] = {}
        for label in labels:
            token = client.token(label)
            clear = _encode_posting(mapping[label], handle_width)
            entries[token.address] = _encrypt(
                token.posting_key, clear, POSTING_AAD + token.address
            )
        return cls(client, EncryptedIndex(entries, handle_width, width))

    def token(self, label: bytes) -> PostingToken:
        return self.client.token(label)

    def search(self, token: PostingToken) -> tuple[bytes, ...]:
        return self.server.search(token)


@dataclass
class EncryptedRecordStore:
    """One ciphertext per handle; key belongs to the local client only."""

    handles: tuple[bytes, ...]
    ciphertexts: dict[bytes, bytes]
    client_key: bytes
    padded_bytes: int

    @classmethod
    def encrypt(cls, handles: Sequence[bytes],
                padded_records: Sequence[bytes]) -> "EncryptedRecordStore":
        handles, padded_records = tuple(handles), tuple(padded_records)
        if not handles or len(handles) != len(padded_records):
            raise ValueError("nonempty equal-length handle and record sequences required")
        width = len(handles[0])
        if width < 1 or len(set(handles)) != len(handles) or any(
                not isinstance(h, bytes) or len(h) != width for h in handles):
            raise ValueError("record handles must be distinct fixed-width bytes")
        length = len(padded_records[0])
        if length < 1 or any(not isinstance(record, bytes) or len(record) != length
                             for record in padded_records):
            raise ValueError("records must be padded to one nonempty byte length")
        _aesgcm(b"\x00" * KEY_BYTES)
        key = secrets.token_bytes(KEY_BYTES)
        ciphertexts = {h: _encrypt(key, record, RECORD_AAD)
                       for h, record in zip(handles, padded_records)}
        return cls(handles, ciphertexts, key, length)

    def fetch(self, handles: Sequence[bytes]) -> tuple[tuple[bytes, bytes], ...]:
        """Sort/deduplicate requests and reuse the exact stored bytes."""
        return tuple((h, self.ciphertexts[h]) for h in sorted(set(handles)))

    def decrypt(self, handle: bytes) -> bytes:
        return self.decrypt_ciphertext(self.ciphertexts[handle])

    def decrypt_ciphertext(self, ciphertext: bytes) -> bytes:
        padded = _decrypt(self.client_key, ciphertext, RECORD_AAD)
        if len(padded) != self.padded_bytes:
            raise ValueError("record plaintext does not have the public length")
        return padded

    def serialize(self) -> bytes:
        fields = [b"PRD4REC1", _u32(len(self.handles[0])),
                  _u64(self.padded_bytes), _u64(len(self.handles))]
        for handle in self.handles:
            ciphertext = self.ciphertexts[handle]
            fields.extend((handle, _u64(len(ciphertext)), ciphertext))
        return b"".join(fields)

    def metrics(self) -> dict[str, int | str]:
        return {
            "record_encryption": "AES-256-GCM_random96bitnonce_v1",
            "record_ciphertext_count": len(self.handles),
            "record_padded_bytes_each": self.padded_bytes,
            "record_ciphertext_bytes_each": self.padded_bytes + NONCE_BYTES + TAG_BYTES,
            "record_ciphertext_bytes_total": sum(map(len, self.ciphertexts.values())),
            "record_store_serialized_bytes": len(self.serialize()),
        }


def encrypt_record_store(handles: Sequence[bytes],
                         padded_records: Sequence[bytes]) -> EncryptedRecordStore:
    return EncryptedRecordStore.encrypt(handles, padded_records)

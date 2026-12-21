"""The key service: wraps and unwraps each patient's data key.

Stands in for AWS KMS. Here the master key is a local file, created on first use and never
committed; in production the master key never leaves KMS, which does the wrapping, checks
IAM on every call and logs it to CloudTrail. The interface is the same two calls either way.

Envelope encryption: each patient's details are encrypted with that patient's own random data
key (AES-256-GCM from the `cryptography` library: no home-made crypto), and only the wrapped
data key is stored. Losing or deleting a data key makes that patient's details unreadable.
"""
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from helios import config

_MASTER = config.STATE / "master-key.bin"


def _master():
    if not _MASTER.exists():
        config.STATE.mkdir(exist_ok=True)
        _MASTER.write_bytes(AESGCM.generate_key(bit_length=256))
    return AESGCM(_MASTER.read_bytes())


def new_data_key() -> bytes:
    return AESGCM.generate_key(bit_length=256)


def wrap(data_key: bytes) -> bytes:
    nonce = os.urandom(12)
    return nonce + _master().encrypt(nonce, data_key, b"helios-data-key")


def unwrap(wrapped: bytes) -> bytes:
    return _master().decrypt(wrapped[:12], wrapped[12:], b"helios-data-key")


def encrypt(data_key: bytes, plaintext: str, context: str) -> bytes:
    """context (patient, source, field) is bound in: a ciphertext moved to another row won't decrypt."""
    nonce = os.urandom(12)
    return nonce + AESGCM(data_key).encrypt(nonce, plaintext.encode(), context.encode())


def decrypt(data_key: bytes, blob: bytes, context: str) -> str:
    return AESGCM(data_key).decrypt(blob[:12], blob[12:], context.encode()).decode()

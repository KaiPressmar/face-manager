"""Ed25519 signatures that bind a release asset name to its SHA-256 digest.

The release workflow signs ``face-manager-update-v1``, the asset name, and the
installer digest. Binding the name prevents a validly signed older installer
from being offered under a newer release's file name.
"""

from __future__ import annotations

import base64
import binascii
import re

# Base64-encoded raw 32-byte Ed25519 public keys. Several keys allow rotation:
# a release is accepted if any listed key signed it. While this is empty,
# updates are verified by their published SHA-256 checksums only.
UPDATE_SIGNING_PUBLIC_KEYS: tuple[str, ...] = ("YymslLP9DOdaJpqqo6NRCYgeKbxhOJUFiodDWwaBVuQ=",)

SIGNATURE_SUFFIX = ".sig"
_CONTEXT = b"face-manager-update-v1\n"
_SHA256 = re.compile(r"[0-9a-f]{64}", re.ASCII)
_KEY_BYTES = 32
_SIGNATURE_BYTES = 64


def signing_required(public_keys: tuple[str, ...] | None = None) -> bool:
    keys = UPDATE_SIGNING_PUBLIC_KEYS if public_keys is None else public_keys
    return bool(keys)


def signed_message(asset_name: str, sha256: str) -> bytes:
    if not asset_name or any(character in asset_name for character in "\r\n/\\"):
        raise ValueError("Invalid release asset name.")
    if not _SHA256.fullmatch(sha256):
        raise ValueError("The SHA-256 digest must be 64 lowercase hexadecimal characters.")
    return _CONTEXT + asset_name.encode("utf-8") + b"\n" + sha256.encode("ascii") + b"\n"


def _decode(value: str, length: int, label: str) -> bytes:
    try:
        raw = base64.b64decode(value.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"The {label} is not valid base64.") from exc
    if len(raw) != length:
        raise ValueError(f"The {label} must be {length} bytes.")
    return raw


def _encode(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


# cryptography is imported on use so the release workflow can read the key
# list before it installs the signing dependencies.
def generate_private_key() -> str:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

    key = Ed25519PrivateKey.generate()
    return _encode(key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption()))


def _private_key(private_key: str):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    return Ed25519PrivateKey.from_private_bytes(_decode(private_key, _KEY_BYTES, "private key"))


def public_key_for(private_key: str) -> str:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    public = _private_key(private_key).public_key()
    return _encode(public.public_bytes(Encoding.Raw, PublicFormat.Raw))


def sign_update(private_key: str, asset_name: str, sha256: str) -> str:
    return _encode(_private_key(private_key).sign(signed_message(asset_name, sha256)))


def verify_update_signature(
    asset_name: str, sha256: str, signature: str, public_keys: tuple[str, ...] | None = None
) -> bool:
    """Return whether any trusted key signed exactly this asset and digest."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    keys = UPDATE_SIGNING_PUBLIC_KEYS if public_keys is None else public_keys
    try:
        message = signed_message(asset_name, sha256)
        raw_signature = _decode(signature, _SIGNATURE_BYTES, "signature")
    except ValueError:
        return False
    for encoded_key in keys:
        try:
            Ed25519PublicKey.from_public_bytes(
                _decode(encoded_key, _KEY_BYTES, "public key")
            ).verify(raw_signature, message)
        except (InvalidSignature, ValueError):
            continue
        return True
    return False

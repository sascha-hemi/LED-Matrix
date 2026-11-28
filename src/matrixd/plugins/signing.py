"""Prüfung von minisign-Signaturen (Ed25519) für den Plugin-Index."""

from __future__ import annotations

import base64
import hashlib

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


class SignatureError(Exception):
    """Signatur fehlt, ist beschädigt oder passt nicht."""


def verify_minisign(data: bytes, signature_text: str, public_key_b64: str) -> str:
    """Prüft ``data`` gegen eine ``.minisig``-Datei. Liefert den vertrauenswürdigen Kommentar."""
    try:
        key_raw = base64.b64decode(public_key_b64.strip().splitlines()[-1])
        lines = [line for line in signature_text.strip().splitlines() if line.strip()]
        signature_raw = base64.b64decode(lines[1])
        trusted_comment = lines[2].split(":", 1)[1].strip()
        global_signature = base64.b64decode(lines[3])
    except (IndexError, ValueError) as exc:
        raise SignatureError("Signatur oder Schlüssel hat ein ungültiges Format") from exc

    if len(key_raw) != 42 or key_raw[:2] != b"Ed":
        raise SignatureError("Öffentlicher Schlüssel ist kein minisign-Ed25519-Schlüssel")
    if len(signature_raw) != 74 or len(global_signature) != 64:
        raise SignatureError("Signatur hat die falsche Länge")
    algorithm, key_id, signature = signature_raw[:2], signature_raw[2:10], signature_raw[10:]
    if key_id != key_raw[2:10]:
        raise SignatureError("Signatur stammt von einem anderen Schlüssel")
    if algorithm == b"ED":
        message = hashlib.blake2b(data, digest_size=64).digest()
    elif algorithm == b"Ed":
        message = data
    else:
        raise SignatureError("Unbekannter Signaturalgorithmus")

    key = Ed25519PublicKey.from_public_bytes(key_raw[10:])
    try:
        key.verify(signature, message)
        key.verify(global_signature, signature + trusted_comment.encode("utf-8"))
    except InvalidSignature as exc:
        raise SignatureError("Signatur ist ungültig") from exc
    return trusted_comment

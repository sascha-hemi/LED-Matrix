"""minisign-kompatible Signaturen (Ed25519) für Plugin-Index und Release-Liste: prüfen und erzeugen."""

from __future__ import annotations

import base64
import hashlib
import os
from typing import TYPE_CHECKING

# cryptography wird erst beim Prüfen oder Signieren geladen: der Simulator im Browser kommt ohne aus.
if TYPE_CHECKING:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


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

    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    key = Ed25519PublicKey.from_public_bytes(key_raw[10:])
    try:
        key.verify(signature, message)
        key.verify(global_signature, signature + trusted_comment.encode("utf-8"))
    except InvalidSignature as exc:
        raise SignatureError("Signatur ist ungültig") from exc
    return trusted_comment


# --- Signieren ---------------------------------------------------------------------
#
# Der geheime Schlüssel ist ein eigenes, einfaches Format: base64(Schlüssel-ID (8 Byte) + Ed25519-Seed (32 Byte)).
# Öffentlicher Schlüssel und Signaturen sind minisign-kompatibel und lassen sich auch mit ``minisign -V`` prüfen.


def _load_secret(secret_b64: str) -> tuple[bytes, Ed25519PrivateKey]:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    try:
        raw = base64.b64decode(secret_b64.strip(), validate=True)
    except ValueError as exc:
        raise SignatureError("Geheimer Schlüssel hat ein ungültiges Format") from exc
    if len(raw) != 40:
        raise SignatureError("Geheimer Schlüssel hat die falsche Länge")
    return raw[:8], Ed25519PrivateKey.from_private_bytes(raw[8:])


def generate_key() -> tuple[str, str]:
    """Erzeugt ein Schlüsselpaar. Liefert ``(geheim, öffentlich)`` als base64-Zeilen."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key_id = os.urandom(8)
    private = Ed25519PrivateKey.generate()
    seed = private.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    secret = base64.b64encode(key_id + seed).decode()
    return secret, public_key(secret)


def public_key(secret_b64: str) -> str:
    """Öffentlicher minisign-Schlüssel zu einem geheimen Schlüssel."""
    from cryptography.hazmat.primitives import serialization

    key_id, private = _load_secret(secret_b64)
    raw = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(b"Ed" + key_id + raw).decode()


def sign_minisign(data: bytes, secret_b64: str, trusted_comment: str = "") -> str:
    """Erzeugt den Inhalt einer ``.minisig``-Datei (vorab gehashte Variante)."""
    if "\n" in trusted_comment or "\r" in trusted_comment:
        raise SignatureError("Der Kommentar darf keine Zeilenumbrüche enthalten")
    key_id, private = _load_secret(secret_b64)
    signature = private.sign(hashlib.blake2b(data, digest_size=64).digest())
    global_signature = private.sign(signature + trusted_comment.encode("utf-8"))
    return "\n".join(
        [
            "untrusted comment: signiert mit pixelwand",
            base64.b64encode(b"ED" + key_id + signature).decode(),
            f"trusted comment: {trusted_comment}",
            base64.b64encode(global_signature).decode(),
            "",
        ]
    )

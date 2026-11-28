"""PKI-Hilfen: Schlüssel und CSR auf dem Gerät erzeugen, einfache eigene CA betreiben."""

from __future__ import annotations

import ipaddress
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

PrivateKey = ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey


class PkiError(Exception):
    """PKI-Vorgang fehlgeschlagen."""


def _write_private(path: Path, data: bytes) -> None:
    """Schreibt eine Datei, die nur der Besitzer lesen darf."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)


def _generate_key(key_type: str) -> PrivateKey:
    if key_type == "ec":
        return ec.generate_private_key(ec.SECP256R1())
    if key_type == "rsa":
        return rsa.generate_private_key(public_exponent=65537, key_size=3072)
    raise PkiError(f"Unbekannter Schlüsseltyp: {key_type} (ec oder rsa)")


def _key_pem(key: PrivateKey, password: str | None) -> bytes:
    encryption: serialization.KeySerializationEncryption = (
        serialization.BestAvailableEncryption(password.encode()) if password else serialization.NoEncryption()
    )
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption)


def _load_key(path: Path, password: str | None) -> PrivateKey:
    key = serialization.load_pem_private_key(path.read_bytes(), password.encode() if password else None)
    if not isinstance(key, (ec.EllipticCurvePrivateKey, rsa.RSAPrivateKey)):
        raise PkiError("Nur EC- und RSA-Schlüssel werden unterstützt")
    return key


def _name(common_name: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def create_key_and_csr(
    directory: Path, common_name: str, key_type: str = "ec", password: str | None = None, name: str = "client"
) -> tuple[Path, Path]:
    """Erzeugt ``<name>.key`` (0600) und ``<name>.csr``. Der Schlüssel verlässt das Gerät nicht."""
    key_path, csr_path = directory / f"{name}.key", directory / f"{name}.csr"
    if key_path.exists():
        raise PkiError(f"{key_path} existiert bereits. Zum Erneuern zuerst sichern und löschen.")
    key = _generate_key(key_type)
    csr = x509.CertificateSigningRequestBuilder().subject_name(_name(common_name)).sign(key, hashes.SHA256())
    _write_private(key_path, _key_pem(key, password))
    csr_path.write_bytes(csr.public_bytes(serialization.Encoding.PEM))
    return key_path, csr_path


def create_ca(
    directory: Path, common_name: str = "Pixelwand CA", days: int = 3650, password: str | None = None
) -> Path:
    """Legt eine eigene CA an: ``ca.key`` (0600) und ``ca.crt``."""
    key_path, cert_path = directory / "ca.key", directory / "ca.crt"
    if key_path.exists():
        raise PkiError(f"{key_path} existiert bereits")
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(_name(common_name))
        .issuer_name(_name(common_name))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_cert_sign=True,
                crl_sign=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    _write_private(key_path, _key_pem(key, password))
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return cert_path


def sign_csr(
    csr_path: Path,
    ca_dir: Path,
    out_path: Path,
    days: int = 365,
    server: bool = False,
    san: list[str] | None = None,
    ca_password: str | None = None,
) -> Path:
    """Signiert eine CSR mit der CA. ``server=True`` erzeugt ein Broker-Zertifikat mit den SANs aus ``san``."""
    try:
        ca_cert = x509.load_pem_x509_certificate((ca_dir / "ca.crt").read_bytes())
        ca_key = _load_key(ca_dir / "ca.key", ca_password)
        csr = x509.load_pem_x509_csr(csr_path.read_bytes())
    except (OSError, ValueError, TypeError) as exc:
        raise PkiError(f"CA oder CSR lässt sich nicht lesen: {exc}") from exc
    if not csr.is_signature_valid:
        raise PkiError("Die Signatur der CSR ist ungültig")
    if server and not san:
        raise PkiError("Server-Zertifikate brauchen mindestens einen SAN (Hostname oder IP)")
    now = datetime.now(UTC)
    usage = ExtendedKeyUsageOID.SERVER_AUTH if server else ExtendedKeyUsageOID.CLIENT_AUTH
    builder = (
        x509.CertificateBuilder()
        .subject_name(csr.subject)
        .issuer_name(ca_cert.subject)
        .public_key(csr.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_cert.public_key()), critical=False)  # type: ignore[arg-type]
    )
    if san:
        names: list[x509.GeneralName] = []
        for entry in san:
            try:
                names.append(x509.IPAddress(ipaddress.ip_address(entry)))
            except ValueError:
                names.append(x509.DNSName(entry))
        builder = builder.add_extension(x509.SubjectAlternativeName(names), critical=False)
    certificate = builder.sign(ca_key, hashes.SHA256())
    out_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return out_path

"""TLS-Kontexte und Zertifikatsauskunft."""

from __future__ import annotations

import ssl
from datetime import datetime
from pathlib import Path

from cryptography import x509

from pixelwand.config.models import MqttTls


def build_mqtt_ssl_context(tls: MqttTls) -> ssl.SSLContext:
    """Client-Kontext für MQTT: prüft Serverzertifikat und Hostname, weist sich per Client-Zertifikat aus."""
    context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=str(tls.ca_file))
    context.minimum_version = ssl.TLSVersion.TLSv1_3 if tls.min_version == "TLSv1.3" else ssl.TLSVersion.TLSv1_2
    context.check_hostname = tls.verify_hostname
    context.verify_mode = ssl.CERT_REQUIRED
    if tls.cert_file is not None and tls.key_file is not None:
        context.load_cert_chain(str(tls.cert_file), str(tls.key_file), password=tls.key_password)
    return context


def build_client_ssl_context(ca_file: Path | None, verify: bool = True) -> ssl.SSLContext | bool:
    """Kontext für HTTPS/WSS-Verbindungen (Home Assistant). ``False`` schaltet die Prüfung ab."""
    if not verify:
        return False
    return ssl.create_default_context(cafile=str(ca_file) if ca_file else None)


def certificate_expiry(cert_file: Path) -> datetime | None:
    """Ablaufzeitpunkt (UTC) eines PEM-Zertifikats, ``None`` wenn es sich nicht lesen lässt."""
    try:
        certificate = x509.load_pem_x509_certificate(cert_file.read_bytes())
    except (OSError, ValueError):
        return None
    return certificate.not_valid_after_utc


def certificate_subject(cert_file: Path) -> str | None:
    try:
        certificate = x509.load_pem_x509_certificate(cert_file.read_bytes())
    except (OSError, ValueError):
        return None
    names = certificate.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
    return str(names[0].value) if names else None

# SPDX-License-Identifier: GPL-3.0-or-later
"""Everything Mosquitto needs for an encrypted connection and a login of its own for each tablet.

Only text and files to copy: this integration never touches a broker or a container by itself.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from .pairing import fingerprint_text

DAYS = 3650
_ROUNDS = 101

CONFIGURATION = """\
listener 8883
certfile /mosquitto/config/tls/server.crt
keyfile /mosquitto/config/tls/server.key
allow_anonymous false
password_file /mosquitto/config/passwd
acl_file /mosquitto/config/acl"""

COMPOSE = """\
    ports:
      - "8883:8883\""""

APP_OPTIONS = """\
certfile: server.crt
keyfile: server.key"""


@dataclass(frozen=True)
class Certificate:
    """A certificate and its key, both as PEM."""

    certificate: str
    key: str


def fingerprint(made: Certificate) -> str:
    """Return how a tablet or a broker shows this certificate."""
    return fingerprint_text(x509.load_pem_x509_certificate(made.certificate.encode()).fingerprint(hashes.SHA256()))


def make_certificate(host: str, now: datetime) -> Certificate:
    """Make a certificate for a broker at this address. The tablet accepts it by its fingerprint."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host[:64])])
    try:
        address: x509.GeneralName = x509.IPAddress(ipaddress.ip_address(host))
    except ValueError:
        address = x509.DNSName(host)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=DAYS))
        .add_extension(x509.SubjectAlternativeName([address]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    return Certificate(
        certificate.public_bytes(serialization.Encoding.PEM).decode(),
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode(),
    )


def password_line(user: str, password: str, salt: bytes | None = None) -> str:
    """Return the line for the password file, hashed as `mosquitto_passwd` does it."""
    salt = salt or secrets.token_bytes(12)
    digest = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, _ROUNDS)
    return f"{user}:$7${_ROUNDS}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def access_lines(user: str, topic: str, node: str) -> str:
    """Return what this tablet may read and write: only what is its own."""
    return "\n".join(
        (
            f"user {user}",
            f"topic readwrite {topic}/#",
            f"topic write homeassistant/+/{node}/#",
            "topic read homeassistant/status",
        )
    )


def new_password() -> str:
    """Return a password nobody has to remember."""
    return secrets.token_urlsafe(24)

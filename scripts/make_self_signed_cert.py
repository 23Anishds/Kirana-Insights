#!/usr/bin/env python3
"""Create a self-signed HTTPS certificate for LAN testing.

Browsers only allow camera access on secure origins, so opening the scan page
over plain http://<lan-ip> blocks getUserMedia. This script creates a cert
covering this PC's LAN IP so you can run Uvicorn with TLS.

A self-signed cert shows a one-time "Not private" warning on the phone; choose
Advanced -> Proceed and the camera will work. For a warning-free setup use
mkcert instead (scripts/make_certs.ps1).

Usage:
    python scripts/make_self_signed_cert.py
    python scripts/make_self_signed_cert.py --ip 192.168.1.50 --days 825
"""
import argparse
import datetime
import ipaddress
import os
import socket
import sys

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
except ImportError:
    print("Missing dependency: pip install cryptography")
    sys.exit(1)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CERT_DIR = os.path.join(ROOT, "certs")


def primary_lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def local_ipv4_addresses(extra: list[str]) -> list[str]:
    addresses = {"127.0.0.1", "localhost", primary_lan_ip(), *extra}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addresses.add(info[4][0])
    except OSError:
        pass

    result = []
    for value in addresses:
        if value == "localhost":
            result.append(value)
            continue
        try:
            result.append(str(ipaddress.ip_address(value)))
        except ValueError:
            continue
    return sorted(set(result))


def build_certificate(ips: list[str], days: int):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    subject = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "Kirana Insight local dev"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Kirana Insight"),
    ])

    alt_names = []
    for value in ips:
        if value == "localhost":
            alt_names.append(x509.DNSName("localhost"))
        else:
            alt_names.append(x509.IPAddress(ipaddress.ip_address(value)))

    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=days))
        .add_extension(x509.SubjectAlternativeName(alt_names), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_encipherment=True,
                key_cert_sign=False,
                crl_sign=False,
                content_commitment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(key, hashes.SHA256())
    )
    return key, cert


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a self-signed LAN certificate.")
    parser.add_argument("--ip", action="append", default=[], help="Extra IP address to include")
    parser.add_argument("--days", type=int, default=825, help="Certificate lifetime in days")
    args = parser.parse_args()

    ips = local_ipv4_addresses(args.ip)
    key, cert = build_certificate(ips, args.days)

    os.makedirs(CERT_DIR, exist_ok=True)
    key_path = os.path.join(CERT_DIR, "key.pem")
    cert_path = os.path.join(CERT_DIR, "cert.pem")

    with open(key_path, "wb") as fh:
        fh.write(
            key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.TraditionalOpenSSL,
                encryption_algorithm=serialization.NoEncryption(),
            )
        )
    with open(cert_path, "wb") as fh:
        fh.write(cert.public_bytes(serialization.Encoding.PEM))

    print(f"Wrote {key_path}")
    print(f"Wrote {cert_path}")
    print("Certificate covers: " + ", ".join(ips))
    print()
    print("Start HTTPS with:")
    print("  python -m uvicorn app:app --host 0.0.0.0 --port 8443 "
          "--ssl-keyfile certs/key.pem --ssl-certfile certs/cert.pem")


if __name__ == "__main__":
    main()

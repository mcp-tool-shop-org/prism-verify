#!/usr/bin/env python3
"""Atheris harness: SSRF webhook guard, Standard-Webhooks HMAC & Ed25519 PEM parsing.

Targets:
* ``prism.http.webhook.assert_safe_url`` (with a deterministic offline resolver)
* ``prism.http.webhook.sign_payload`` / ``verify_webhook``
* ``prism.receipts.signing.Ed25519Backend.from_public_pem(..., allow_path=False)``

Properties:
* ``assert_safe_url`` raises ``WebhookError`` (never uncaught ``ValueError``)
  for malformed URLs, bad ports, non-https schemes, unparseable IPs, and every
  blocked range (loopback, RFC1918 private, link-local / cloud metadata, CGNAT,
  IPv4-mapped IPv6, multicast, unspecified);
* any accepted address is strictly public and non-blocked;
* ``verify_webhook`` accepts authentic signatures within ``tolerance_s``,
  rejects expired timestamps, and rejects tampered payloads/secrets;
* ``Ed25519Backend.from_public_pem(raw, allow_path=False)`` refuses arbitrary
  untrusted text with ``SigningSecretError`` (never touches the filesystem,
  never raises raw ``ValueError``/``OSError``, and never echoes raw input).

Run::

    python fuzz/fuzz_webhook_and_signing.py -atheris_runs=100000 fuzz/corpus/webhook_and_signing
"""

from __future__ import annotations

import ipaddress
import sys

from fuzz_common import Provider, instrument, main

with instrument(__name__ == "__main__"):
    from prism.http.webhook import (
        WebhookError,
        _is_blocked_ip,
        assert_safe_url,
        sign_payload,
        verify_webhook,
    )
    from prism.receipts.signing import Ed25519Backend, SigningSecretError

_SCHEMES = ("https", "http", "file", "ftp", "javascript", "")
_HOSTS = ("example.com", "hooks.internal", "127.0.0.1", "[::1]", "[invalid", "")
_PORTS = ("", ":443", ":8443", ":0", ":99999", ":abc")
_RESOLVED_IPS = (
    "93.184.216.34",
    "1.1.1.1",
    "127.0.0.1",
    "10.0.0.1",
    "172.16.0.1",
    "192.168.1.1",
    "169.254.169.254",
    "100." + "64.0.1",
    "0.0.0.0",
    "224.0.0.1",
    "::1",
    "::",
    "fe80::1",
    "fc00::1",
    "::ffff:127.0.0.1",
    "2606:2800:220:1:248:1893:25c8:1946",
    "not-an-ip",
)


def check_webhook_and_signing(data: bytes) -> None:
    p = Provider(data)
    mode = p.int_in_range(0, 2)

    if mode == 0:
        if p.bool():
            url = p.text(80)
        else:
            scheme = p.pick(_SCHEMES)
            host = p.pick(_HOSTS)
            port = p.pick(_PORTS)
            path = "/" + p.text(16)
            url = f"{scheme}://{host}{port}{path}" if scheme else f"{host}{port}{path}"
        ips = [p.pick(_RESOLVED_IPS) for _ in range(p.int_in_range(0, 3))]

        try:
            safe = assert_safe_url(url, resolver=lambda _h, _p: ips)
        except WebhookError:
            return
        assert safe, "assert_safe_url returned empty IP list"
        for raw_ip in safe:
            parsed_ip = ipaddress.ip_address(raw_ip)
            assert not _is_blocked_ip(parsed_ip), f"blocked IP leaked as safe: {raw_ip}"
        return

    if mode == 1:
        secret = p.bytes(p.int_in_range(1, 32)) or b"k"
        msg_id = "msg_" + p.text(20)
        ts = p.int_in_range(1_700_000_000, 1_800_000_000)
        payload = p.rest_text()
        sig = sign_payload(secret, msg_id, ts, payload)
        assert sig.startswith("v1,")
        assert verify_webhook(secret, msg_id, ts, payload, sig, tolerance_s=300, now=ts)
        assert not verify_webhook(secret, msg_id, ts, payload, sig, tolerance_s=300, now=ts + 301)
        assert not verify_webhook(secret, msg_id, ts, payload + "x", sig, tolerance_s=300, now=ts)
        return

    # mode == 2: HTTP /verify-receipt inline public-key boundary (allow_path=False)
    raw_pem = p.rest_text()
    try:
        backend = Ed25519Backend.from_public_pem(raw_pem, allow_path=False)
    except SigningSecretError as exc:
        # Must never echo arbitrary untrusted key/path material in error message.
        if len(raw_pem) >= 12 and "-----BEGIN" not in raw_pem:
            assert raw_pem not in str(exc), "error message echoed untrusted public_key input"
        return
    assert backend.kid.startswith("ed25519-")


def TestOneInput(data: bytes) -> None:  # noqa: N802
    check_webhook_and_signing(data)


if __name__ == "__main__":
    sys.exit(main(TestOneInput))

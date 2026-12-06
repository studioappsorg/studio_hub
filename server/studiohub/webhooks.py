"""The `webhook.post` step: POST JSON to a web address, signed (design §6.4).

Automations are set up by account admins, and on hosted many accounts share one server, so
the address is never trusted:

- it must be a public address: names are looked up and every address they give is checked, so
  nothing reaches the server itself, the apps' internal network, or the cloud's metadata;
- the connection goes to the address that was checked, never looked up again (no DNS rebinding);
- on hosted it must be HTTPS. Redirects aren't followed.

Signing: `X-Studio-Signature: sha256=<hex>`, the HMAC-SHA256 of `<timestamp>.<body>` with the
step's secret, and `X-Studio-Timestamp`. `X-Studio-Delivery` is the step's idempotency key, so
the receiver can ignore a repeat.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import ipaddress
import socket
import ssl
import time
from collections.abc import Callable
from urllib.parse import urlsplit

TIMEOUT = 10
MAX_REPLY = 64 * 1024

Poster = Callable[[str, bytes, dict[str, str]], tuple[int, bytes]]


class WebhookError(Exception):
    """The address can't be used. Not worth retrying."""


def check_url(url: str, *, hosted: bool) -> tuple[str, str, int, str]:
    """(scheme, host, port, path and query) of an address the step may post to."""
    if len(url) > 2000 or any(c in url for c in "\r\n\t "):
        raise WebhookError("That isn't a web address")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise WebhookError("The address must start with https://")
    if hosted and parts.scheme != "https":
        raise WebhookError("The address must start with https://")
    if parts.username or parts.password:
        raise WebhookError("Put credentials in the body or a secret, not the address")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise WebhookError("That port isn't a number") from exc
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    return parts.scheme, parts.hostname, port, path


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def private_literal(host: str) -> bool:
    """Whether `host` is written as an IP address that isn't on the internet (10.0.0.1, ::1).
    Names are only checked when the step runs, when they're looked up."""
    try:
        return not _public(host.strip("[]"))
    except ValueError:
        return host.lower() == "localhost" or host.lower().endswith(".localhost")


def resolve(host: str, port: int) -> str:
    """A public address for `host`. Refuses the lot if any address it gives is private."""
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise ConnectionError(f"Couldn't find {host}") from exc
    addresses = [str(info[4][0]) for info in found]
    if not addresses:
        raise ConnectionError(f"Couldn't find {host}")
    if not all(_public(a) for a in addresses):
        raise WebhookError("That address is on a private network; automations can only post to the internet")
    return addresses[0]


class _Pinned(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, address: str) -> None:
        super().__init__(host, port, timeout=TIMEOUT)
        self._address = address

    def connect(self) -> None:
        self.sock = socket.create_connection((self._address, self.port), TIMEOUT)


class _PinnedTLS(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, address: str) -> None:
        super().__init__(host, port, timeout=TIMEOUT, context=ssl.create_default_context())
        self._address = address
        self._tls = ssl.create_default_context()

    def connect(self) -> None:
        raw = socket.create_connection((self._address, self.port), TIMEOUT)
        self.sock = self._tls.wrap_socket(raw, server_hostname=self.host)


def poster(hosted: bool) -> Poster:
    def post(url: str, body: bytes, headers: dict[str, str]) -> tuple[int, bytes]:
        scheme, host, port, path = check_url(url, hosted=hosted)
        address = resolve(host, port)
        conn: http.client.HTTPConnection = (
            _PinnedTLS(host, port, address) if scheme == "https" else _Pinned(host, port, address)
        )
        try:
            conn.request("POST", path, body=body, headers=headers)
            reply = conn.getresponse()
            return int(reply.status), reply.read(MAX_REPLY)
        finally:
            conn.close()

    return post


def signed_headers(secret: str, body: bytes, delivery: str, moment: float | None = None) -> dict[str, str]:
    stamp = str(int(moment if moment is not None else time.time()))
    digest = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return {
        "Content-Type": "application/json",
        "User-Agent": "StudioHub-Automations",
        "X-Studio-Timestamp": stamp,
        "X-Studio-Signature": f"sha256={digest}",
        "X-Studio-Delivery": delivery,
    }

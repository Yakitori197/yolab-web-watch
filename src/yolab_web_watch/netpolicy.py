"""Which addresses the fetcher may connect to.

A config file must not be usable to probe an internal network, so every URL
(including each redirect hop and robots.txt) is checked here: the host is
resolved and *every* returned address must be public. Loopback can be opened
explicitly for demos and tests; private, link-local and other special ranges
cannot be opened at all.

Known limit: the check and the connection resolve DNS separately, so a hostile
DNS server could answer differently the second time (DNS rebinding). See
SECURITY.md.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str, int], Awaitable[list[str]]]

# Ranges ipaddress does not flag (or flags inconsistently across versions).
_EXTRA_BLOCKED = [
    ipaddress.ip_network("100.64.0.0/10"),  # carrier-grade NAT
    ipaddress.ip_network("192.0.0.0/24"),  # IETF protocol assignments
    ipaddress.ip_network("198.18.0.0/15"),  # benchmarking
    ipaddress.ip_network("64:ff9b::/96"),  # NAT64 (may embed a private IPv4)
    ipaddress.ip_network("64:ff9b:1::/48"),
    ipaddress.ip_network("2002::/16"),  # 6to4 (may embed a private IPv4)
]


class BlockedAddressError(Exception):
    """The URL points at an address the policy does not allow."""


async def system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def classify(address: IPAddress) -> str | None:
    """Return why an address is blocked, ``"loopback"``, or ``None`` if public."""
    if isinstance(address, ipaddress.IPv6Address):
        mapped = address.ipv4_mapped
        if mapped is not None:
            return classify(mapped)
        if address.is_site_local:
            return "site-local"
    if address.is_loopback:
        return "loopback"
    if address.is_unspecified:
        return "unspecified"
    if address.is_link_local:
        return "link-local"
    if address.is_multicast:
        return "multicast"
    if address.is_private:
        return "private"
    if address.is_reserved:
        return "reserved"
    for network in _EXTRA_BLOCKED:
        if address.version == network.version and address in network:
            return "special-purpose"
    return None


class NetworkPolicy:
    def __init__(self, *, allow_loopback: bool = False, resolver: Resolver | None = None):
        self.allow_loopback = allow_loopback
        self._resolver = resolver or system_resolver

    async def check(self, url: str) -> None:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise BlockedAddressError(f"scheme {parts.scheme!r} is not allowed")
        if parts.username or parts.password:
            raise BlockedAddressError("URLs with credentials are not allowed")
        host = parts.hostname
        if not host:
            raise BlockedAddressError("URL has no host")
        try:
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError as exc:
            raise BlockedAddressError(f"invalid port in {url!r}") from exc

        addresses: list[IPAddress]
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            addresses = []
        if not addresses:
            try:
                resolved = await self._resolver(host, port)
            except OSError as exc:
                raise BlockedAddressError(f"cannot resolve {host!r}: {exc}") from exc
            if not resolved:
                raise BlockedAddressError(f"{host!r} did not resolve to any address")
            addresses = [ipaddress.ip_address(a.split("%", 1)[0]) for a in resolved]

        for address in addresses:
            reason = classify(address)
            if reason is None:
                continue
            if reason == "loopback" and self.allow_loopback:
                continue
            raise BlockedAddressError(
                f"{host} resolves to {address} ({reason}); "
                "internal addresses are blocked"
                + ("" if reason != "loopback" else " (network.allow_loopback is off)")
            )

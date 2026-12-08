from __future__ import annotations

import ipaddress

import pytest
from conftest import run_async

from yolab_web_watch.netpolicy import BlockedAddressError, NetworkPolicy, classify


def resolver_for(*addresses: str):  # type: ignore[no-untyped-def]
    async def resolve(host: str, port: int) -> list[str]:
        return list(addresses)

    return resolve


@pytest.mark.parametrize(
    ("address", "reason"),
    [
        ("127.0.0.1", "loopback"),
        ("::1", "loopback"),
        ("10.1.2.3", "private"),
        ("172.16.0.1", "private"),
        ("192.168.1.1", "private"),
        ("169.254.169.254", "link-local"),  # cloud metadata endpoint
        ("fe80::1", "link-local"),
        ("fc00::1", "private"),
        ("0.0.0.0", "unspecified"),
        ("224.0.0.1", "multicast"),
        ("100.64.0.1", "special-purpose"),
        ("::ffff:10.0.0.1", "private"),
        ("::ffff:127.0.0.1", "loopback"),
        ("fec0::1", "site-local"),
        ("93.184.216.34", None),
        ("2606:4700::1111", None),
    ],
)
def test_classify(address: str, reason: str | None) -> None:
    assert classify(ipaddress.ip_address(address)) == reason


def test_reserved_range_is_blocked() -> None:
    # Python versions disagree on whether 240/4 is "private" or "reserved";
    # either way it must be blocked.
    assert classify(ipaddress.ip_address("240.0.0.1")) is not None


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://10.0.0.5:8080/admin",
        "http://[::1]/",
        "http://169.254.169.254/latest/meta-data/",
        "file:///etc/passwd",
        "http://user:pw@shop.example/",
        "http:///x",
        "http://shop.example:99999/",
    ],
)
def test_blocks_internal_and_bad_urls(url: str) -> None:
    policy = NetworkPolicy(resolver=resolver_for("93.184.216.34"))
    with pytest.raises(BlockedAddressError):
        run_async(policy.check(url))


def test_hostname_resolving_to_private_is_blocked() -> None:
    # One public and one private answer: any internal address blocks the URL.
    policy = NetworkPolicy(resolver=resolver_for("93.184.216.34", "10.0.0.7"))
    with pytest.raises(BlockedAddressError, match="private"):
        run_async(policy.check("https://intranet.example/"))


def test_loopback_only_when_explicitly_allowed() -> None:
    strict = NetworkPolicy(resolver=resolver_for("127.0.0.1"))
    with pytest.raises(BlockedAddressError, match="allow_loopback is off"):
        run_async(strict.check("http://localhost:8000/"))
    relaxed = NetworkPolicy(allow_loopback=True, resolver=resolver_for("127.0.0.1"))
    run_async(relaxed.check("http://localhost:8000/"))
    # allow_loopback never opens private ranges
    with pytest.raises(BlockedAddressError, match="private"):
        run_async(relaxed.check("http://192.168.0.10/"))


def test_resolution_failures_are_blocked() -> None:
    async def fail(host: str, port: int) -> list[str]:
        raise OSError("no such host")

    with pytest.raises(BlockedAddressError, match="cannot resolve"):
        run_async(NetworkPolicy(resolver=fail).check("https://nowhere.example/"))
    with pytest.raises(BlockedAddressError, match="did not resolve"):
        run_async(NetworkPolicy(resolver=resolver_for()).check("https://empty.example/"))


def test_public_address_passes_and_ipv6_scope_is_stripped() -> None:
    run_async(NetworkPolicy(resolver=resolver_for("2606:4700::1111%3")).check("https://a.example"))
    run_async(NetworkPolicy().check("https://93.184.216.34/"))


def test_system_resolver_on_ip_literal() -> None:
    from yolab_web_watch.netpolicy import system_resolver

    # IP literals do not need DNS, so this stays offline.
    assert run_async(system_resolver("127.0.0.1", 80)) == ["127.0.0.1"]

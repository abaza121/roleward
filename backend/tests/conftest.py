"""Shared pytest fixtures: an offline network guard and a temporary database path.

Two contracts live here for the whole suite.

The network guard is autouse and active for the whole test session. It blocks outbound socket
connections and DNS lookups so a test can never depend on a live provider, search service or the
public internet.
Loopback addresses stay usable because in-process servers and test clients legitimately talk to
127.0.0.1. An operator who deliberately runs a live suite exports `ROLEWARD_ALLOW_NETWORK=1` before
invoking pytest; nothing else re-enables the network.

`temp_db_path` reserves an isolated path for a SQLite database file inside pytest's `tmp_path`. No
schema exists yet: the fixture creates no tables, runs no Alembic revision and opens no connection.
C1 extends the fixture with a migrated template database, and the existing signature is kept so
later tests can request the path unchanged.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest

#: Environment variable an operator exports to opt a run into real network access.
ALLOW_NETWORK_ENV = "ROLEWARD_ALLOW_NETWORK"

#: Host names that resolve to loopback without a network round trip.
LOOPBACK_HOSTNAMES = frozenset({"localhost", "ip6-localhost", "ip6-loopback"})

#: Address shapes `connect` accepts; mirrors the union used by the stdlib stubs.
type SocketAddress = str | bytes | tuple[str, int] | tuple[str, int, int, int]

#: Address shape returned by `getaddrinfo` for internet sockets.
type ResolvedAddress = tuple[str, int] | tuple[str, int, int, int]

#: One `getaddrinfo` result row, matching the stdlib stub so the guarded wrapper stays compatible.
type GetAddrInfoResult = tuple[
    socket.AddressFamily,
    socket.SocketKind,
    int,
    str,
    ResolvedAddress | tuple[int, bytes],
]

#: CPython defines `AF_UNIX` on Windows too, but the Windows type stubs omit it.
AF_UNIX = getattr(socket, "AF_UNIX", None)


class NetworkAccessBlocked(RuntimeError):
    """Raised when a test attempts an outbound socket connection or DNS lookup.

    The suite is offline by construction. A test that needs the network is a live test, marked
    `live` and run only with `ROLEWARD_ALLOW_NETWORK=1` plus the credentials it needs.
    """


def _network_allowed() -> bool:
    """Report whether the operator opted this run into real network access.

    Returns:
        True only when `ROLEWARD_ALLOW_NETWORK` is exactly `"1"`; anything else keeps the guard on,
        so a typo or an empty value fails closed.
    """
    return os.environ.get(ALLOW_NETWORK_ENV, "").strip() == "1"


def _is_numeric_host(host: str) -> bool:
    """Report whether a host is an IPv4/IPv6 literal and therefore needs no resolver.

    Args:
        host: Host portion of a socket address.

    Returns:
        True when the text parses as an IP address literal.
    """
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _is_loopback_host(host: str) -> bool:
    """Report whether a host reaches the local machine only.

    Args:
        host: Host name or address literal, with or without IPv6 brackets.

    Returns:
        True for an empty host, a documented loopback name, or an IP literal in a loopback range.
    """
    candidate = host.strip().lower()
    if candidate.startswith("[") and candidate.endswith("]"):
        candidate = candidate[1:-1]
    if candidate == "" or candidate in LOOPBACK_HOSTNAMES:
        return True
    try:
        return ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return False


def _host_of(address: SocketAddress) -> str:
    """Extract the host portion from a socket address.

    Args:
        address: Value passed to `connect`/`connect_ex`; the shape depends on the socket family.

    Returns:
        The host as text, or the decoded path for a bytes Unix-domain address.
    """
    if isinstance(address, tuple):
        return str(address[0])
    if isinstance(address, bytes):
        return address.decode("utf-8", errors="replace")
    return address


def _guard_connect_target(family: int, address: SocketAddress) -> None:
    """Reject a connection whose target is not on the local machine.

    Args:
        family: Socket family of the connecting socket.
        address: Target address passed to `connect`/`connect_ex`.

    Raises:
        NetworkAccessBlocked: If the target host is not loopback.
    """
    if family == AF_UNIX:
        # Unix-domain sockets are local by definition and carry a path, not a network endpoint.
        return
    host = _host_of(address)
    if _is_loopback_host(host):
        return
    raise NetworkAccessBlocked(
        f"Outbound connection to {host!r} is blocked by the test network guard; "
        f"set {ALLOW_NETWORK_ENV}=1 only for an explicitly live run."
    )


def _guard_host_lookup(host: str | bytes | None) -> None:
    """Reject a DNS lookup that would leave the local machine.

    Args:
        host: Name passed to `getaddrinfo`; `None` and the empty string mean the local host.

    Raises:
        NetworkAccessBlocked: If resolving the name would require an external resolver.

    Notes:
        Numeric literals need no resolver and are allowed here; a non-loopback literal is rejected
        at connect time instead, so the failure names the connection rather than the lookup.
    """
    if host is None:
        return
    candidate = host.decode("ascii", errors="replace") if isinstance(host, bytes) else host
    if candidate == "" or _is_loopback_host(candidate) or _is_numeric_host(candidate):
        return
    raise NetworkAccessBlocked(
        f"DNS lookup for {candidate!r} is blocked by the test network guard; "
        f"set {ALLOW_NETWORK_ENV}=1 only for an explicitly live run."
    )


def _install_network_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the socket connection and resolver entry points with guarded wrappers.

    Args:
        monkeypatch: pytest patcher used to install and automatically undo the wrappers.

    Notes:
        `create_connection` is covered indirectly: it resolves through `getaddrinfo` and then calls
        `connect` on the new socket, so both of its network paths pass the guard.
    """
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_getaddrinfo = socket.getaddrinfo

    def guarded_connect(self: socket.socket, address: SocketAddress) -> None:
        """Run the guard, then the real `connect` for a permitted address."""
        _guard_connect_target(self.family, address)
        original_connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: SocketAddress) -> int:
        """Run the guard, then the real `connect_ex`, returning its errno."""
        _guard_connect_target(self.family, address)
        return original_connect_ex(self, address)

    def guarded_getaddrinfo(
        host: str | bytes | None,
        port: str | int | None,
        family: int = 0,
        sock_type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> list[GetAddrInfoResult]:
        """Run the guard, then delegate to the real resolver."""
        _guard_host_lookup(host)
        return original_getaddrinfo(host, port, family, sock_type, proto, flags)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)


@pytest.fixture(scope="session", autouse=True)
def network_guard() -> Iterator[None]:
    """Block outbound network access for the whole test session.

    Yields:
        Control to the session while the guard is installed.

    Notes:
        The fixture is session-scoped on purpose: a session- or module-scoped fixture is created
        before a function-scoped guard could run, so guarding the session is what makes the whole
        run offline. Opt in to real network access by exporting `ROLEWARD_ALLOW_NETWORK=1` before
        the run; the guard then stays out of the way entirely and no patching happens.
    """
    if _network_allowed():
        yield
        return
    # A plain pytest monkeypatch is function-scoped; a session guard owns its own context instead.
    with pytest.MonkeyPatch.context() as patcher:
        _install_network_guard(patcher)
        yield


@pytest.fixture()
def temp_db_path(tmp_path: Path) -> Path:
    """Reserve an isolated path for a SQLite database file inside `tmp_path`.

    Args:
        tmp_path: pytest's per-test temporary directory.

    Returns:
        Path to a not-yet-existing database file. No directory data is shared between tests and no
        `data/` directory in the repository is ever touched.

    Notes:
        I0/A2 ships no schema: this fixture creates no tables, opens no connection and runs no
        Alembic revision. C1 extends it to copy a migrated template database.
    """
    database_directory = tmp_path / "db"
    database_directory.mkdir()
    return database_directory / "roleward-test.sqlite3"

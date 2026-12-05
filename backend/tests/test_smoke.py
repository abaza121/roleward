"""Smoke tests for the I0/A2 backend scaffold.

They prove three things the scaffold promises: the `roleward` package and every skeleton
subpackage import, the autouse network guard actually stops outbound traffic while leaving loopback
usable, and the temporary-database fixture is isolated. They deliberately prove no product
behaviour, because none exists yet.
"""

from __future__ import annotations

import importlib
import socket
from pathlib import Path

import pytest

import roleward

#: Skeleton packages A2 creates; a missing `__init__.py` fails the import below.
PACKAGE_MODULES = (
    "roleward",
    "roleward.engine",
    "roleward.engine.contracts",
    "roleward.engine.ports",
    "roleward.engine.runtime",
    "roleward.adapters",
    "roleward.adapters.llm",
    "roleward.adapters.persistence",
    "roleward.adapters.persistence.sqlite",
    "roleward.api",
    "roleward.api.routes",
    "roleward.dev",
)


def test_skeleton_packages_are_importable() -> None:
    """Every advertised package directory imports and ships the `py.typed` marker."""
    for module_name in PACKAGE_MODULES:
        assert importlib.import_module(module_name).__name__ == module_name

    package_root = Path(roleward.__file__).parent
    assert (package_root / "py.typed").is_file()


def test_outbound_connection_is_blocked() -> None:
    """An autouse guard rejects a connection to a non-loopback address.

    `203.0.113.7` is reserved for documentation (RFC 5737), so a guard regression could not reach a
    real service even though the test still fails as intended. The guard's own exception type lives
    in `conftest`; it is matched by name because pyright analyses `backend/` without adding
    `tests/` to its import path, and the message keeps the assertion specific.
    """
    with pytest.raises(RuntimeError, match="blocked by the test network guard") as blocked:
        socket.create_connection(("203.0.113.7", 443), timeout=0.1)
    assert type(blocked.value).__name__ == "NetworkAccessBlocked"


def test_external_dns_lookup_is_blocked() -> None:
    """A name lookup that would leave the machine is rejected before any resolver call."""
    with pytest.raises(RuntimeError, match="DNS lookup") as blocked:
        socket.getaddrinfo("roleward.example.com", 443)
    assert type(blocked.value).__name__ == "NetworkAccessBlocked"


def test_loopback_connection_is_allowed() -> None:
    """The guard keeps loopback usable for in-process servers and test clients."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        host, port = listener.getsockname()
        with socket.create_connection((host, port), timeout=1.0) as client:
            assert client.getpeername()[1] == port


def test_temp_db_path_is_isolated_and_not_created(temp_db_path: Path, tmp_path: Path) -> None:
    """The fixture returns an uncreated path inside this test's `tmp_path`."""
    assert temp_db_path.is_absolute()
    assert temp_db_path.parent.parent == tmp_path
    assert temp_db_path.suffix == ".sqlite3"
    assert not temp_db_path.exists()

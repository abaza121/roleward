"""The transaction guard a model call runs inside: no gateway call may see an open transaction.

ADR-002 and plan section 6.3 fix one rule with a test behind it: "Provider and search calls happen
**outside** any transaction. A test guard fails the build if a gateway call observes an open write
transaction." This module is that guard. A caller wraps the gateway call in
:func:`no_open_transaction` with the connection its commit would use; the wrapper probes the
driver's own transaction state before the call runs and raises
:class:`GatewayInsideTransactionError` if the connection is still inside the transaction that
:func:`roleward.adapters.persistence.sqlite.store.write_transaction` opened.

Why the driver and not SQLAlchemy
---------------------------------
`write_transaction` issues `BEGIN IMMEDIATE` through `exec_driver_sql` on a connection running in
DBAPI autocommit mode, so SQLAlchemy's own bookkeeping does not consider itself inside a
transaction. The stdlib `sqlite3.Connection.in_transaction` flag is the only component that knows a
transaction is really open; the journal's append guard reads the same flag for the same reason, and
the two guards therefore agree about what "open" means.

Boundary and what this guard cannot do
--------------------------------------
The probe is per connection, because that is where the fact lives. F1's request path holds both the
store's connection and the gateway, so passing the connection it would commit on makes the call
impossible; the wrapper around the real gateway arrives with the live adapter (I5-02/E0) and F1's
request path, which own both collaborators. This module deliberately does not scan an engine's pool:
a pooled connection may legitimately hold a deferred read transaction, so only the caller knows
which connection it is about to write on.

The failure is a `RuntimeError`, not a `RolewardError`: calling a model inside an open
transaction is a programming defect, and D-06 keeps defects out of the domain vocabulary a learner
can be shown. Nothing is written or rolled back here — the guard runs before the call and leaves
both the transaction and the gateway untouched.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from typing import Final

from sqlalchemy import Connection

#: Safe, fixed failure text: the remedy the caller needs, with no payload, prompt or provider text.
GATEWAY_INSIDE_TRANSACTION_MESSAGE: Final[str] = (
    "the gateway was called while the connection still has an open transaction; make the model "
    "call before opening write_transaction and pass only prepared values into the commit"
)

#: Failure text for a connection this guard cannot inspect; the guard fails closed instead of
#: assuming the connection is idle.
UNSUPPORTED_CONNECTION_MESSAGE: Final[str] = (
    "the transaction guard can only probe a SQLite DBAPI connection; a connection of another "
    "driver cannot be proven free of an open transaction, so the gateway call is refused"
)


class GatewayInsideTransactionError(RuntimeError):
    """A model gateway call was attempted while the connection held an open transaction.

    The failure is a defect at the call site rather than a domain outcome (D-06): every model,
    search or HTTP call belongs before `write_transaction`, and a call inside it would hold
    SQLite's write lock for the length of a network round trip. Nothing was written and nothing
    was called, so the caller can move the call and retry the whole commit unchanged.
    """

    def __init__(self) -> None:
        """Build the failure with the fixed sentence that states the remedy."""
        super().__init__(GATEWAY_INSIDE_TRANSACTION_MESSAGE)


def require_no_open_transaction(connection: Connection) -> None:
    """Raise unless the caller's connection is outside any open database transaction.

    Args:
        connection: Connection the gateway call would be made alongside, normally the one
            `write_transaction` yields for the commit the call is preparing.

    Raises:
        GatewayInsideTransactionError: If the driver reports an open transaction. The check runs
            before any statement of the caller and writes nothing, so the transaction is exactly as
            it was.
        RuntimeError: If the connection is not a SQLite DBAPI connection, in which case the probe
            cannot prove the connection is idle and the guard fails closed.

    Notes:
        The probe is `sqlite3.Connection.in_transaction`, the driver's own state, not SQLAlchemy's:
        the commit path begins its transaction through `exec_driver_sql`, which the ORM-level
        bookkeeping does not track. A deferred read that has not yet written reports no open
        transaction, so a caller that only read is not blocked by this check; a connection inside
        `BEGIN IMMEDIATE` always reports one.
    """
    dbapi_connection = connection.connection.dbapi_connection
    if not isinstance(dbapi_connection, sqlite3.Connection):
        raise RuntimeError(UNSUPPORTED_CONNECTION_MESSAGE)
    if dbapi_connection.in_transaction:
        raise GatewayInsideTransactionError()


@contextmanager
def no_open_transaction(connection: Connection) -> Generator[None]:
    """Wrap a model, search or HTTP call so it can only run outside an open transaction.

    Args:
        connection: Connection the surrounding commit would use; the guard probes it before the
            block and never touches it afterwards.

    Yields:
        Control to the block, which may therefore call the gateway. Nothing is committed, rolled
        back or read from the database by the guard.

    Raises:
        GatewayInsideTransactionError: If the connection already holds an open transaction when the
            block starts. The block never runs, so the gateway is not called at all.
        RuntimeError: If the connection is not a SQLite DBAPI connection; the guard fails closed.

    Notes:
        The check is a precondition, like the journal's append guard: it runs once at the start of
        the block. A transaction opened *inside* the block is the caller's defect, and no probe here
        could undo a call that already happened, so there is deliberately no post-check.
    """
    require_no_open_transaction(connection)
    yield

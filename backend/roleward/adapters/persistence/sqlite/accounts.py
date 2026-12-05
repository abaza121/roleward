"""SQLite store for local accounts and server-side sessions (H1, ADR-004 D-05).

This is the only module that reads or writes the ``accounts`` and ``sessions`` tables. The
authentication service above it decides what a password hash is, how long a session lives and what
a repeated registration means; this store decides which statement runs, in which transaction, and
returns validated rows or nothing.

Four rules shape it.

* **One short write transaction per write.** Registration inserts the owner, the account and the
  session inside one ``BEGIN IMMEDIATE`` block, so a half-registered principal can never exist.
  Opening a session, updating a rehashed credential and deleting a session are each their own short
  block. No Argon2 work happens here: the service hashes before it calls, so the write lock is never
  held across a deliberately slow KDF.
* **Credentials are taken already digested.** ``password_hash`` arrives hashed and the store never
  sees a password; ``token_hash`` arrives as a digest and the store never sees a cookie token. A
  stored row therefore cannot be replayed as a credential.
* **Timestamps come from the caller.** ``created_at``, ``issued_at`` and ``expires_at`` are supplied
  by the service's clock and rendered in one fixed-width ISO-8601 UTC form (see
  :func:`timestamp_text`). Fixing the width matters: SQLite compares TEXT byte by byte, so
  ``2026-12-06T00:00:00Z`` would sort after ``2026-12-06T00:00:00.5Z`` instead of before it, and an
  expiry predicate written against that column would be wrong for a fraction of a second.
* **An expired row is removed, not returned.** A lookup by token hash parses the stored expiry,
  compares it with the caller's ``now`` and deletes the row it found to be expired. The caller sees
  the same ``None`` it sees for an unknown token, so an expired session is unauthenticated rather
  than a distinct outcome.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import Connection, Engine, delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.metadata import ACCOUNTS, OWNERS, SESSIONS
from roleward.adapters.persistence.sqlite.store import read_transaction, write_transaction

#: Timestamp rendering every auth column uses: fixed-width, UTC and suffixed `Z` (plan section 6.1).
TIMESTAMP_FORMAT: Final[str] = "%Y-%m-%dT%H:%M:%S.%fZ"

#: Driver text that identifies the `uq_accounts_email` violation. SQLite names the table and column
#: in its constraint message; it is read only to tell the documented duplicate from another
#: integrity failure, and the text itself never reaches a caller.
_EMAIL_CONSTRAINT_MARKER: Final[str] = "accounts.email"

#: The session row joined with the owning account's email, written out rather than `SELECT *` so a
#: metadata change cannot silently widen what a session lookup decodes.
_SESSION_SELECT: Final = (
    select(
        SESSIONS.c.session_id,
        SESSIONS.c.owner_id,
        ACCOUNTS.c.email,
        SESSIONS.c.csrf_token,
        SESSIONS.c.issued_at,
        SESSIONS.c.expires_at,
    )
    .select_from(SESSIONS)
    .join(ACCOUNTS, ACCOUNTS.c.owner_id == SESSIONS.c.owner_id)
)


class EmailAlreadyRegisteredError(RuntimeError):
    """The submitted email already has an account; nothing was written.

    A documented outcome rather than a defect: one address may hold one account, so the
    authentication service maps this to the conflict response a client sees. It is raised inside the
    registration transaction, which is why the failed registration leaves no second owner, account
    or session row behind.
    """


@dataclass(frozen=True, slots=True)
class NewAccount:
    """One credential about to be written.

    Attributes:
        owner_id: Principal identifier the account belongs to, for example `owner:<uuid7>`.
        email: Trimmed, lowercase address the account signs in with.
        password_hash: Argon2id hash produced by the service; never a password.
        created_at: Timezone-aware instant the account was created, rendered by `timestamp_text`.
    """

    owner_id: str
    email: str
    password_hash: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class NewSession:
    """One session about to be written for one owner.

    Attributes:
        session_id: `session:<uuid7>` identifier of the row.
        token_hash: Lowercase hex SHA-256 of the opaque cookie token; the token itself is absent.
        csrf_token: Token the client must echo in `X-CSRF-Token` on an unsafe request.
        issued_at: Timezone-aware instant the session was issued.
        expires_at: Timezone-aware absolute instant the session stops being valid.
    """

    session_id: str
    token_hash: str
    csrf_token: str
    issued_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class AccountRecord:
    """One stored credential, as a lookup returns it.

    Attributes:
        owner_id: Principal the account belongs to.
        email: Stored (already trimmed and lowercase) address.
        password_hash: Stored Argon2id hash; the service verifies the password against it and never
            copies it into a response, a log record or an error.
    """

    owner_id: str
    email: str
    password_hash: str


@dataclass(frozen=True, slots=True)
class SessionRecord:
    """One stored session joined with the owning account's email.

    Attributes:
        session_id: Row identifier, used to delete the session on logout.
        owner_id: Principal the session was issued for; the only source of an authorisation scope.
        email: Owning account's address, reported in the session view.
        csrf_token: Stored token an unsafe request must echo.
        issued_at: Stored ISO-8601 UTC issue text.
        expires_at: Stored ISO-8601 UTC expiry text, also the text the session view reports.
    """

    session_id: str
    owner_id: str
    email: str
    csrf_token: str
    issued_at: str
    expires_at: str


def timestamp_text(moment: datetime) -> str:
    """Render one instant as the fixed-width ISO-8601 UTC text every auth column holds.

    Args:
        moment: Timezone-aware instant supplied by the authentication service's clock.

    Returns:
        The instant converted to UTC and formatted `YYYY-MM-DDTHH:MM:SS.ffffffZ`.

    Raises:
        ValueError: If `moment` is naive. A naive value would be written as if it were UTC and would
            silently shift a session's expiry by the host's offset, which is a caller defect rather
            than a domain outcome.
    """
    if moment.utcoffset() is None:
        raise ValueError("account and session timestamps must carry a timezone")
    return moment.astimezone(UTC).strftime(TIMESTAMP_FORMAT)


def parse_timestamp(value: str) -> datetime:
    """Parse one stored auth timestamp back into an aware instant.

    Args:
        value: Text read from `issued_at` or `expires_at`.

    Returns:
        The instant, with UTC attached. ISO-8601 `Z` and `+00:00` forms both parse.

    Raises:
        ValueError: If the stored text is not an ISO-8601 instant. A hand-edited row is refused
            rather than compared as text, because two differently shaped strings do not order
            chronologically.
    """
    return datetime.fromisoformat(value)


def _insert_session(connection: Connection, owner_id: str, session: NewSession) -> None:
    """Insert one session row inside an already-open write transaction.

    Args:
        connection: Connection inside the caller's transaction; this helper never commits.
        owner_id: Owner the session belongs to.
        session: Session to write.

    Raises:
        ValueError: If a timestamp is naive. Raised before the insert.
    """
    connection.execute(
        insert(SESSIONS).values(
            session_id=session.session_id,
            owner_id=owner_id,
            token_hash=session.token_hash,
            csrf_token=session.csrf_token,
            issued_at=timestamp_text(session.issued_at),
            expires_at=timestamp_text(session.expires_at),
        )
    )


class SqliteAccountStore:
    """Accounts and sessions over the schema revision `0002` creates.

    One instance wraps one engine and owns no state, so it is safe to build per request while the
    engine and its pool stay shared. Every method is short and synchronous, which matches how the
    rest of the persistence layer and the API's route handlers are written.

    Attributes:
        _engine: Engine the store borrows connections from; never owned or disposed here.
    """

    def __init__(self, engine: Engine) -> None:
        """Bind the store to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`; its pool supplies every connection.
        """
        self._engine = engine

    def register_account(self, account: NewAccount, session: NewSession) -> None:
        """Create the owner, the account and the first session in one transaction.

        Args:
            account: Credential to write.
            session: Session to write for the same owner.

        Raises:
            ValueError: If a timestamp is naive. Raised before any statement runs.
            EmailAlreadyRegisteredError: If the address already has an account. The transaction is
                rolled back, so no owner, account or session row is left behind.
            IntegrityError: If another constraint fails. That is a defect rather than a domain
                outcome, so it propagates to the catch-all handler and is reported as `INTERNAL`
                without the driver's text.

        Notes:
            The duplicate check runs inside the same `BEGIN IMMEDIATE` block as the inserts, so a
            concurrent registration of the same address waits for this one instead of both passing
            a check and then colliding. The unique constraint still backs the rule, and an
            `IntegrityError` naming `accounts.email` is reported as the same documented conflict.
        """
        # Hash and timestamps arrive rendered-ready; everything below is one write lock, three
        # inserts and at most one rollback, so no reader ever sees a half-registered principal.
        with write_transaction(self._engine) as connection:
            existing = connection.execute(
                select(ACCOUNTS.c.owner_id).where(ACCOUNTS.c.email == account.email).limit(1)
            ).one_or_none()
            if existing is not None:
                raise EmailAlreadyRegisteredError(account.email)
            created_at = timestamp_text(account.created_at)
            connection.execute(
                insert(OWNERS).values(owner_id=account.owner_id, created_at=created_at)
            )
            try:
                connection.execute(
                    insert(ACCOUNTS).values(
                        owner_id=account.owner_id,
                        email=account.email,
                        password_hash=account.password_hash,
                        created_at=created_at,
                    )
                )
            except IntegrityError as error:
                # Only the address uniqueness is a documented outcome; anything else (a duplicate
                # owner, a missing parent) is a defect and keeps its own failure.
                if _EMAIL_CONSTRAINT_MARKER not in str(error.orig):
                    raise
                raise EmailAlreadyRegisteredError(account.email) from error
            _insert_session(connection, account.owner_id, session)

    def account_by_email(self, email: str) -> AccountRecord | None:
        """Read one credential by its stored address.

        Args:
            email: Trimmed, lowercase address to look up.

        Returns:
            The stored owner, address and hash, or `None` when no account uses that address. A
            caller must treat `None` and a failed password verification identically (D-06's
            no-existence-oracle rule applied to sign-in).

        Notes:
            The read is a deferred transaction and takes no write lock: signing in reads a
            credential before it decides whether to rehash it or to open a session.
        """
        statement = select(ACCOUNTS.c.owner_id, ACCOUNTS.c.email, ACCOUNTS.c.password_hash).where(
            ACCOUNTS.c.email == email
        )
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).one_or_none()
        if row is None:
            return None
        return AccountRecord(
            owner_id=row.owner_id, email=row.email, password_hash=row.password_hash
        )

    def open_session(self, owner_id: str, session: NewSession) -> None:
        """Write one session row for an existing account.

        Args:
            owner_id: Owner the session belongs to; must already have an account in this database.
            session: Session to write.

        Raises:
            ValueError: If a timestamp is naive.
            IntegrityError: If the owner has no account or the token hash already exists. Both are
                defects: the service mints a fresh token per session and only signs in a stored
                account.
        """
        with write_transaction(self._engine) as connection:
            _insert_session(connection, owner_id, session)

    def session_by_token_hash(self, token_hash: str, *, now: datetime) -> SessionRecord | None:
        """Read one live session by the digest of the presented token.

        Args:
            token_hash: Lowercase hex SHA-256 of the cookie token; never the token itself.
            now: Timezone-aware instant the lookup is made at, taken from the service's clock so a
                test can prove an expiry without waiting twelve hours.

        Returns:
            The live session joined with its account's email, or `None` when no row matches the
            digest or the row it matched has expired.

        Raises:
            ValueError: If `now` is naive, or a stored timestamp is not ISO-8601 text.

        Notes:
            An expired row is deleted here and reported as `None`, so an expired cookie is
            indistinguishable from an unknown one and a later cleanup has nothing to find. The
            delete runs in its own short transaction after the read, never inside it.
        """
        if now.utcoffset() is None:
            raise ValueError("a session lookup needs an aware instant")
        with read_transaction(self._engine) as connection:
            row = connection.execute(
                _SESSION_SELECT.where(SESSIONS.c.token_hash == token_hash)
            ).one_or_none()
        if row is None:
            return None
        record = SessionRecord(
            session_id=row.session_id,
            owner_id=row.owner_id,
            email=row.email,
            csrf_token=row.csrf_token,
            issued_at=row.issued_at,
            expires_at=row.expires_at,
        )
        if parse_timestamp(record.expires_at) > now:
            return record
        self.close_session(record.session_id)
        return None

    def close_session(self, session_id: str) -> bool:
        """Delete one session row.

        Args:
            session_id: `session:<uuid7>` identifier of the row to delete.

        Returns:
            True when a row was deleted, False when the identifier no longer named a session. A
            logout answers the same way either way: the session is gone and the cookie is expired.
        """
        with write_transaction(self._engine) as connection:
            result = connection.execute(delete(SESSIONS).where(SESSIONS.c.session_id == session_id))
            return bool(result.rowcount)

    def replace_password_hash(self, owner_id: str, password_hash: str) -> None:
        """Replace one account's stored password hash after a successful sign-in.

        Args:
            owner_id: Owner whose account is rehashed.
            password_hash: New hash produced with the current Argon2 parameters; never a password.

        Notes:
            A parameter change makes the library report that the stored hash needs a rehash;
            rewriting the row here is what lets a credential migrate forward on a successful
            sign-in rather than at an operator's convenience.
        """
        with write_transaction(self._engine) as connection:
            connection.execute(
                update(ACCOUNTS)
                .where(ACCOUNTS.c.owner_id == owner_id)
                .values(password_hash=password_hash)
            )

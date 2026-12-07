"""The versioned learning-path cache a derivation files and a change approves (I5.05–I5.06).

`SkillPathStore` is the port the deterministic path derivation writes its first version through and
the one a path change reads the current version from and stores the approved successor in. It lives
here, beside every other engine port, rather than in `roleward.engine.runtime.path_change`, because
two runtime modules need it: `learning_path` files the version it derives so a later progress fold
has a stored version to pin, and `path_change` reads and writes the same family. A port declared in
one of them would make the other import a runtime module it is a collaborator of, and the two
modules would then import each other — a cycle the dependency direction `api -> engine -> ports`
already avoids.

The three gap methods a derivation needs
----------------------------------------
`SkillPathStore` extends `GoalGapStore` unchanged rather than restating its three methods: the
candidate path is ordered from the stored goal gap I5.04 filed, so a path read and a path write
address the same row family, and a store that could write a path but not read the gap it was ordered
from would be two adapters describing one transaction. Every method takes the caller's `Scope` first
and applies it inside its statement, and every one refuses an owner-scoped `Scope`, because a path
belongs to one journey.

A path is versioned, so its key names its version too
-----------------------------------------------------
ADR-014 §8 keeps prior paths addressable after a change is approved, so the `skill_path` family is
the one projections row set keyed by a version as well as by its pins: `path_key` folds the path
version into the same canonical JSON hash the goal gap uses. One journey therefore holds a *history*
of paths, each readable at the pins and the version it published, and a replay addresses exactly the
row it wrote instead of replacing its predecessor.

Version 1 is the derivation's own claim, and the caller allocates the rest
-----------------------------------------------------------------------
The pure derivation always returns version 1, because a document derived from the same pins is the
same bytes and the derivation assigns no commit identity. A caller that files a derivation at pins
the journey has *not* already stored therefore files version 1; a caller that files a derivation at
new pins after a version exists files it at `current.version + 1`, so two rows can never both
declare version 1. The document's own `content_hash` is over its steps and stays valid under either
version, and the key `path_key` builds keeps each row addressable. `store_path` never renumbers a
document it is handed: it files exactly the version the caller allocated.

`store_path` is idempotent and holds no transaction of its own
-------------------------------------------------------------
An existing row with the same content hash is returned unchanged with `written=False`, so a repeated
read or a replayed approval writes no second row and does not touch the first row's instant. The
adapter owns the short write transaction and the statements, exactly as `ports/store.py` states for
every other family; nothing here reads a clock, mints an identifier or opens a connection.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from roleward.engine.contracts.assessment import EventWatermark
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.path import SkillPathVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import payload_content_hash
from roleward.engine.runtime.goal_gap import GoalGapStore


@dataclass(frozen=True, slots=True)
class StoredSkillPath:
    """One stored `skill_path` row, with its re-verified hash and update instant.

    Attributes:
        path: Decoded path document; its content hash was verified against the stored value.
        content_hash: Stored SHA-256 of the document's canonical payload bytes.
        updated_at: Instant the row was written, timezone-aware.
    """

    path: SkillPathVersion
    content_hash: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class SkillPathWrite:
    """Outcome of storing one path version.

    Attributes:
        stored: The row now visible for the path's own version and pins.
        written: True when this call inserted the row; False when the stored document already held
            this payload, which is what "a replay writes no second path version" means.
    """

    stored: StoredSkillPath
    written: bool


def path_key(path: SkillPathVersion) -> str:
    """Build the page key one path version is filed under.

    Args:
        path: The path document whose row is read or written.

    Returns:
        The SHA-256 over the canonical JSON object of the version the document declares and the
        four versions it was derived from. The path version is part of the key because prior
        versions stay addressable after a change: one journey holds a history of paths, and each
        must be readable at the pins it published rather than replaced by its successor. Folding
        the version in also makes a replay address exactly the row it wrote.
    """
    return payload_content_hash(
        {
            "goal_version": path.goal_version,
            "graph_version": path.graph_version,
            "policy_version": path.policy_version,
            "profile_version": path.profile_version,
            "version": path.version,
        }
    )


class SkillPathStore(GoalGapStore, Protocol):
    """The gap reads a derivation needs, plus the versioned path cache (I5.06; SQLite at X.10).

    The protocol lives in the engine so the runtime holds no SQL: `roleward.adapters.persistence.
    paths` implements it over the frozen `projections` table beside the goal gap it already serves,
    and a test fake can implement the same methods. The three gap methods are inherited unchanged
    because the candidate path is derived from the stored gap I5.04 filed, not from a second read.

    Every method takes the caller's `Scope` first and applies it inside its statement, and every one
    refuses an owner-scoped `Scope`, because a path belongs to a journey.
    """

    def current_path(self, scope: Scope) -> StoredSkillPath | None:
        """Read the highest stored path version of the scope's journey, if any.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads no row.

        Returns:
            The current path version with its verified hash and update instant, or `None` when this
            journey holds no path version yet.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If a stored row no longer decodes, disagrees with its own hash,
                or is filed under a key its document does not name.
        """
        ...

    def stored_path(self, scope: Scope, version: RecordVersion) -> StoredSkillPath | None:
        """Read one exact stored path version of the scope's journey, if any.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads no row.
            version: Exact path version to read, so a superseded version stays readable after a
                change was applied.

        Returns:
            That version with its verified hash and update instant, or `None` when it is not stored.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If a stored row no longer decodes, disagrees with its own hash,
                or is filed under a key its document does not name.
        """
        ...

    def store_path(
        self,
        scope: Scope,
        path: SkillPathVersion,
        *,
        watermark: EventWatermark,
        stored_at: datetime,
    ) -> SkillPathWrite:
        """File one path version under its own version and pins, idempotently.

        Args:
            scope: Journey-scoped authorisation the row's columns are written from.
            path: The approved path document; its own fields supply the key and the payload.
            watermark: Journal head the derivation's inputs were read at, which is the head the
                stored gap beside this path carries. The projection table requires one, and a path
                that claimed zero would not name the state it was ordered from.
            stored_at: Commit instant supplied by the caller's clock; it must carry a timezone.

        Returns:
            The row now stored and whether this call wrote it. An existing row with the same content
            hash is returned unchanged, so a replay writes no second row and does not touch the
            row's instant.

        Raises:
            ValueError: If the scope names no journey or `stored_at` is naive.
            NotFoundFailure: If the scope names a journey this owner does not have.
            InvalidDocumentFailure: If the stored row cannot be decoded while comparing.
        """
        ...

"""The derived passage index seam: deterministic chunking, stable identifiers and scoped retrieval.

ADR-011 makes the passage index *derived*: it may be dropped and rebuilt from the authoritative
source records at any time, and a rebuild is compared by content rather than by the identifiers it
minted. X.04 created the storage for it — ``passages`` with its unique
``(source_id, source_version, chunk_index)`` key and ``passage_fts`` with the three triggers that
keep the index equal to its rows. This module is the seam above that storage: the chunking rule, the
values that identify a chunk, the read model retrieval returns, and the Protocol the SQLite adapter
implements. It stores nothing, opens no connection and imports no adapter (ADR-001), so the engine
can depend on it while the storage stays replaceable.

The chunking rule
-----------------
:func:`chunk_source` is the one boundary rule, and :func:`plan_passages` wraps it with the identity
of the source version it cut. A chunk is a contiguous character window of the stored source text:

1. A window starts at the first non-whitespace character at or after the previous window ended, so
   no chunk begins with a separator and no character is skipped.
2. The window grows to at most ``max_chars`` code points. If the text continues past that budget,
   the window ends at the last blank line inside it — a paragraph break, matched as ``\\n``, any run
   of spaces or tabs, then ``\\n`` — so a chunk holds whole paragraphs while it can.
3. A paragraph longer than the budget is split at the last whitespace inside the window, and only a
   run with no whitespace at all is split at the budget itself.
4. Trailing whitespace is trimmed off the window; the next window skips it again, so the windows
   remain contiguous without overlapping and every non-whitespace character belongs to exactly one
   chunk.

Offsets are zero-based Unicode code-point indices with an exclusive end, the same convention
:class:`roleward.engine.contracts.sources.SourceSpan` uses, because a citation quotes
``source_text[span_start:span_end]`` exactly. ``span_offset`` shifts the recorded offsets for a
caller that chunks a window of a larger document; the SQLite adapter always passes zero, because it
chunks the whole stored text.

Why the boundaries are deterministic: the rule reads the text, the offset base and the budget and
nothing else. There is no clock, no random value, no set or dictionary iteration and no platform
sort anywhere in :func:`chunk_source`; ordering is the order of characters in the text, and every
comparison is an integer or a character class. The same text therefore yields the same windows on
every run and every machine, and the source *version* is deliberately not an input to the boundary
computation: it is part of a chunk's identity, never part of where the chunk ends, so re-indexing
the same text under a new version cannot move a boundary.

Stable identity across a rebuild
--------------------------------
``passages.passage_id`` is a ``span:<uuid7>`` value (D-04's instance grammar). It is allocated once,
when a boundary key ``(source_id, source_version, chunk_index)`` first appears, and every later
rebuild reuses the identifier it already stored: the adapter plans the expected boundaries, looks
them up, and only mints an identifier for a boundary that was not stored before. A rebuild is
therefore never compared by identifier. :func:`index_digest` is the comparison: a SHA-256 over the
sorted boundaries with each chunk's own text hash, so two rebuilds agree exactly when they produced
the same boundaries and the same text. A rebuild of an emptied index legitimately mints new
identifiers and still reports the identical digest — that is what "derived and disposable" means.

Scope before search
-------------------
Every retrieval value carries the owner and journey it belongs to, and :class:`PassageIndex`
methods take the caller's :class:`~roleward.engine.contracts.scope.Scope` first, so an adapter can
filter inside the statement (``owner_id`` always, ``journey_id`` when the scope names one) instead
of fetching a row and discarding it. A passage outside the scope is then indistinguishable from one
that never existed: :meth:`PassageIndex.read` raises the same
:class:`~roleward.engine.ports.store.NotFoundFailure` — no arguments, no detail — for both, which is
the D-06 no-existence-oracle rule the record store already applies.

What this module does not do: it does not read a source record, write a row, open a transaction or
contact a provider. The adapter owns the SQL; the developer commands own when a rebuild runs.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Protocol, runtime_checkable

from roleward.engine.contracts.ids import UUID7_PATTERN
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import HASH_ALGORITHM

#: D-04 prefix of a passage identifier (``span:<uuid7>``).
PASSAGE_ID_PREFIX: Final[str] = "span:"

#: Character budget of one chunk, counted in Unicode code points of the stored source text.
#:
#: LKRES allocates 800 passage tokens per tutor turn, so a chunk near a thousand characters is a
#: few hundred tokens: small enough that a retrieved passage fits the per-turn allotment, large
#: enough that a paragraph or three stay together. The budget is a constant rather than a parameter
#: of the stored index, so two rebuilds cannot disagree about a boundary because a caller passed a
#: different value.
MAX_CHUNK_CHARS: Final[int] = 1200

#: Number of passages a search returns when the caller states no limit.
DEFAULT_SEARCH_LIMIT: Final[int] = 8

#: Ceiling on one search's result count, so a query cannot ask for the whole index at once.
MAX_SEARCH_LIMIT: Final[int] = 50

#: Number of query terms one FTS5 expression may carry; the first terms of a longer query.
MAX_QUERY_TERMS: Final[int] = 12

#: Ceiling on the source identifiers one search may exclude, matching the notebook selection bound.
MAX_EXCLUDED_SOURCES: Final[int] = 200

#: Full grammar of a passage identifier, so a minted value is proven before it is stored.
_PASSAGE_ID_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"^{re.escape(PASSAGE_ID_PREFIX)}{UUID7_PATTERN}$"
)

#: A paragraph break: a newline, a run of spaces or tabs, then a newline.
_BLANK_LINE: Final[re.Pattern[str]] = re.compile(r"\n[ \t]*\n")

#: One whitespace character, whichever writing system supplied it.
_WHITESPACE: Final[re.Pattern[str]] = re.compile(r"\s")

#: One query term: Unicode letters and digits, with the underscore treated as a separator.
#:
#: Restricting a term to these characters is what makes the FTS5 expression safe to build: a quoted
#: token of letters and digits carries no FTS5 operator, column filter or prefix star, so a query
#: string can never become an FTS5 expression of its own.
_TERM: Final[re.Pattern[str]] = re.compile(r"[^\W_]+")

#: Shape of a lowercase hexadecimal SHA-256 digest.
_DIGEST_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$")


class PassageDriftKind(StrEnum):
    """How one stored passage disagrees with the plan a rebuild would write.

    Attributes:
        MISSING: The plan expects this boundary and no row stores it.
        EXTRA: A row stores a boundary the current source versions do not produce, for example a
            chunk left over after a shorter text or from a source version that is no longer current.
        STALE_TEXT: The boundary is stored, but its text, offsets or locator no longer match the
            text the source version holds at that window.
    """

    MISSING = "missing"
    EXTRA = "extra"
    STALE_TEXT = "stale_text"


def is_passage_id(value: str) -> bool:
    """Report whether one value is a well-formed passage identifier.

    Args:
        value: Candidate identifier, for example a value an injected identifier factory produced.

    Returns:
        True only for ``span:`` followed by a lowercase UUIDv7 in canonical hyphenated form, the
        grammar D-04 gives the instance identifiers this index stores.
    """
    return _PASSAGE_ID_PATTERN.match(value) is not None


def passage_content_hash(text: str) -> str:
    """Return the lowercase SHA-256 of one chunk's exact UTF-8 bytes.

    The digest is over the chunk text alone, not over the source document and not over any
    identifier, so an unchanged chunk keeps its hash across a rebuild that minted new identifiers.

    Args:
        text: Chunk text exactly as it will be stored.

    Returns:
        Sixty-four lowercase hexadecimal characters, the value ``passages.content_hash`` holds.
    """
    return hashlib.new(HASH_ALGORITHM, text.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ChunkSpan:
    """One character window of a source text, before it is attached to a source identity.

    Attributes:
        chunk_index: Zero-based position of this window among the windows of one source version.
        span_start: Code-point offset of the first character, inclusive.
        span_end: Code-point offset one past the last character, exclusive.
        text: Exactly the text of ``[span_start:span_end]``, with no trailing whitespace.
    """

    chunk_index: int
    span_start: int
    span_end: int
    text: str

    def __post_init__(self) -> None:
        """Prove the window is non-empty, ordered and exactly as wide as its text.

        Raises:
            ValueError: If the index is negative, the offsets are not ``0 <= start < end``, the text
                is empty, its width disagrees with the offsets, or it holds only whitespace. Each
                case would violate a ``passages`` check constraint or store a passage no citation
                could quote.
        """
        if self.chunk_index < 0:
            raise ValueError("a chunk index is zero or greater")
        if self.span_start < 0 or self.span_end <= self.span_start:
            raise ValueError("a chunk span satisfies 0 <= span_start < span_end")
        if not self.text or len(self.text) != self.span_end - self.span_start:
            raise ValueError("chunk text is exactly the span it records, character for character")
        if not self.text.strip():
            raise ValueError("a chunk holds at least one non-whitespace character")

    @property
    def content_hash(self) -> str:
        """Return the SHA-256 of this chunk's text.

        Returns:
            The digest ``passages.content_hash`` stores for this chunk.
        """
        return passage_content_hash(self.text)


@dataclass(frozen=True, slots=True)
class PassageBoundary:
    """The immutable identity and content of one chunk, with no identifier and no timestamp.

    This is the comparison unit of a rebuild: :func:`index_digest` hashes a sequence of these, so
    two indexes agree exactly when they hold the same source versions, chunk positions, windows and
    text hashes. ``passage_id`` is deliberately absent, because a rebuild must not be judged by
    identifiers it may legitimately have minted again.

    Attributes:
        source_id: ``source:<uuid7>`` identifier of the snapshot the chunk was cut from.
        source_version: Version of the stored source record the chunk belongs to.
        chunk_index: Zero-based position of the chunk inside that source version.
        span_start: Code-point offset of the first character, inclusive.
        span_end: Code-point offset one past the last character, exclusive.
        content_hash: Lowercase SHA-256 of the chunk text.
    """

    source_id: str
    source_version: int
    chunk_index: int
    span_start: int
    span_end: int
    content_hash: str

    def __post_init__(self) -> None:
        """Prove the boundary is a storable, unique key.

        Raises:
            ValueError: If the source identifier or version is missing, the chunk index or an
                offset is negative, the span is empty or inverted, or the hash is not a lowercase
                SHA-256 digest. Each case is a storage defect rather than a learner outcome.
        """
        if not self.source_id:
            raise ValueError("a passage boundary names the source it was cut from")
        if self.source_version < 1:
            raise ValueError("a passage boundary belongs to a positive source version")
        if self.chunk_index < 0:
            raise ValueError("a chunk index is zero or greater")
        if self.span_start < 0 or self.span_end <= self.span_start:
            raise ValueError("a passage boundary satisfies 0 <= span_start < span_end")
        if _DIGEST_PATTERN.match(self.content_hash) is None:
            raise ValueError("a passage content hash is a lowercase SHA-256 digest")

    @property
    def key(self) -> tuple[str, int, int]:
        """Return the unique chunk key, the ``passages`` unique constraint as a tuple.

        Returns:
            ``(source_id, source_version, chunk_index)``.
        """
        return (self.source_id, self.source_version, self.chunk_index)


@dataclass(frozen=True, slots=True)
class PlannedPassage:
    """One chunk a rebuild intends to store, before the index allocates its identifier.

    Attributes:
        source_id: ``source:<uuid7>`` identifier of the snapshot the chunk was cut from.
        source_version: Version of the stored source record the chunk belongs to.
        locator: Display locator: the source's own locator with the exact character window appended,
            so a reader can trace the chunk back to the passage it quotes.
        span: The character window and its text.
    """

    source_id: str
    source_version: int
    locator: str
    span: ChunkSpan

    def __post_init__(self) -> None:
        """Prove the plan names a source version and a non-empty locator.

        Raises:
            ValueError: If the source identifier or locator is empty, or the version is not
                positive. A planned row with any of them would fail a ``passages`` constraint.
        """
        if not self.source_id:
            raise ValueError("a planned passage names the source it was cut from")
        if self.source_version < 1:
            raise ValueError("a planned passage belongs to a positive source version")
        if not self.locator:
            raise ValueError("a planned passage carries the locator it is displayed with")

    @property
    def chunk_index(self) -> int:
        """Return the chunk's zero-based position inside its source version.

        Returns:
            The position the unique ``(source_id, source_version, chunk_index)`` key stores.
        """
        return self.span.chunk_index

    @property
    def text(self) -> str:
        """Return the exact chunk text.

        Returns:
            The stored text, equal to ``source_text[span_start:span_end]``.
        """
        return self.span.text

    @property
    def content_hash(self) -> str:
        """Return the SHA-256 of the chunk text.

        Returns:
            The digest ``passages.content_hash`` stores.
        """
        return self.span.content_hash

    def boundary(self) -> PassageBoundary:
        """Return the identifier-free identity of this chunk.

        Returns:
            The boundary a rebuild compares and a digest hashes.
        """
        return PassageBoundary(
            source_id=self.source_id,
            source_version=self.source_version,
            chunk_index=self.span.chunk_index,
            span_start=self.span.span_start,
            span_end=self.span.span_end,
            content_hash=self.span.content_hash,
        )


@dataclass(frozen=True, slots=True)
class PassageRecord:
    """One stored passage as a scoped read or a search returns it.

    Attributes:
        passage_id: ``span:<uuid7>`` identifier allocated when the boundary was first stored.
        owner_id: Owner the passage is scoped to.
        journey_id: Journey the passage is scoped to, or `None` when the source was owner-scoped.
        source_id: ``source:<uuid7>`` identifier of the snapshot the chunk was cut from.
        source_version: Version of the stored source record the chunk belongs to.
        chunk_index: Zero-based position of the chunk inside that source version.
        span_start: Code-point offset of the first character, inclusive.
        span_end: Code-point offset one past the last character, exclusive.
        locator: Display locator of the chunk.
        text: Exact chunk text, equal to ``source_text[span_start:span_end]``.
        content_hash: Lowercase SHA-256 of the chunk text; it must describe that text.
        created_at: ISO-8601 UTC instant the row was first written. A rebuild that only rewrites a
            changed text keeps it, because it records when the passage appeared, not when it was
            last compared.
    """

    passage_id: str
    owner_id: str
    journey_id: str | None
    source_id: str
    source_version: int
    chunk_index: int
    span_start: int
    span_end: int
    locator: str
    text: str
    content_hash: str
    created_at: str

    def __post_init__(self) -> None:
        """Prove the row describes a valid passage whose hash still describes its text.

        Raises:
            ValueError: If the identifier is not a ``span:<uuid7>`` value, a scope or source field
                is missing, the span is empty or inverted, the text is not exactly the span's width,
                or the stored hash does not describe the stored text. The last case is a row altered
                outside the index, which an adapter reports as an invalid document.
        """
        if not is_passage_id(self.passage_id):
            raise ValueError("a passage identifier is a span:<uuid7> value")
        if not self.owner_id:
            raise ValueError("a stored passage names the owner it is scoped to")
        if self.journey_id is not None and not self.journey_id:
            raise ValueError("a journey-scoped passage names a journey, or is owner-scoped")
        if not self.source_id:
            raise ValueError("a stored passage names the source version it was cut from")
        if self.source_version < 1:
            raise ValueError("a stored passage belongs to a positive source version")
        if self.chunk_index < 0:
            raise ValueError("a chunk index is zero or greater")
        if self.span_start < 0 or self.span_end <= self.span_start:
            raise ValueError("a stored passage satisfies 0 <= span_start < span_end")
        if len(self.text) != self.span_end - self.span_start:
            raise ValueError("stored passage text is exactly as wide as its span")
        if passage_content_hash(self.text) != self.content_hash:
            raise ValueError("the stored content hash describes the stored passage text")

    def boundary(self) -> PassageBoundary:
        """Return the identifier-free identity of this stored chunk.

        Returns:
            The boundary a verify compares against the plan a rebuild would write.
        """
        return PassageBoundary(
            source_id=self.source_id,
            source_version=self.source_version,
            chunk_index=self.chunk_index,
            span_start=self.span_start,
            span_end=self.span_end,
            content_hash=self.content_hash,
        )


@dataclass(frozen=True, slots=True)
class PassageQuery:
    """One lexical query over the passages of one scope.

    Attributes:
        text: Query text as the caller typed it. It is tokenised by
            :func:`fts_match_expression`, so it is data and never an FTS5 expression.
        limit: Maximum number of passages to return, between one and
            :data:`MAX_SEARCH_LIMIT`.
        exclude_source_ids: Sources whose passages must not be returned, for example the notebook
            snapshots a journey excluded. They are applied inside the statement, before the index
            ranks anything, and an empty tuple excludes nothing.
    """

    text: str
    limit: int = DEFAULT_SEARCH_LIMIT
    exclude_source_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Bound the query so one search cannot become an unbounded statement.

        Raises:
            ValueError: If the limit is outside ``1..MAX_SEARCH_LIMIT``, more than
                ``MAX_EXCLUDED_SOURCES`` sources are excluded, or an excluded identifier is empty.
        """
        if not 1 <= self.limit <= MAX_SEARCH_LIMIT:
            raise ValueError(f"a passage search returns between 1 and {MAX_SEARCH_LIMIT} passages")
        if len(self.exclude_source_ids) > MAX_EXCLUDED_SOURCES:
            raise ValueError(f"a search excludes at most {MAX_EXCLUDED_SOURCES} sources")
        if any(not source_id for source_id in self.exclude_source_ids):
            raise ValueError("an excluded source is named by a non-empty identifier")


@dataclass(frozen=True, slots=True)
class PassageDrift:
    """One disagreement between the stored index and the plan a rebuild would write.

    Attributes:
        kind: What kind of disagreement this is.
        source_id: Source version the boundary belongs to.
        source_version: Version of that source record.
        chunk_index: Chunk position of the boundary.
        passage_id: Identifier of the stored row, or `None` for a missing boundary that has none.
    """

    kind: PassageDriftKind
    source_id: str
    source_version: int
    chunk_index: int
    passage_id: str | None

    @property
    def order_key(self) -> tuple[str, int, int, str]:
        """Return the deterministic order of one drift entry.

        Returns:
            Source identifier, source version, chunk index and drift kind, the order a report is
            sorted by so two verifications of the same defect print the same list.
        """
        return (self.source_id, self.source_version, self.chunk_index, self.kind.value)


@dataclass(frozen=True, slots=True)
class PassageRebuildReceipt:
    """What one rebuild wrote, and the digests that prove the result equals the plan.

    Attributes:
        source_count: Authoritative source versions the rebuild indexed.
        written: Chunks inserted because their boundary was not stored.
        updated: Chunks whose stored text, offsets or locator were rewritten. Their identifier is
            reused, and the X.04 trigger refreshes the FTS row in the same transaction.
        unchanged: Chunks whose stored row already matched the plan; nothing was written for them.
        removed: Rows deleted because the current source versions no longer produce their boundary.
        expected_digest: :func:`index_digest` of the plan the rebuild wrote.
        stored_digest: :func:`index_digest` of the rows read back after the commit.
    """

    source_count: int
    written: int
    updated: int
    unchanged: int
    removed: int
    expected_digest: str
    stored_digest: str

    @property
    def current(self) -> bool:
        """Report whether the committed rows equal the plan the rebuild wrote.

        Returns:
            True when both digests are equal, which is the rebuild's own end-to-end check.
        """
        return self.expected_digest == self.stored_digest


@dataclass(frozen=True, slots=True)
class PassageVerification:
    """What one read-only verification found, with the digests either side of the comparison.

    Attributes:
        source_count: Authoritative source versions the verification read.
        expected_count: Chunks the current source versions should produce.
        stored_count: Rows the scope stores, including rows the plan does not expect.
        expected_digest: :func:`index_digest` of the plan computed from the stored source text.
        stored_digest: :func:`index_digest` of the rows actually stored in the scope.
        drift: Every disagreement, in a deterministic order.
    """

    source_count: int
    expected_count: int
    stored_count: int
    expected_digest: str
    stored_digest: str
    drift: tuple[PassageDrift, ...]

    @property
    def current(self) -> bool:
        """Report whether the stored index equals what a rebuild would write.

        Returns:
            True only when nothing drifted and both digests agree. A digest disagreement with no
            per-boundary drift would mean two rows share one boundary key, which the unique
            constraint forbids, so the two checks agree by construction.
        """
        return not self.drift and self.expected_digest == self.stored_digest


def chunk_source(
    text: str, *, span_offset: int = 0, max_chars: int = MAX_CHUNK_CHARS
) -> tuple[ChunkSpan, ...]:
    """Cut one stored text into the character windows the index stores as passages.

    The rule and why it is deterministic are stated in the module docstring; this function is its
    single implementation.

    Args:
        text: Stored source text exactly as it will be sliced. Line endings are not rewritten here:
            the offset space is the text's own code points.
        span_offset: Code-point offset of ``text[0]`` inside the document it belongs to. Zero for a
            whole stored source text; a caller chunking a window passes the window's own offset.
        max_chars: Character budget of one chunk, in code points; at least one.

    Returns:
        The windows in text order, contiguous and non-overlapping, each holding at least one
        non-whitespace character and no trailing whitespace. A text with no non-whitespace character
        yields no windows, because a blank passage is nothing a citation could quote.

    Raises:
        ValueError: If ``max_chars`` is not positive or ``span_offset`` is negative, which would
            make the recorded offsets disagree with the text they name.
    """
    if max_chars < 1:
        raise ValueError("a chunk budget is at least one character")
    if span_offset < 0:
        raise ValueError("a span offset inside a document is zero or greater")
    length = len(text)
    spans: list[ChunkSpan] = []
    cursor = 0
    while cursor < length:
        # A window never begins with a separator, so no chunk is blank and no character is skipped:
        # the previous window stopped at trailing whitespace, which this step walks over.
        start = cursor
        while start < length and text[start].isspace():
            start += 1
        if start >= length:
            break
        limit = min(start + max_chars, length)
        end = limit if limit == length else _break_before(text, start, limit)
        # Trimming keeps `text == source[span_start:span_end]` true without storing trailing
        # whitespace; the next window skips the same whitespace, so nothing is lost.
        while end > start and text[end - 1].isspace():
            end -= 1
        spans.append(
            ChunkSpan(
                chunk_index=len(spans),
                span_start=start + span_offset,
                span_end=end + span_offset,
                text=text[start:end],
            )
        )
        cursor = end
    return tuple(spans)


def plan_passages(
    source_id: str,
    source_version: int,
    locator: str,
    text: str,
    *,
    max_chars: int = MAX_CHUNK_CHARS,
) -> tuple[PlannedPassage, ...]:
    """Plan every passage of one stored source version.

    Args:
        source_id: ``source:<uuid7>`` identifier of the snapshot the text was stored for.
        source_version: Version of the stored source record the text belongs to; part of each
            chunk's identity and never an input to a boundary.
        locator: The source's own display locator, for example its capture URL.
        text: Stored source text exactly as the record holds it.
        max_chars: Character budget of one chunk, in code points.

    Returns:
        The planned passages in chunk order. Each locator is the source locator with the chunk's
        exact character window appended, so the passage can be traced to the slice it quotes.

    Raises:
        ValueError: If the source identity is empty, the version is not positive, the locator is
            empty, or the budget is not positive.
    """
    spans = chunk_source(text, max_chars=max_chars)
    return tuple(
        PlannedPassage(
            source_id=source_id,
            source_version=source_version,
            locator=f"{locator}#chars={span.span_start}-{span.span_end}",
            span=span,
        )
        for span in spans
    )


def query_terms(text: str) -> tuple[str, ...]:
    """Return the distinct terms one query text contributes to a search, in text order.

    This is the one tokenisation rule of the index: a term is a run of Unicode letters and digits
    with the underscore treated as a separator, casefolded so two spellings of one word are one
    term. It is public because a caller that plans more than one statement needs the same terms the
    expression would quote, and a second tokeniser would let a ranking rule and the index disagree
    about what a query is.

    Args:
        text: Query text as the caller typed it.

    Returns:
        At most :data:`MAX_QUERY_TERMS` distinct casefolded terms, each once, in the order they
        first appear in the text. A text of punctuation or whitespace alone yields no term, so a
        caller can answer without touching the index.
    """
    terms: list[str] = []
    for match in _TERM.finditer(text):
        term = match.group(0)
        # Case folding here keeps two spellings of one term from becoming two ANDed terms; FTS5's
        # own tokenizer folds case as well, so the expression and the index agree.
        folded = term.casefold()
        if folded not in terms:
            terms.append(folded)
        if len(terms) == MAX_QUERY_TERMS:
            break
    return tuple(terms)


def fts_match_expression(text: str) -> str | None:
    """Turn caller-supplied query text into one quoting-only FTS5 MATCH expression.

    The expression is built from tokens of letters and digits only, each wrapped in double quotes
    and joined with ``AND``. FTS5's own operator words (``AND``, ``OR``, ``NOT``, ``NEAR``) are
    therefore ordinary terms, exactly like any other word: caller text is data and never syntax, so
    a query cannot name a column, inject an operator or become a prefix or phrase expression (the
    untrusted-input rule plan §6.6 states for every search surface).

    Args:
        text: Query text as the caller typed it.

    Returns:
        A conjunctive quoted-term expression over :func:`query_terms`, or `None` when the text
        holds no term — a query of punctuation alone matches nothing and is answered without
        touching the index. When the text holds more than :data:`MAX_QUERY_TERMS` distinct terms,
        the first ones are used and the rest are dropped: the bound is stated here so a caller that
        cares can trim its own query, and so one search can never build a statement of unbounded
        size.
    """
    terms = query_terms(text)
    if not terms:
        return None
    return " AND ".join(f'"{term}"' for term in terms)


def index_digest(boundaries: Iterable[PassageBoundary]) -> str:
    """Hash a set of passage boundaries into the value a rebuild is compared by.

    The digest covers the source version, the chunk position, the character window and the chunk's
    own text hash — everything except the identifier and the write timestamp. Two indexes of the
    same authoritative sources therefore share it, whether or not they minted the same identifiers,
    and an index that lost, gained or re-texted a chunk cannot.

    Args:
        boundaries: Boundaries of one scope, in any order.

    Returns:
        Sixty-four lowercase hexadecimal characters of SHA-256 over the boundaries sorted by
        ``(source_id, source_version, chunk_index)``. Sorting is what makes the value independent of
        the order the rows were read in; a duplicate boundary is hashed twice, so a duplicate can
        never hide behind an equal digest.
    """
    canonical = "".join(
        f"{boundary.source_id}\x1f{boundary.source_version}\x1f{boundary.chunk_index}"
        f"\x1f{boundary.span_start}\x1f{boundary.span_end}\x1f{boundary.content_hash}\n"
        for boundary in sorted(boundaries, key=lambda entry: entry.key)
    )
    return hashlib.new(HASH_ALGORITHM, canonical.encode("utf-8")).hexdigest()


@runtime_checkable
class PassageIndex(Protocol):
    """The derived index a retrieval path reads and a developer command rebuilds.

    Implementations must apply the caller's scope inside every statement, must write a passage row
    and its ``passage_fts`` row in one transaction, and must never mint a second identifier for a
    boundary that is already stored.
    """

    def rebuild(self, scope: Scope) -> PassageRebuildReceipt:
        """Rebuild every passage of the authoritative sources visible in one scope.

        The authoritative text is the stored source record, never a caller-supplied string, so a
        rebuild cannot index text no source holds. Identifiers of boundaries that are already stored
        are reused; a boundary that is no longer produced is removed with its index row.

        Args:
            scope: Owner and optional journey whose source versions are re-indexed.

        Returns:
            The receipt with the counts it wrote and the digests before and after.

        Raises:
            NotFoundFailure: Never; an empty scope is a no-op that reports zero sources.
            InvalidDocumentFailure: If a stored source record no longer decodes as the captured
                source document this index reads, or its recorded text hash no longer describes its
                text. Nothing is written.
            ValidationFailure: If the schema refuses a row. The transaction is rolled back, so
                neither the passage rows nor their index rows remain.
        """
        ...

    def verify(self, scope: Scope) -> PassageVerification:
        """Report how the stored index of one scope differs from a rebuild, writing nothing.

        Args:
            scope: Owner and optional journey to compare.

        Returns:
            The drift list and both digests; `PassageVerification.current` is True exactly when the
            stored index already equals what a rebuild would write.
        """
        ...

    def search(self, scope: Scope, query: PassageQuery) -> tuple[PassageRecord, ...]:
        """Return the passages of one scope that match one query, scope-filtered in the statement.

        Args:
            scope: Owner and optional journey the search is authorised for.
            query: Query text, result limit and the sources to exclude.

        Returns:
            Matching passages ordered by relevance and then by source version and chunk position. A
            passage outside the scope, of an excluded source, or whose text is no longer the exact
            slice of a current source version is not returned at all.
        """
        ...

    def read(self, scope: Scope, passage_id: str) -> PassageRecord:
        """Read one passage by identifier inside the caller's scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            passage_id: ``span:<uuid7>`` identifier to read.

        Returns:
            The stored passage, after its content hash was recomputed and matched.

        Raises:
            NotFoundFailure: If no such passage is visible in the scope. A foreign identifier, an
                unknown identifier, one whose source version is no longer current and one whose text
                is no longer the exact slice of its source all raise the identical failure, because
                the statement filters on every one of those rules and no second lookup distinguishes
                them.
            InvalidDocumentFailure: If the stored row no longer describes a valid passage.
        """
        ...

    def delete_source(self, scope: Scope, source_id: str, source_version: int | None = None) -> int:
        """Remove the passages of one source inside one scope, leaving no retrieval behind.

        Args:
            scope: Owner and optional journey whose rows may be removed.
            source_id: ``source:<uuid7>`` identifier whose chunks are removed.
            source_version: Exact version to remove, or `None` for every version of the source.

        Returns:
            The number of passages removed. The X.04 delete trigger removes their index rows in the
            same transaction, so a removed passage is unretrievable immediately afterwards.

        Raises:
            ValueError: If ``source_version`` is given and is not positive.
        """
        ...

    def delete_passage(self, scope: Scope, passage_id: str) -> bool:
        """Remove one passage inside one scope.

        Args:
            scope: Owner and optional journey whose row may be removed.
            passage_id: ``span:<uuid7>`` identifier to remove.

        Returns:
            True when a row was removed, False when the scope holds no such passage — a foreign and
            an unknown identifier are the same answer, for the same D-06 reason `read` states.
        """
        ...


def _break_before(text: str, start: int, limit: int) -> int:
    """Choose where a window that reaches its budget ends, inside the text.

    Args:
        text: Text being chunked.
        start: Offset of the window's first non-whitespace character.
        limit: Offset one past the window's last admissible character; greater than ``start``.

    Returns:
        The last paragraph break inside ``(start, limit)``, else the last whitespace inside it, else
        ``limit`` itself. The choice is a function of the three arguments only, and preferring the
        latest break is what packs whole paragraphs into one chunk while the budget allows.

    Notes:
        Both searches are bounded by ``limit - start``, which is at most ``MAX_CHUNK_CHARS``, so the
        scan cost is the chunk budget rather than the document length.
    """
    paragraph = _last_match_start(_BLANK_LINE, text, start, limit)
    if paragraph is not None:
        return paragraph
    whitespace = _last_match_start(_WHITESPACE, text, start, limit)
    if whitespace is not None:
        return whitespace
    return limit


def _last_match_start(pattern: re.Pattern[str], text: str, start: int, limit: int) -> int | None:
    """Return the start offset of the last match of one pattern inside a half-open window.

    Args:
        pattern: Compiled pattern to scan for.
        text: Text being chunked.
        start: Window start, inclusive.
        limit: Window end, exclusive.

    Returns:
        The start offset of the last match entirely inside ``[start, limit)`` that begins after
        ``start``, or `None` when there is none. Excluding a match at ``start`` keeps the result a
        usable window end: a break at the window's first character would produce an empty chunk.
    """
    found: int | None = None
    for match in pattern.finditer(text, start, limit):
        if match.start() > start:
            found = match.start()
    return found

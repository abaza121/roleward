"""The notebook source-pack lifecycle: facet derivation, coverage, research and frozen versions.

LKRES §3 and §4 define one lifecycle for a lesson's sources. This module implements its first two
steps as the `prepare_source_pack` operation:

1. Derive a small set of observable knowledge facets from the objective and the rubric, not from a
   keyword list (LKRES §4 step 1), and check coverage against the passages the derived index
   actually holds rather than against titles (LKRES §4 step 2).
2. If the current selection lacks a facet, run one bounded public research request for the missing
   facets (LKRES §4 step 3), evaluate what came back (step 6), index the eligible passages (step 7)
   and reassess coverage. A pack is published `ready` only when every facet is covered; otherwise it
   is `limited` with the unresolved facets named, or `blocked` when nothing usable was found (step
   8).

Everything the pack selects comes from the I3.02 index, which remains the one derived passage index:
this module reads passages through `PassageIndex`, never through a second table or a second chunking
rule. It mints no passage identifier and invents no excerpt; a passage the index does not hold
cannot appear in coverage.

The public research request
---------------------------
`PackResearchRequest` deliberately holds eight public fields and nothing else: the objective's
identifier, version and observable action, the rubric criteria, the facet labels to research, public
domain hints, the run budget and the policy marker. There is no field for a candidate, a CV excerpt,
an employer, a private note, a submitted answer or a scope, so private text has nowhere to cross the
port (LKRES §4 step 3; LK-06). `RESEARCH_REQUEST_FIELDS` states the allowlist so a test can
prove the field set rather than trust a comment.

A research source is a candidate, not a fact
--------------------------------------------
`PackResearch` is the replaceable acquisition seam: the committed fixture adapter and the live one
implement the same one-call protocol, so this module never learns which one ran.
`FixturePackResearch` answers a request lexically from the reviewed seed corpus the read-only
fixture loader froze, and `LivePackResearch` asks the configured provider and the safe extractor.
Neither the protocol nor the preparation changes for the other. A candidate carries a
`SourceSnapshot` and, when the source may be read and stored, its exact text. The runtime evaluates
it before use:

* a `METADATA_ONLY` or `UNAVAILABLE` source is recorded with its metadata and no excerpt, and it is
  never stored or indexed, however much text the adapter supplied (IDD §4.3; LKRES §4 step 7);
* text whose SHA-256 does not equal the snapshot's recorded content hash is refused, so a passage
  can never be an adapter's paraphrase of the source;
* an eligible source is captured once through the library port. A second candidate for the same
  identifier with different content is refused, because a captured source has exactly one immutable
  version and a material change is a new snapshot (Engine Spec §3.1).

Coverage is always re-proved by searching the index after capture, so an adapter's claim about a
facet is only a hint. A source that matched no indexed passage covers nothing.

Reuse, refresh and exclusions
-----------------------------
A current pack is reused without research whenever this request's own inputs are unchanged,
whatever the pack's status: the same policy, the same activity, the same objective identifier and
version, the same notebook exclusions, the same derived facet labels and every passage the pack
cites still readable. `limited` and `blocked` are normal outcomes of a narrow objective, so they are
returned exactly as stored, with the coverage as currently assessed reported beside them; a status
or a coverage that moved is a report, not a different request. Reuse decides *this is the same
request*, never *this pack is good enough*, so the selected snapshots and the current coverage are
deliberately not compared here: re-researching them belongs to the learner's explicit
`research_again`, which skips reuse and spends one bounded run. Otherwise a refresh writes a new
version of the same `pack:<uuid7>` identifier and keeps the previous version readable, so an old
citation still resolves against the version it was validated for (LKRES §3; Engine Spec §3.1). A
learner exclusion is recorded on the pack, passed to every index search and never deleted from the
library, so a historical citation stays addressable while `citation_availability` reports the honest
unavailable state for teaching.

The notebook selection revision
-------------------------------
`select_notebook_sources` is the module's second operation. LKRES §5 makes it "owner-approved
selection/exclusion, expected version" and LKRES §6 keeps an explicitly deselected source excluded,
so the operation writes one new version of the journey's one notebook row from one request:

* both lists are the selection *after* the revision, the same meaning they have on
  `LearningNotebook`, and both are written together by one `commit_notebook`. One call therefore
  adds a source and drops another in the same commit, no reader observes half a revision, and a
  refused write leaves the stored version exactly as it was;
* the selected and excluded sets are disjoint at every version, because the request, the stored
  payload and the returned revision all restate that rule. A repeated identifier is refused rather
  than deduplicated, so one decision is never counted twice;
* the commit is guarded by the version the caller read. A stale `expected_notebook_version` is the
  typed `STALE_VERSION` refusal naming both versions, and a first revision is refused when the
  journey already has a notebook, so one journey never holds two;
* the pack versions the notebook already pins travel into the new version unchanged. The operation
  is handed no passage index, no research adapter and no pack read, so a selection cannot prepare,
  refresh or re-index a pack.

`notebooks` keeps one row per journey and an optimistic version rather than a per-version document,
so a previous notebook version is not a stored document: the revision names the version it replaced
(`previous_version`), and what stays readable is the immutable pack version and the settled source
text that version pinned, which is exactly what a citation names (LKRES §3: a lesson references a
frozen pack version). An exclusion removes the source from every future retrieval, because the pack
preparation and the retrieval that follows it read the same stored exclusions, while the pack
version, its passages and the settled source text stay readable: `citation_availability` then
reports the honest unavailable-but-addressable state for a historical citation instead of resolving
it to other text.

What this module deliberately does not do
-----------------------------------------
The pack lifecycle does not open a connection, run SQL, read a clock of its own, fetch a URL, call a
model or import an adapter: storage is behind `NotebookLibrary`, retrieval behind `PassageIndex`,
acquisition behind `PackResearch`. Choosing which pack a notebook should pin belongs to the lesson
card, so a selection carries the pinned pack versions forward instead of re-resolving them;
persisting a `ResearchRun` needs a record type the schema does not have yet (L2 owns the run
store), so the run travels in the preparation result and its identifier is listed on the pack.
`version_conflicts` and `unresolved_questions` are left empty because no specification gives this
step a conflict detector or a question set; inventing one here would be policy, and the frozen
contracts already carry both fields for the card that owns them.

Query planning: the model proposes, the runtime approves
--------------------------------------------------------
`plan_research_queries` is the module's one model-facing operation. D-25 keeps the search itself
outside the model: the planner sees only public objective, rubric, facet, technology, domain and
budget fields, and returns public query text with its facet, rationale, domain hint, source kind and
priority. The runtime refuses a URL, an email address or a private field marker, refuses a facet the
round did not raise, deduplicates by casefolded whitespace-normalised text, caps the batch at nine
queries and records the duplicates and truncation. One schema or semantic repair is permitted; a
second refusal is a limited record. `plan_follow_up_queries` runs the one permitted follow-up from
the recomputed coverage report's facet statuses and public result titles only. The approved plan is
a returned record, so a caller can show exactly what the system looked for; the model never
receives a page, a result body or a credential, and this operation takes no search provider.

Retrieval: ranking, budgets and the context manifest
----------------------------------------------------
`retrieve_passages` is the module's third operation. LKRES §4 fixes both the order and the duties:
filter by scope before the search and again before the context is built, resolve the lexical query,
dedup, enforce version applicability, reserve the passage allotment, keep the mandatory rubric and
contradicting evidence, and record a per-turn manifest naming every passage offered and every
candidate left out.

* One scope-filtered search per query term answers both retrieval bands. FTS5's expression is
  conjunctive, so a query of three terms would return only passages holding all three; querying the
  terms one at a time (with the same `query_terms` tokenisation the expression uses) lets a passage
  holding two of three rank above one holding a single term, while the index still applies owner,
  journey, exclusion and current-version rules inside every statement.
* The frozen pack's own selection is the first band and every other eligible source the learner has
  not excluded is the second, so the lesson's approved evidence outranks material added later (LKRES
  §4 retrieval order).
* `RetrievalMode.SELECTED_ONLY` narrows both the search and the screening to the learned selection,
  so a turn cannot broaden the library silently (LKRES §6).
* A candidate outside the authorised scope, outside the selection, of a source that may not be
  shown, of a version the objective does not target, or of a span or text already offered never
  reaches the context; each becomes a `ContextOmission` naming its reason.
* Ranking is total and deterministic: mandatory rubric evidence, then contradicting evidence, then
  the pack band, then the number of query terms the passage holds, then an exact target-version
  match, then source, version and offset order.
* Budgets are enforced, never overshot: a passage is admitted only when its estimated tokens fit the
  passage allotment and its manifest line fits the manifest allotment, so a `ContextManifest` can
  always name exactly what the model was offered. A passage that does not fit becomes an omission
  with its reason, and a mandatory or contradicting passage says so in that omission rather than
disappearing.

Ranking and manifest construction are pure: `build_context_manifest` takes the scope, the request
and the candidate set as arguments, reads no store, reads no clock and calls no model.
`retrieve_passages` is the thin seam that performs the searches and hands the candidates over. Token
costs are a documented lexical estimate rather than a provider tokenizer (no tokenizer is a
dependency), so an allocation is reproducible on every machine and deliberately errs high for prose.

Live search: one mode switch, one seam, an honest limited outcome
-----------------------------------------------------------------
`LivePackResearch` is the live `PackResearch`: it turns the request's public facet labels into
`PublicSearchQuery` values, asks the configured `SearchProvider` for hits, and hands the highest
ranked permitted locators to the `ContentExtractor`, which pins a snapshot, exact text and exact
spans. It imports two engine ports and nothing else, so `prepare_source_pack` stays transport-free
while a composition root supplies the concrete free composite, the optional Brave adapter and the
HTML extractor.

* **The mode is explicit and closed.** `prepare_source_pack` takes `search_mode` and refuses an
  unknown value with `POLICY_REJECTED`; `fixture` uses the injected fixture adapter and never
  consults the live one, and `live` uses only the live adapter. There is no fallback in either
  direction, because a silent fallback would make a fixture-only run look like a live one.
* **A query contains only public curriculum text.** The query text and its topic label are the
  request's own facet labels, which are already the public allowlist; the request has no field for a
  CV, an employer, a note or an answer, so no private value can reach a provider (LKRES §4 step 3).
* **Provenance is recorded per discovery.** `DiscoveredHit` keeps the concrete provider, the
  provider family, the public query, the provider's own rank, the discovery title, the canonical
  locator and the authority hint, so a reviewer can see what was looked for and what came back.
  `DiscoveryRefusal` records a rate limit, a quota, a malformed body or a refused fetch with the
  closed reason that caused it.
* **Only permitted passages are indexed.** The rights and hash rules below decide which extracted
  text becomes a captured source; a metadata-only or refused source keeps its card and no excerpt,
  and nothing is indexed from text the runtime did not accept.
* **Every evaluated source is a card with a state.** `SourceCard` says whether a card is `live`
  (discovered by this run and selected), `selected` (an existing library source the pack selects),
  `discovered` (found but not evidence) or `limited` (metadata kept because no excerpt may exist).

Private notebook sources: preview, confirm, then index
------------------------------------------------------
`admit_notebook_source` is the module's admission operation for learner-supplied notebook material.
The I1 preview path extracts and scans the material in the application layer; this operation takes
the resolved `NotebookPreview` and a `NotebookConfirmation` and does the three things the engine
owns:

* **The confirmation is bound to the preview.** The confirmation names the preview handle and the
  previewed content hash and carries no text field of its own, so the only text that can be stored
  is the text the learner was shown. A missing handle, another handle or a hash that no longer
  describes the preview is a typed refusal that writes nothing.
* **The snapshot is a private notebook upload.** The kind is the fixed `notebook_upload` value,
  never a caller-chosen string, and the ingestion service records it as `journey_private`, readable
  and permitted by construction. The preview hash, edited flag and retained-page answer travel
  beside the text as `CapturedPreviewLineage`, so a reload still reports the preview the text came
  from. Because the confirmed content is the previewed content, `edited` is always false here: an
  edit is a second preview and a second confirmation, not an edited confirmation.
* **The index changes only after the commit.** One `ingest_source` commit runs first and one
  `PassageIndex.rebuild` runs after it, so a refusal leaves neither a source nor a passage, and no
  passage can exist for material that was never confirmed. The rebuild is the I3.02 rule: it cuts
  passages from the stored source text, never from a caller's string, and it is idempotent, so a
  replayed confirmation rewrites nothing.

The operation writes no log line, keeps no preview state and reaches no model, network or parser:
the preview already ran behind the I1 gates and this module only reads the value it produced. A
`NotebookPreview` proves its own invariants (normalised text, matching hash, page locators that
reconstruct the text), so the admission cannot store a preview that disagrees with itself.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol, cast, runtime_checkable

from roleward.engine.contracts.enums import CoverageState, ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.ids import (
    ActivityId,
    NoteId,
    ObjectiveId,
    PackId,
    PlanId,
    RunId,
    SourceId,
    SpanId,
    is_canonical_id,
    is_instance_id,
    normalise_canonical_id,
)
from roleward.engine.contracts.notebook import (
    Citation,
    CitationValidationState,
    CoverageFacet,
    CoverageReport,
    LearningNotebook,
    LessonSourcePack,
    LessonSourcePackStatus,
    NotebookNote,
    NotebookNoteList,
    NotebookNoteVersion,
    NotebookSelectionRevision,
    OmissionKind,
    PassageOrigin,
    ResearchBudget,
    ResearchErrorState,
    ResearchRun,
    SourceAuthority,
    SourceEvaluation,
    SourceEvaluationDecision,
    unknown_usage,
)
from roleward.engine.contracts.planning import LearningObjective, Rubric
from roleward.engine.contracts.research import (
    MAX_QUERY_RATIONALE_CHARS,
    MAX_QUERY_TEXT_CHARS,
    MAX_RESEARCH_DOMAIN_CHARS,
    MAX_RESEARCH_FACET_CHARS,
    MAX_RESEARCH_QUERIES_PER_RUN,
    MAX_SOURCE_TYPE_CHARS,
    RESEARCH_QUERY_POLICY_VERSION,
    RESEARCH_QUERY_TASK,
    ProposedResearchQuery,
    ResearchQueryDropReason,
    ResearchQueryPlanStatus,
    ResearchQueryProposal,
    ResearchQueryRepairState,
    proposal_digest,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    CapturedPreviewLineage,
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    SourceVisibility,
    normalise_content_hash,
    normalise_source_text,
)
from roleward.engine.library.citations import validate_citation
from roleward.engine.ports.extract import (
    ContentExtractor,
    ExtractionError,
    ExtractionRequest,
)
from roleward.engine.ports.model_gateway import (
    MAX_EXTRACTION_CONTEXT_TOKENS,
    MAX_EXTRACTION_OUTPUT_TOKENS,
    MAX_SCHEMA_REPAIRS,
    GenerationLimits,
    ModelGateway,
    ModelResult,
)
from roleward.engine.ports.passages import (
    PassageIndex,
    PassageQuery,
    PassageRebuildReceipt,
    PassageRecord,
    chunk_source,
    is_passage_id,
    query_terms,
)
from roleward.engine.ports.search import (
    MAX_QUERY_CHARS,
    MAX_RESULTS_PER_QUERY,
    MAX_TOPICS_PER_RUN,
    PublicSearchQuery,
    SearchProvider,
    SearchProviderName,
    SearchRequest,
    canonicalise_search_url,
    provider_priority,
)
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
)
from roleward.engine.runtime.errors import (
    PermissionFailure,
    ProviderFailure,
    RolewardError,
    ValidationFailure,
)
from roleward.engine.runtime.ingestion import (
    ConfirmedSourceSubmission,
    IngestedSource,
    SourceIngestionService,
)
from roleward.engine.runtime.input_text import (
    NormalisedText,
    PrivateInputText,
    normalise_input_text,
)

#: Selection policy version this implementation records on every pack it writes.
#:
#: LKRES §3 makes the policy version part of a pack, so a later change to the facet rule, the
#: coverage threshold or the reuse rule cannot silently reinterpret a stored pack. Bumping it is how
#: such a change is announced.
PACK_SELECTION_POLICY_VERSION: Final[str] = "source-policy:pack-v1"

#: Version of the public research request shape (`PackResearchRequest`).
#:
#: A new public field is a new way for content to cross the acquisition port, so it is a policy
#: version event rather than an incidental edit, exactly as the topic-acquisition port states.
PACK_RESEARCH_POLICY_VERSION: Final[str] = "pack-research:v1"

#: Fields a public pack-research request may carry (LKRES §4 step 3; LK-06).
#:
#: `objective_action` belongs to the objective and `policy_version` is the policy marker, so the set
#: is exactly "objective, rubric criteria, facet labels, domain hints and budget" with no field
#: for a candidate, CV, employer, note, answer or scope.
RESEARCH_REQUEST_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "objective_id",
        "objective_version",
        "objective_action",
        "rubric_criteria",
        "facet_labels",
        "domain_hints",
        "budget",
        "policy_version",
    }
)

#: Longest facet label this derivation keeps, in characters, before it truncates at a word boundary.
#:
#: A facet is a short observable statement a learner could check, not a paragraph copied from a
#: rubric; the bound also keeps the research request's topic labels search-shaped.
MAX_FACET_CHARS: Final[int] = 96

#: Shortest token that can be a significant facet term, in characters.
MIN_TERM_CHARS: Final[int] = 3

#: Most facet terms one search plan uses, matching the number of terms an FTS expression may carry.
MAX_FACET_TERMS: Final[int] = 8

#: Most passages one facet keeps as evidence.
MAX_COVERAGE_PASSAGES: Final[int] = 8

#: Fraction of a facet's significant terms a passage must hold to cover the facet, as a ratio.
#:
#: Three fifths is a lexical heuristic, not a semantic judgement: it is the documented rule this
#: policy version implements, and the pack records the policy version so a stricter or looser rule
#: is a new policy rather than a changed answer for an existing pack. A facet with fewer than two
#: terms requires all of them.
COVERAGE_TERM_NUMERATOR: Final[int] = 3
COVERAGE_TERM_DENOMINATOR: Final[int] = 5

#: Most public domain hints one research request may carry.
MAX_DOMAIN_HINTS: Final[int] = 3

#: Longest public domain hint, in characters.
MAX_DOMAIN_HINT_CHARS: Final[int] = 48

#: Largest private note this module stores, in UTF-8 bytes.
#:
#: Plan §7.3 and D-42 bound a note at 8 KiB. The bound is on the encoded bytes rather than on the
#: code points, because a note is stored exactly as the learner wrote it and the storage cost of
#: the text is its byte length: a note of a thousand four-byte characters is a quarter of a
#: megabyte of stored payload, and counting characters would let it through. A note over this bound
#: is refused and never truncated, because a silently shortened note would store text the learner
#: did not write.
MAX_NOTE_TEXT_BYTES: Final[int] = 8 * 1024

#: Instructional verbs a criterion usually opens with. They describe the assessment, not the facet.
_INSTRUCTION_VERBS: Final[frozenset[str]] = frozenset(
    {
        "applies",
        "apply",
        "cites",
        "cite",
        "defines",
        "define",
        "demonstrates",
        "demonstrate",
        "describes",
        "describe",
        "discusses",
        "discuss",
        "distinguishes",
        "distinguish",
        "explains",
        "explain",
        "gives",
        "give",
        "identifies",
        "identify",
        "lists",
        "list",
        "maps",
        "map",
        "measures",
        "measure",
        "names",
        "name",
        "outlines",
        "outline",
        "proposes",
        "propose",
        "propagates",
        "propagate",
        "recognises",
        "recognizes",
        "reuses",
        "reuse",
        "shows",
        "show",
        "states",
        "state",
    }
)

#: Function words that carry no facet evidence. The list is deliberately short and generic.
_STOP_WORDS: Final[frozenset[str]] = frozenset(
    {
        "about",
        "after",
        "again",
        "all",
        "also",
        "and",
        "another",
        "any",
        "are",
        "before",
        "being",
        "both",
        "but",
        "can",
        "could",
        "did",
        "does",
        "doing",
        "done",
        "during",
        "each",
        "every",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "into",
        "its",
        "just",
        "may",
        "might",
        "more",
        "most",
        "must",
        "not",
        "only",
        "one",
        "other",
        "our",
        "over",
        "own",
        "per",
        "rather",
        "same",
        "shall",
        "should",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "three",
        "they",
        "this",
        "those",
        "through",
        "two",
        "under",
        "very",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)

#: A leading instructional verb, optionally followed by the connective that introduces the facet.
_LEADING_VERB: Final[re.Pattern[str]] = re.compile(
    r"^(?:"
    + "|".join(sorted((re.escape(verb) for verb in _INSTRUCTION_VERBS), key=len, reverse=True))
    + r")\b(?:\s+(?:why|when|how|that|the|a|an)\b)?\s*",
    re.IGNORECASE,
)

#: Where the first observable clause ends: a semicolon or a connective that starts a second claim.
_CLAUSE_BREAK: Final[re.Pattern[str]] = re.compile(
    r"(?:;|\s+and\s+(?:what|how|why|where|which)\s+|\s+instead\s+of\s+|\s+rather\s+than\s+"
    r"|\s+so\s+that\s+|,\s+(?:for\s+example|e\.g\.|including|such\s+as)\s+)",
    re.IGNORECASE,
)

#: A trailing connector or function word left behind by a clause break.
_TRAILING_CONNECTIVE: Final[re.Pattern[str]] = re.compile(
    r"(?:[\s,;:.\-]+(?:and|but|or|that|which|where|when|with|to|of|for|the|a|an))?[\s,;:.\-]*$"
)

#: One word of a facet label or a passage, with internal apostrophes and hyphens kept together.
_WORD: Final[re.Pattern[str]] = re.compile(r"[^\W_]+(?:['\-][^\W_]+)*")

#: A control character, which no public label, criterion or hint may carry.
_CONTROL_CHARACTER: Final[re.Pattern[str]] = re.compile(r"[\x00-\x1f\x7f]")

#: Version of the ranking, budgeting and context-manifest policy this module implements.
#:
#: LKRES §9 makes the retrieval policy part of a cache key, and I3.06 stores the manifest with the
#: turn it grounded. Bumping this value is how a change to the ranking order, the token estimate or
#: the omission rule is announced, so a rebuilt manifest can be told apart from the one a turn used.
RETRIEVAL_POLICY_VERSION: Final[str] = "retrieval:context-v1"

#: Code points one estimated token stands for.
#:
#: No provider tokenizer is a dependency, so the budget must be computed from the text itself. Four
#: code points per token is the usual conservative prose ratio: it errs high for English prose and
#: low for dense code, and it is a stable, documented bound rather than a provider measurement.
TOKEN_CHARS: Final[int] = 4

#: Most passages one manifest may keep, whatever the passage allotment allows.
#:
#: A turn reads at most a few screens of source text, and LKRES §4 splits the 1,200-token knowledge
#: share into 400 graph/concept and 800 passage tokens; an unbounded list of tiny passages would
#: satisfy a token budget while burying the answer in fragments.
MAX_MANIFEST_PASSAGES: Final[int] = 16

#: Passages one query term may contribute to the candidate set.
#:
#: Retrieval runs one statement per term, so this bounds what one turn reads: at most
#: `MAX_QUERY_TERMS` statements of this many rows each are merged, and only ranked candidates are
#: ever listed.
MAX_CANDIDATES_PER_TERM: Final[int] = 12

#: Manifest tokens always left for the omission list, whatever the passage allotment allows.
#:
#: LKRES §4 and T24 forbid a silent omission, so the manifest must always be able to name what it
#: left out. The worst case measured for the summarised form is one line per `OmissionKind`, about
#: fifty estimated tokens each, so this reserve holds all four with room to spare and the manifest
#: can always be written.
OMISSION_RESERVE_TOKENS: Final[int] = 220

#: Smallest manifest allotment this policy can honour: the omission reserve plus one entry.
MIN_MANIFEST_TOKENS: Final[int] = OMISSION_RESERVE_TOKENS + 100

#: One version number, for example `3`, `3.11` or `3.11.2`.
_VERSION_NUMBER: Final[re.Pattern[str]] = re.compile(r"\d+(?:\.\d+)*")

#: Longest safe sentence one `DiscoveryRefusal` detail may carry, in characters.
MAX_REFUSAL_DETAIL_CHARS: Final[int] = 320

#: Applicability a live extraction states when the request names no target version.
#:
#: `PackResearchRequest` carries no technology version in policy `pack-research:v1`, and inventing
#: one from a page's own text would let the extractor claim a version the curriculum never approved.
#: A live source therefore states that it applies independently of a version, which LKRES §4.1
#: teaches with that caveat (D-15).
LIVE_SOURCE_APPLICABILITY: Final[str] = "version-independent"

#: Safe text every unknown search-mode refusal carries; it names the rule, never the supplied value.
UNKNOWN_SEARCH_MODE_MESSAGE: Final[str] = (
    "a pack search mode is 'fixture' or 'live'; any other value is not a documented mode, so the "
    "preparation is refused instead of guessing which adapter to call"
)

#: Safe text a live preparation without a live research adapter carries.
MISSING_LIVE_RESEARCH_MESSAGE: Final[str] = (
    "a live pack preparation needs the configured live research adapter; without one the run would "
    "have to fall back to fixtures, which would report a live pack nothing fetched"
)


class PackSearchMode(StrEnum):
    """How one `prepare_source_pack` call reaches public sources (D-23; card SEARCH.03).

    It is closed on purpose. `fixture` reads the committed corpus and no socket; `live` asks the
    configured `SearchProvider` and fetches through the `ContentExtractor`. The two never substitute
    for each other, because a silent fallback would present a fixture pack as a live one.

    Attributes:
        FIXTURE: The injected fixture research adapter only; it makes no network call.
        LIVE: The injected live research adapter only; it is bounded by the request's budget.
    """

    FIXTURE = "fixture"
    LIVE = "live"


def resolve_pack_search_mode(mode: str | PackSearchMode) -> PackSearchMode:
    """Resolve one configured search mode, refusing anything outside the closed pair.

    Args:
        mode: `ROLEWARD_SEARCH_MODE` as the composition root read it, or a member of
            `PackSearchMode` when the caller already resolved it.

    Returns:
        The matching member. `fixture` is the default the settings model provides, so a process that
        configured nothing never reaches a provider.

    Raises:
        PermissionFailure: With `POLICY_REJECTED` when the value is not a documented mode. The
            refusal carries the field name and never the supplied text, which is operator input and
            therefore not something an error may echo.
    """
    if type(mode) is PackSearchMode:
        return mode
    try:
        return PackSearchMode(mode.strip())
    except ValueError as error:
        raise PermissionFailure(
            ErrorCode.POLICY_REJECTED,
            UNKNOWN_SEARCH_MODE_MESSAGE,
            details={"field": "search_mode"},
        ) from error


class SourceCard(StrEnum):
    """What one evaluated source is on the pack's source panel (LKRES §3 `SourceEvaluation`).

    The four states are the card vocabulary the card's UI reads. They are derived from facts the
    preparation proved, never chosen for presentation: a card is `live` only because this run
    discovered, fetched and selected it, and `limited` only because no excerpt may exist.

    Attributes:
        LIVE: Discovered by this preparation's live run and selected into the pack from indexed
            evidence.
        SELECTED: A captured library source the pack selects; the preparation did not discover it.
        DISCOVERED: Discovered by search but contributing no coverage, so the card is offered and
            not selected.
        LIMITED: Discovered and evaluated, but metadata only: its rights, access state or content
            hash refused an excerpt, so the card states the reason and cites nothing.
    """

    LIVE = "live"
    SELECTED = "selected"
    DISCOVERED = "discovered"
    LIMITED = "limited"


class NotebookLibrary(Protocol):
    """The scoped storage a source-pack preparation needs.

    The adapter owns the SQL; the engine receives typed values only. Every method takes the caller's
    `Scope` first and must apply it inside the statement it runs.
    """

    def source_records(self, scope: Scope) -> tuple[CapturedSourceRecord, ...]:
        """Return the captured sources visible in one scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.

        Returns:
            The current captured source documents, ordered deterministically by identifier.
        """
        ...

    def store_source(
        self, scope: Scope, record: CapturedSourceRecord, *, created_at: datetime
    ) -> bool:
        """Capture one researched source, reusing an identical stored record.

        Args:
            scope: Owner and journey the source is scoped to.
            record: Snapshot metadata and the exact text that will be indexed.
            created_at: Commit timestamp supplied by the operation's clock.

        Returns:
            True when a new record was written, False when the identical document was already
            stored.

        Raises:
            InvalidDocumentFailure: If the identifier is stored with different content. A captured
                source has one immutable version, so a material change is a new snapshot rather
                than a rewrite.
        """
        ...

    def packs(self, scope: Scope) -> tuple[LessonSourcePack, ...]:
        """Return the current source-pack versions visible in one scope.

        Args:
            scope: Owner and journey the caller is authorised for.

        Returns:
            The current pack payloads, ordered deterministically by pack identifier.
        """
        ...

    def commit_pack(
        self,
        scope: Scope,
        pack: LessonSourcePack,
        *,
        expected_version: int | None,
        created_at: datetime,
    ) -> int:
        """Commit one new pack version under its own identifier.

        Args:
            scope: Owner and journey the pack is scoped to.
            pack: Validated pack payload whose `version` is the row version it must be stored as.
            expected_version: Version the caller read before building this pack, or `None` to
                create the identifier.
            created_at: Commit timestamp supplied by the operation's clock.

        Returns:
            The committed version, equal to `pack.version`.

        Raises:
            ConflictFailure: If the stored version differs from `expected_version`.
            InvalidDocumentFailure: If the stored row version would differ from `pack.version`.
        """
        ...

    def notebook_exclusions(self, scope: Scope) -> tuple[SourceId, ...]:
        """Return the snapshot identifiers the learner excluded for this journey.

        Args:
            scope: Owner and journey-scoped authorisation; a pack is always prepared for a journey.

        Returns:
            The excluded snapshot identifiers, in stored order and without duplicates. A journey
            with no notebook row returns an empty tuple.
        """
        ...

    def current_notebook(self, scope: Scope) -> StoredNotebook | None:
        """Read the one notebook row of a journey with the version it carries.

        Args:
            scope: Owner and journey-scoped authorisation.

        Returns:
            The stored selection and its optimistic version, or `None` when this scope holds no
            notebook row. A journey that does not exist and a journey of another owner return the
            same `None`, so a read is never an existence oracle (D-06).

        Raises:
            ValueError: If the scope names no journey; a notebook belongs to exactly one journey.
            InvalidDocumentFailure: If the stored row does not decode as a `LearningNotebook`
                beside a positive version.
        """
        ...

    def commit_notebook(
        self,
        scope: Scope,
        notebook: LearningNotebook,
        *,
        expected_version: int | None,
        created_at: datetime,
    ) -> int:
        """Commit one new version of the journey's notebook row in one transaction.

        Args:
            scope: Owner and journey the notebook is scoped to.
            notebook: The whole revised selection; its selected and excluded sets are written
                together, so a caller cannot commit half a revision.
            expected_version: Version the caller read, or `None` when it asserts the journey has no
                notebook yet.
            created_at: Commit timestamp supplied by the operation's clock.

        Returns:
            The committed version: `1` for a first revision, otherwise `expected_version + 1`.

        Raises:
            ConflictFailure: If the stored version differs from `expected_version`, including a
                first revision for a journey that already has a notebook. Both versions travel in
                the details and nothing is written.
            NotFoundFailure: If the journey is not visible in the scope, so no notebook can be
                created for it, or if a snapshot the revision names is not a captured source this
                caller's owner and journey scope holds. A snapshot another journey captured and a
                snapshot nothing holds raise the identical failure, so a selection cannot disclose
                whether an identifier exists elsewhere (D-06/T22); nothing is written.
            InvalidDocumentFailure: If a stored notebook row or a held source row no longer decodes.
            ValueError: If the scope names no journey, the payload names another journey, or
                `created_at` is naive.
        """
        ...

    def stored_note(self, scope: Scope, note_id: NoteId) -> StoredNote:
        """Read one stored private note with the version it carries.

        A note is a versioned `note:<uuid7>` record, not a column of the notebook row, so this is a
        scoped record read rather than a notebook read. It exists on the library because the notes
        operations read a note the same way they read a notebook: through the one adapter that owns
        the scope predicates and the record codec.

        Args:
            scope: Owner and journey-scoped authorisation.
            note_id: `note:<uuid7>` identifier to read.

        Returns:
            The stored note beside its current version.

        Raises:
            NotFoundFailure: If the identifier is not a note this caller's owner and journey scope
                holds. A note of another owner, another journey and an unknown identifier raise the
                identical failure, so a read is never an existence oracle (D-06/T22).
            InvalidDocumentFailure: If the stored row does not decode as a `NotebookNote` beside a
                positive version.
            ValueError: If the scope names no journey; a note belongs to exactly one journey.
        """
        ...

    def notes(self, scope: Scope) -> tuple[StoredNote, ...]:
        """Return the private notes this scope's journey holds, newest first.

        The order is the stored commit instant, which is row metadata rather than a note field, so
        the adapter owns it: a note carries no timestamp of its own and this read must not invent
        one. Each identifier appears once, because it names the current version of one note.

        Args:
            scope: Owner and journey-scoped authorisation.

        Returns:
            One entry per stored note, newest first. A journey with no notes returns an empty
            tuple, and a note removed with its journey is simply absent.

        Raises:
            ValueError: If the scope names no journey; a note belongs to exactly one journey.
            InvalidDocumentFailure: If a stored note row no longer decodes as a `NotebookNote`
                beside a positive version.
        """
        ...

    def reference_exists(self, scope: Scope, reference: str) -> bool:
        """Report whether one optional reference a note names is held inside the scope.

        A note may point at a source or an objective. Both are records the store already holds, so
        the question is a scoped existence check rather than a second lookup path: the answer is
        `False` for a reference another owner or another journey holds and for one nothing holds,
        which is what keeps a save from being an existence oracle (D-06/T22).

        Args:
            scope: Owner and journey-scoped authorisation.
            reference: `source:<uuid7>` or `objective:<slug>` value the note names.

        Returns:
            True only when this scope's owner and journey hold a record with that identifier.

        Raises:
            ValueError: If the scope names no journey; a note belongs to exactly one journey.
            InvalidDocumentFailure: If the matched row does not decode as its record type.
        """
        ...

    def commit_note(
        self,
        scope: Scope,
        note: NotebookNote,
        *,
        expected_version: int | None,
        notebook: LearningNotebook | None,
        expected_notebook_version: int | None,
        created_at: datetime,
    ) -> int:
        """Commit one note version and, when given, the notebook version that references it.

        The two writes are one commit, in one transaction, because a note the notebook does not
        reference would be unreachable through the panel it was written for, and a notebook
        referencing a note nothing stores would be a dangling reference. Either both rows land or
        neither does.

        Args:
            scope: Owner and journey the note belongs to.
            note: The note payload to store. A create and an update carry the same payload shape;
                the version is the row's, never the payload's.
            expected_version: Version the caller read, or `None` when it asserts the note does not
                exist yet. A stale expectation is refused rather than overwritten.
            notebook: The notebook payload whose `note_ids` must reference this note, or `None` when
                the journey does not need a new notebook version for this save.
            expected_notebook_version: Version of the notebook row `notebook` replaces. It is
                required exactly when `notebook` is given: a notebook write without the version it
                replaces would overwrite a revision the learner has not seen.
            created_at: Commit timestamp supplied by the operation's clock.

        Returns:
            The committed note version: `1` for a create, otherwise `expected_version + 1`.

        Raises:
            ConflictFailure: If the stored version differs from `expected_version`, including a
                create for an identifier that already holds a version, or if the notebook moved on
                from `expected_notebook_version`. Both versions travel in the details and nothing is
                written.
            NotFoundFailure: If the journey is not visible in the scope, or a snapshot or objective
                reference the note names is not one this scope holds.
            InvalidDocumentFailure: If a stored row no longer decodes, or the committed version
                disagrees with the version the payload was built for.
            ValueError: If the scope names no journey, the note names another journey, the notebook
                payload and its expected version disagree about being present, or `created_at` is
                naive.
        """
        ...


@runtime_checkable
class PackResearch(Protocol):
    """The replaceable public research adapter a pack preparation calls.

    Two implementations exist: the committed fixture adapter, which answers from the synthetic seed
    corpus and opens no socket, and `LivePackResearch`, which asks the configured search provider
    and the safe extractor. Both implement this one method, so `prepare_source_pack` never learns
    which one ran and the mode is the composition root's decision.
    """

    def research(self, request: PackResearchRequest, /) -> PackResearchResult:
        """Answer one bounded public research request for the missing facets.

        Args:
            request: Public-safe objective, rubric, facet, domain and budget fields only.

        Returns:
            The candidate sources and the provider provenance of the run.

        Raises:
            RolewardError: When the adapter cannot answer. A provider failure or an exhausted budget
                becomes an honest, non-ready pack with a recorded error state; nothing is invented.
        """
        ...


@dataclass(frozen=True, slots=True)
class LivePackResearch:
    """The live `PackResearch`: public facet queries in, pinned permitted sources out (D-23).

    The run is bounded by the request's own `ResearchBudget`, and every bound is a hard stop: at
    most `max_queries` public queries (never more than the port's per-run topic cap), at most
    `max_results_per_query` results each, and at most `max_fetched_sources` extractions. A search
    failure, a rate limit or a refused fetch is recorded as a `DiscoveryRefusal` plus the `limited`
    error state and never retried here, so a 429 cannot become a retry loop.

    The query plan is the request's own facet labels. That is deliberate: the labels are public
    curriculum text, the request has no field for private content, and a plan derived from them
    cannot carry a CV excerpt, an employer, a note or an answer (LKRES §4 step 3; LK-06).

    Attributes:
        provider: Configured search family: the keyless free composite or the optional Brave
            adapter. The credential, when there is one, lives inside that adapter and never here.
        extractor: Safe content extractor that fetches one approved locator and pins its text and
            exact spans.
        new_source_id: Authority that mints the `source:<uuid7>` identifier of each extraction, so
            identity stays application-owned and this adapter creates no authoritative record.
        applicability: Version statement recorded on every snapshot this adapter extracts.
    """

    provider: SearchProvider
    extractor: ContentExtractor
    new_source_id: Callable[[], SourceId]
    applicability: str = LIVE_SOURCE_APPLICABILITY

    def __post_init__(self) -> None:
        """Prove the adapter was given one provider, one extractor and a source authority.

        Raises:
            ValueError: If the provider or extractor does not satisfy its port, the identifier
                authority is not callable, or the applicability statement is blank.
        """
        if not isinstance(cast(object, self.provider), SearchProvider):
            raise ValueError("a live research adapter reads one SearchProvider")
        if not isinstance(cast(object, self.extractor), ContentExtractor):
            raise ValueError("a live research adapter reads one ContentExtractor")
        if not callable(self.new_source_id):
            raise ValueError(
                "a live research adapter mints snapshot identifiers through a callable"
            )
        if not self.applicability.strip():
            raise ValueError("a live research adapter states the applicability it records")

    @property
    def family(self) -> str:
        """Return the provider family name this adapter was configured with.

        Returns:
            The family value, for example `free_composite`, which every provenance record names.
        """
        return self.provider.name.value

    @property
    def provider_label(self) -> str:
        """Return the run-level provider label recorded on the research run.

        Returns:
            `live:<family>`, so a run record distinguishes a live run from a fixture one without a
            second flag on the frozen `ResearchRun` contract.
        """
        return f"live:{self.family}"

    def research(self, request: PackResearchRequest, /) -> PackResearchResult:
        """Search the public queries, fetch the best hits and return what may be indexed.

        Args:
            request: Public-safe request whose facet labels become the query plan and whose budget
                bounds every query, result and fetch.

        Returns:
            The extracted candidates with their discovery provenance, every hit the search saw and
            every refusal, with unknown usage because a search response reports no token or cost
            figure (T30).

        Raises:
            ValueError: If the request is not a `PackResearchRequest`, a provider answers a query it
                was not asked, or an extractor returns a source for another snapshot identifier.
        """
        if type(request) is not PackResearchRequest:
            raise ValueError("a live research run reads one PackResearchRequest")
        budget = request.budget
        hits, refusals, error_states = self._search(request)
        ranked = _ranked_hits(hits)
        selected = ranked[: budget.max_fetched_sources]
        # Every ranked hit is a discovery; only the first `max_fetched_sources` were fetched, so a
        # card can say what was found and what was actually read.
        discoveries = tuple(
            replace(hit, fetched=position < len(selected))
            for position, (hit, _facets) in enumerate(ranked)
        )
        candidates: list[ResearchCandidate] = []
        for hit, facets in selected:
            snapshot_id = self.new_source_id()
            if not is_instance_id(snapshot_id) or not snapshot_id.startswith("source:"):
                raise ValueError(
                    "the source identifier authority must mint source:<uuid7> identifiers"
                )
            try:
                extracted = self.extractor.extract(
                    ExtractionRequest(
                        locator=hit.canonical_url,
                        snapshot_id=snapshot_id,
                        applicability=self.applicability,
                    )
                )
            except ExtractionError as error:
                # A refused fetch is a limited outcome, not a failed operation: the other hits and
                # the facets they cover are still offered, and the reason stays recorded.
                refusals.append(
                    DiscoveryRefusal(
                        provider=hit.provider,
                        family=self.family,
                        query=hit.query,
                        canonical_url=hit.canonical_url,
                        reason=error.kind.value,
                        detail=error.message,
                    )
                )
                error_states.append(ResearchErrorState.LIMITED)
                continue
            if extracted.snapshot.id != snapshot_id:
                raise ValueError("the extractor returned a snapshot for another identifier")
            if extracted.text is not None and (
                len(extracted.text.encode("utf-8")) > budget.max_extracted_bytes_per_source
            ):
                # The run's own byte budget is narrower than the extractor's D-24 ceiling, so text
                # over it is refused here rather than stored past what the request allowed.
                refusals.append(
                    DiscoveryRefusal(
                        provider=hit.provider,
                        family=self.family,
                        query=hit.query,
                        canonical_url=hit.canonical_url,
                        reason="extracted_bytes_over_budget",
                        detail=(
                            "the extracted text exceeds the run's per-source byte budget, so no "
                            "part of it is stored or indexed"
                        ),
                    )
                )
                error_states.append(ResearchErrorState.BUDGET_EXHAUSTED)
                continue
            candidates.append(
                ResearchCandidate(
                    snapshot=extracted.snapshot,
                    text=extracted.text,
                    authority=hit.authority,
                    matched_facets=facets,
                    provenance=replace(hit, fetched=True),
                )
            )
        return PackResearchResult(
            provider=self.provider_label,
            sources=tuple(candidates),
            usage=unknown_usage(),
            error_states=tuple(dict.fromkeys(error_states)),
            discoveries=discoveries,
            refusals=tuple(refusals),
        )

    def _search(
        self, request: PackResearchRequest
    ) -> tuple[
        list[tuple[DiscoveredHit, tuple[str, ...]]],
        list[DiscoveryRefusal],
        list[ResearchErrorState],
    ]:
        """Run one bounded public search per researched facet and collect what came back.

        Args:
            request: Request whose facet labels are the query plan and whose budget bounds it.

        Returns:
            Every hit paired with the facet labels that found it, the refusals of the search, and
            the recoverable error states the search ended in. A hit found by two facets is one
            entry whose label tuple names both, so coverage cannot be credited twice.
        """
        refusals: list[DiscoveryRefusal] = []
        error_states: list[ResearchErrorState] = []
        by_locator: dict[str, tuple[DiscoveredHit, tuple[str, ...]]] = {}
        for query in self._queries(request):
            outcome = self.provider.search(query)
            if outcome.query != query.text:
                raise ValueError("a search provider answered a query it was not asked")
            for hit in outcome.results:
                recorded = DiscoveredHit(
                    provider=hit.provider.value,
                    family=self.family,
                    query=hit.query,
                    rank=hit.rank,
                    title=hit.title,
                    canonical_url=hit.url,
                    authority=hit.authority,
                )
                existing = by_locator.get(hit.url)
                facets = (query.topic,) if existing is None else (*existing[1], query.topic)
                by_locator[hit.url] = (recorded, tuple(dict.fromkeys(facets)))
            for limit in outcome.limits:
                refusals.append(
                    DiscoveryRefusal(
                        provider=limit.provider.value,
                        family=self.family,
                        query=outcome.query,
                        reason=limit.reason.value,
                        detail=(
                            "the provider returned no usable result for this public query "
                            f"({limit.reason.value}), so the facets it would have covered stay "
                            "unresolved"
                        ),
                    )
                )
                error_states.append(ResearchErrorState.LIMITED)
        return list(by_locator.values()), refusals, error_states

    def _queries(self, request: PackResearchRequest) -> tuple[PublicSearchQuery, ...]:
        """Turn the request's public facet labels into the bounded public query plan.

        Args:
            request: Public request whose labels and budget bound the plan.

        Returns:
            At most `max_queries` queries, each with the facet label as both topic and text, and
            each asking for at most the per-query result cap. The batch is validated through
            `SearchRequest` before a provider sees it, so an impossible plan is a typed refusal
            rather than a quietly narrowed run.

        Raises:
            SearchRequestError: If the batch would exceed the port's topic or per-topic caps, which
                cannot happen for a validated request and budget.
        """
        budget = request.budget
        limit = min(budget.max_results_per_query, MAX_RESULTS_PER_QUERY)
        cap = min(len(request.facet_labels), budget.max_queries, MAX_TOPICS_PER_RUN)
        queries = tuple(
            PublicSearchQuery(topic=label, text=label, limit=limit)
            for label in request.facet_labels[:cap]
        )
        SearchRequest(queries=queries)
        return queries


def _ranked_hits(
    hits: Sequence[tuple[DiscoveredHit, tuple[str, ...]]],
) -> list[tuple[DiscoveredHit, tuple[str, ...]]]:
    """Order the hits a run may fetch, best first, deterministically.

    Args:
        hits: Hits in search order, each with the facet labels that found it.

    Returns:
        One entry per canonical locator ordered by authority tier, then the documented provider
        priority, then the provider's own rank and finally the locator, so two runs that saw the
        same hits fetch the same pages in the same order.
    """
    by_locator: dict[str, tuple[DiscoveredHit, tuple[str, ...]]] = {}
    for hit, facets in hits:
        existing = by_locator.get(hit.canonical_url)
        if existing is None:
            by_locator[hit.canonical_url] = (hit, facets)
            continue
        merged = tuple(dict.fromkeys((*existing[1], *facets)))
        by_locator[hit.canonical_url] = (existing[0], merged)
    return sorted(
        by_locator.values(),
        key=lambda entry: (
            0 if entry[0].authority is SourceAuthority.PRIMARY else 1,
            provider_priority(_provider_name(entry[0].provider)),
            entry[0].rank,
            entry[0].canonical_url,
        ),
    )


def _provider_name(value: str) -> SearchProviderName:
    """Resolve one recorded provider value back to its closed member for ordering.

    Args:
        value: `DiscoveredHit.provider` value, already validated as non-empty text.

    Returns:
        The matching `SearchProviderName` member.

    Raises:
        ValueError: If the value is not a documented source provider, which an adapter may only
            produce by building a hit this module never accepted.
    """
    try:
        return SearchProviderName(value)
    except ValueError as error:
        raise ValueError("a discovered hit names a documented source provider") from error


#: Provider label a fixture research run records on its `ResearchRun` and `PackResearchResult`.
#:
#: It names the committed corpus rather than a search family, so a run record distinguishes a
#: fixture preparation from a live one without a second flag on the frozen contract.
FIXTURE_RESEARCH_PROVIDER: Final[str] = "fixture:i2-i4-seed-corpus"


@dataclass(frozen=True, slots=True)
class CorpusSource:
    """One committed corpus source the fixture research adapter may propose.

    The source is the reviewed repository data of `evaluations/scenarios/i2-i4`, loaded once by the
    read-only fixture loader and handed to the adapter by the composition root. It is immutable: a
    snapshot version, its identifier and the exact text are the citations a fixture pack will pin,
    so none of them may be rewritten while a run reads them.

    Attributes:
        snapshot: Snapshot metadata the reviewed corpus pinned, including the exact `version` a
            citation resolves against.
        text: Exact source text as the loader decoded it, with line endings normalised once.
    """

    snapshot: SourceSnapshot
    text: str

    def __post_init__(self) -> None:
        """Prove the record pairs one snapshot with non-empty, already-normalised text.

        Raises:
            ValueError: If the snapshot is not a `SourceSnapshot`, the text is not a string, or it
                carries only whitespace. Each is a corpus-loading defect rather than a run outcome.
        """
        if type(self.snapshot) is not SourceSnapshot:
            raise ValueError("a corpus source carries one SourceSnapshot")
        if type(self.text) is not str:
            raise ValueError("a corpus source carries the exact text the loader decoded")
        normalised = normalise_source_text(self.text)
        if not normalised.strip():
            raise ValueError("a corpus source carries non-empty exact text")
        object.__setattr__(self, "text", normalised)


@dataclass(frozen=True, slots=True)
class _FacetRule:
    """One requested facet label compiled into the lexical rule coverage is re-proved with.

    Attributes:
        label: Public facet label exactly as the request named it.
        terms: Significant casefolded terms of the label.
        required: How many of those terms a passage must hold to cover the facet.
    """

    label: str
    terms: tuple[str, ...]
    required: int


@dataclass(frozen=True, slots=True)
class _CandidateOffering:
    """One corpus source paired with the facets its exact text covers.

    Attributes:
        source: Corpus record the candidate is built from.
        labels: Requested facet labels the text covers, in request order.
        score: Sum of the term counts its best chunk holds, used only for deterministic ranking.
    """

    source: CorpusSource
    labels: tuple[str, ...]
    score: int


@dataclass(frozen=True, slots=True)
class FixturePackResearch:
    """The committed fixture `PackResearch`: reviewed corpus answers in, pinned sources out.

    It reads no file, opens no socket, calls no model and keeps no state between calls. The corpus
    it answers from is supplied once by the composition root, which loads it through the read-only
    fixture loader (`roleward.dev.fixtures.research_corpus`) from the frozen `i2-i4` scenario; a
    failed or absent corpus therefore fails at composition instead of fabricating a source at
    request time.

    Matching is the runtime's own lexical rule, not a second ranking: a requested facet is covered
    by a source when one chunk of its exact text holds at least the same share of the facet's
    significant terms that `_assess_facet` requires after indexing. The adapter reports only facts
    it can prove from the bytes it proposes, and coverage itself is re-proved by the runtime from
    the rebuilt index.

    Rights are applied before a candidate exists. A source that may not be read or may show only
    metadata is never proposed, so the adapter adds nothing to the library that the runtime would
    have to refuse, and only a permitted, available source's exact text can be indexed.

    Attributes:
        sources: Reviewed corpus sources, each once, ordered deterministically by snapshot
            identifier so two runs over one corpus propose the same candidates.
        provider: Run-level provenance label recorded on the research run.
    """

    sources: tuple[CorpusSource, ...]
    provider: str = FIXTURE_RESEARCH_PROVIDER

    def __post_init__(self) -> None:
        """Prove the adapter was given one distinct, non-empty corpus of typed sources.

        Raises:
            ValueError: If the corpus is empty, a member is not a `CorpusSource`, two members share
                a snapshot identifier, a snapshot is not positive-versioned, or the provider label
                is blank. Each is a composition defect rather than a research outcome.
        """
        if not self.sources:
            raise ValueError("a fixture research adapter holds at least one corpus source")
        identities: set[str] = set()
        for source in self.sources:
            if type(source) is not CorpusSource:
                raise ValueError("a fixture research corpus holds CorpusSource values")
            if source.snapshot.id in identities:
                raise ValueError("a fixture research corpus names each snapshot once")
            identities.add(source.snapshot.id)
            if source.snapshot.version < 1:
                raise ValueError(
                    "a corpus source pins the positive version its citation resolves against"
                )
        if not self.provider.strip():
            raise ValueError("a fixture research adapter names the provider it used")

    def research(self, request: PackResearchRequest, /) -> PackResearchResult:
        """Answer one public request from the reviewed corpus, within its own budget.

        Args:
            request: Public-safe request whose facet labels are the only research input. It carries
                eight public fields and no field for a candidate, a CV, an employer, a note or an
                answer, so no private text has anywhere to cross this port.

        Returns:
            The candidates the corpus covers, each proposing the snapshot version and exact text
            the fixture froze, capped at the run's `max_fetched_sources`; the fixture provider
            label; and unknown usage, because no search or model spent anything. No discovery is
            reported: no provider was asked, and a fixture candidate has no search response behind
            it.

        Raises:
            ValueError: If the request is not exactly a `PackResearchRequest` or the class's field
                set drifted from `RESEARCH_REQUEST_FIELDS`. Both are boundary defects: a subclass
                could smuggle a private field past the allowlist, and a drift would let a new
                private field reach an adapter without review.
        """
        if type(request) is not PackResearchRequest:
            raise ValueError("a fixture research run reads one PackResearchRequest")
        field_names = frozenset(field.name for field in fields(PackResearchRequest))
        if field_names != RESEARCH_REQUEST_FIELDS:
            raise ValueError(
                "the research request carries exactly the public fields the policy allowlists"
            )
        rules = tuple(
            _FacetRule(
                label=label,
                terms=terms,
                required=_required_terms(len(terms)),
            )
            for label, terms in ((label, _facet_terms(label)) for label in request.facet_labels)
        )
        offerings = [
            offering
            for source in self.sources
            if _proposable(source)
            for offering in _offerings(source, rules)
        ]
        # The cap is the request's own budget, and it is applied before any candidate is built so a
        # fixture run spends exactly what its caller declared and never more.
        selected = sorted(
            offerings,
            key=lambda entry: (
                -len(entry.labels),
                -entry.score,
                entry.source.snapshot.id,
            ),
        )[: request.budget.max_fetched_sources]
        return PackResearchResult(
            provider=self.provider,
            sources=tuple(
                ResearchCandidate(
                    snapshot=entry.source.snapshot,
                    text=entry.source.text,
                    authority=SourceAuthority.PRIMARY,
                    matched_facets=entry.labels,
                )
                for entry in sorted(selected, key=lambda item: item.source.snapshot.id)
            ),
            usage=unknown_usage(),
        )


def _proposable(source: CorpusSource) -> bool:
    """Report whether one corpus source may be proposed as indexable text.

    Args:
        source: Corpus record the adapter read.

    Returns:
        True only for a source that may be read and redistributed. A metadata-only or unreadable
        source is skipped here rather than proposed and dropped later, so the adapter cannot hand
        the runtime text that a rights rule forbids from ever being indexed.
    """
    return (
        source.snapshot.access_state is SourceAccessState.AVAILABLE
        and source.snapshot.reuse_policy is SourceReusePolicy.PERMITTED
    )


def _offerings(source: CorpusSource, rules: Sequence[_FacetRule]) -> tuple[_CandidateOffering, ...]:
    """Match one corpus source's exact text against the requested facets.

    Args:
        source: Corpus record whose text is scored.
        rules: Requested facet rules, in request order.

    Returns:
        One offering when at least one requested facet is covered, otherwise none. The score is the
        sum of the per-facet best term counts, so a source that covers more of the request ranks
        above one that covers less, and the snapshot identifier breaks the remaining ties.
    """
    words_by_chunk = tuple(_passage_words(chunk.text) for chunk in chunk_source(source.text))
    labels: list[str] = []
    score = 0
    for rule in rules:
        best = max(
            (
                sum(1 for term in rule.terms if _term_present(term, words))
                for words in words_by_chunk
            ),
            default=0,
        )
        if best >= rule.required:
            labels.append(rule.label)
            score += best
    if not labels:
        return ()
    return (_CandidateOffering(source=source, labels=tuple(labels), score=score),)


@dataclass(frozen=True, slots=True)
class PackPreparationRequest:
    """One approved activity's pack request, already resolved by the application.

    The plan and activity do not travel inside the `LessonSourcePack`; they identify the approved
    plan version the activity was read from, so a later plan revision cannot be prepared against a
    pack whose objective version has moved (LKRES §3).

    Attributes:
        plan_id: `plan:<uuid7>` approved plan the activity belongs to.
        plan_version: Exact approved plan version the activity was read from.
        activity_id: `activity:<uuid7>` activity the pack is prepared for.
        objective: The objective the pack teaches, at the version coverage is computed against.
        rubric: The frozen rubric of the activity, or `None` when the rubric is not frozen yet. A
            rubric adds one facet per criterion; I3.05 freezes it before an attempt.
        domain_hints: Public domain hints passed to research, for example `backend`. They narrow the
            public search scope and never carry private text.
        budget: Bounds of the one research run this preparation may spend.
        research_again: The learner's explicit request to research again. False reuses a current
            pack whose inputs match and starts no research; True skips reuse, so the preparation
            researches the facets the current coverage leaves unresolved and commits a new version.
    """

    plan_id: PlanId
    plan_version: int
    activity_id: ActivityId
    objective: LearningObjective
    rubric: Rubric | None = None
    domain_hints: tuple[str, ...] = ()
    budget: ResearchBudget = field(default_factory=ResearchBudget)
    research_again: bool = False

    def __post_init__(self) -> None:
        """Prove the request names one activity and one objective version consistently.

        Raises:
            ValueError: If the plan version is not positive, the rubric judges another activity than
                the request's, a rubric is given without a frozen version, the objective is not a
                `LearningObjective`, a domain hint is not public-safe, the budget is not a
                `ResearchBudget`, or the reuse override is not a boolean. Each is a caller defect
                rather than a learner outcome.
        """
        if type(self.plan_version) is not int or self.plan_version < 1:
            raise ValueError("a plan version is a positive integer")
        if type(self.research_again) is not bool:
            raise ValueError("a pack request states whether to research again as a boolean")
        if type(self.objective) is not LearningObjective:
            raise ValueError("a pack request carries one LearningObjective")
        if self.rubric is not None:
            if type(self.rubric) is not Rubric:
                raise ValueError("a rubric must be a Rubric contract record")
            if self.rubric.activity_id != self.activity_id:
                raise ValueError(
                    "the rubric must judge the activity the pack is prepared for; a rubric of "
                    "another activity would derive facets no lesson of this activity is checked on"
                )
        if type(self.budget) is not ResearchBudget:
            raise ValueError("a pack request carries one ResearchBudget")
        object.__setattr__(self, "domain_hints", _public_labels(self.domain_hints, "domain hints"))
        if len(self.domain_hints) > MAX_DOMAIN_HINTS:
            raise ValueError(f"a research request carries at most {MAX_DOMAIN_HINTS} domain hints")
        if any(len(label) > MAX_DOMAIN_HINT_CHARS for label in self.domain_hints):
            raise ValueError(
                f"a domain hint is at most {MAX_DOMAIN_HINT_CHARS} characters; a longer one is "
                "not a public domain label"
            )
        if self.objective.version < 1:
            raise ValueError("an objective version is positive")


@dataclass(frozen=True, slots=True)
class PackResearchRequest:
    """One public-safe research request for the facets a pack could not cover.

    The field set is the whole privacy boundary. LKRES §4 step 3 forbids candidate names, CV
    excerpts, employer-private material, private notes and submitted answers in a research request,
    and this type has nowhere to put one. `RESEARCH_REQUEST_FIELDS` names the allowlist so a test
    can prove the boundary with the dataclass's own field set.

    Attributes:
        objective_id: `objective:<slug>` identifier of the objective being taught.
        objective_version: Exact objective version coverage was computed against.
        objective_action: Public observable action of the objective, as curriculum text.
        rubric_criteria: Public rubric statements, in rubric order, without an identifier.
        facet_labels: The unresolved facet labels this run researches, each once.
        domain_hints: Public domain labels that narrow the search.
        budget: Bounds of this run; `facet_labels` never exceeds its missing-topic count.
        policy_version: Acquisition policy the request was written against.
    """

    objective_id: str
    objective_version: int
    objective_action: str
    rubric_criteria: tuple[str, ...]
    facet_labels: tuple[str, ...]
    domain_hints: tuple[str, ...] = ()
    budget: ResearchBudget = field(default_factory=ResearchBudget)
    policy_version: str = PACK_RESEARCH_POLICY_VERSION

    def __post_init__(self) -> None:
        """Prove the request is public, non-empty and inside the research budget.

        Raises:
            ValueError: If a required public field is blank or shaped like private content, a facet
                label repeats or exceeds the budget, or the policy version is not the implemented
                one.
        """
        _require_public_text(self.objective_id, "objective_id")
        _require_public_text(self.objective_action, "objective_action")
        if type(self.objective_version) is not int or self.objective_version < 1:
            raise ValueError("a research objective version is a positive integer")
        criteria = _public_labels(self.rubric_criteria, "rubric_criteria")
        labels = _public_labels(self.facet_labels, "facet_labels")
        if not labels:
            raise ValueError("a research request names at least one unresolved facet")
        if len(set(label.casefold() for label in labels)) != len(labels):
            raise ValueError("a research request names each facet label once")
        if type(self.budget) is not ResearchBudget:
            raise ValueError("a research request carries one ResearchBudget")
        if len(labels) > self.budget.max_missing_topics:
            raise ValueError(
                f"a research request covers at most {self.budget.max_missing_topics} missing "
                "facets; a longer batch would exceed the budget it declares"
            )
        if self.policy_version != PACK_RESEARCH_POLICY_VERSION:
            raise ValueError("a research request must declare the implemented policy version")
        object.__setattr__(self, "rubric_criteria", criteria)
        object.__setattr__(self, "facet_labels", labels)
        object.__setattr__(self, "domain_hints", _public_labels(self.domain_hints, "domain_hints"))


@dataclass(frozen=True, slots=True)
class DiscoveredHit:
    """One public search hit, with the provenance a reviewer needs to check where it came from.

    It is discovery evidence and never a quotation: the title and the snippet stay in the search
    response, and only the extractor's pinned text may be cited (LKRES §4 step 2). Every field is a
    normalised provider value, so two runs over one provider answer describe a hit identically.

    Attributes:
        provider: Concrete allowlisted provider that found the page, for example `mdn`; never the
            composite, because a composite relays hits and does not claim one.
        family: Provider family the run was configured with, for example `free_composite`.
        query: Public query text the hit answered. It is one of the request's own facet labels.
        rank: The provider's own 1-based position of this hit for that query.
        title: Discovery title as the provider published it.
        canonical_url: Canonical locator of the page, which equals its own canonical form.
        authority: Authority hint the provider gave, used for ranking and never as a truth claim.
        fetched: True when this preparation handed the locator to the extractor.
    """

    provider: str
    family: str
    query: str
    rank: int
    title: str
    canonical_url: str
    authority: SourceAuthority
    fetched: bool = False

    def __post_init__(self) -> None:
        """Prove the hit names real providers, a public query and a canonical locator.

        Raises:
            ValueError: If a provider or family name is blank, the query is not public-safe single-
                line text inside its ceiling, the rank is outside 1..`MAX_RESULTS_PER_QUERY`, the
                title is blank, the authority is not a member, the locator is not canonical, or
                `fetched` is not a boolean. Each case is an adapter defect rather than an outcome.
        """
        for value, field_name in (
            (self.provider, "provider"),
            (self.family, "family"),
            (self.title, "title"),
        ):
            if not value.strip():
                raise ValueError(f"a discovered hit names a non-empty {field_name}")
        if self.title != " ".join(self.title.split()):
            raise ValueError("a discovered hit title is single-spaced provider text")
        _require_public_text(self.query, "query")
        if len(self.query) > MAX_QUERY_CHARS:
            raise ValueError(
                f"a discovered hit records a public query of at most {MAX_QUERY_CHARS} characters"
            )
        if type(self.rank) is not int or not 1 <= self.rank <= MAX_RESULTS_PER_QUERY:
            raise ValueError(
                "a discovered hit records the provider's 1-based rank inside the per-query cap"
            )
        if type(self.authority) is not SourceAuthority:
            raise ValueError("a discovered hit records one SourceAuthority hint")
        if canonicalise_search_url(self.canonical_url) != self.canonical_url:
            raise ValueError("a discovered hit records a canonical search locator")
        if type(self.fetched) is not bool:
            raise ValueError("a discovered hit states whether it was fetched as a boolean")


@dataclass(frozen=True, slots=True)
class DiscoveryRefusal:
    """One hit or query the run could not turn into a source, with its closed reason.

    A limited run is reported through these records rather than through a silent gap: a rate
    limit, an exhausted quota, a malformed body or a refused fetch each stays visible with the
    provider and public query it belongs to, so a pack can say what was not reached.

    Attributes:
        provider: Provider that refused, or the concrete provider of a hit whose fetch was refused.
        family: Provider family the run was configured with.
        query: Public query the refusal belongs to.
        canonical_url: Canonical locator of the refused page, or `None` when the refusal happened
            before any hit existed (a rate limit or quota answer).
        reason: Closed reason: a `SearchLimitReason` or `ExtractionRefusal` value.
        detail: Safe sentence naming the rule that refused; it never quotes a locator, header or
            document, and never carries provider text.
    """

    provider: str
    family: str
    query: str
    reason: str
    detail: str
    canonical_url: str | None = None

    def __post_init__(self) -> None:
        """Prove the refusal names its providers, a public query and a non-empty reason.

        Raises:
            ValueError: If a name, the reason or the detail is blank, the query is not public-safe,
                the locator is not canonical, or the detail runs past a readable sentence ceiling.
        """
        for value, field_name in (
            (self.provider, "provider"),
            (self.family, "family"),
            (self.reason, "reason"),
            (self.detail, "detail"),
        ):
            if not value.strip():
                raise ValueError(f"a discovery refusal names a non-empty {field_name}")
        _require_public_text(self.query, "query")
        if len(self.detail) > MAX_REFUSAL_DETAIL_CHARS:
            raise ValueError(
                f"a discovery refusal detail is at most {MAX_REFUSAL_DETAIL_CHARS} characters"
            )
        if self.canonical_url is not None and (
            self.canonical_url != canonicalise_search_url(self.canonical_url)
        ):
            raise ValueError("a discovery refusal records a canonical locator, or none at all")


@dataclass(frozen=True, slots=True)
class ResearchCandidate:
    """One source a research adapter offers for the facets it was asked about.

    It is a candidate because nothing about it is authoritative until the runtime has checked its
    rights, its text hash and the indexed passages it produces.

    Attributes:
        snapshot: Snapshot metadata the adapter proposes. Its identifier is used verbatim.
        text: Exact full text of the source when it may be read and stored, otherwise `None`. The
            runtime drops text for a `METADATA_ONLY` or `UNAVAILABLE` source rather than trusting
            the adapter's reading of the rights.
        authority: Primary or secondary tier the adapter assessed (LKRES §4 step 6). It is a
            ranking input, never a correctness claim.
        matched_facets: Facet labels the adapter believes this source addresses. Each must be one of
            the requested labels; coverage itself is re-proved from the index.
        applicable_technology_ids: Canonical technologies the source applies to, or empty when the
            adapter states none.
        provenance: Where a live adapter's discovery came from: provider, family, public query,
            provider rank, discovery title and canonical locator. `None` for a fixture candidate,
            which has no search response behind it.
    """

    snapshot: SourceSnapshot
    text: str | None
    authority: SourceAuthority
    matched_facets: tuple[str, ...]
    applicable_technology_ids: tuple[str, ...] = ()
    provenance: DiscoveredHit | None = None

    def __post_init__(self) -> None:
        """Prove the candidate is a typed, non-empty offering.

        Raises:
            ValueError: If the snapshot is not a `SourceSnapshot`, the authority is not its
                declared member, the text is empty, a facet label or technology identifier is
                blank, or the provenance is not a `DiscoveredHit`. Text that contradicts the rights
                is accepted here and dropped by the runtime, because dropping is the rule this seam
                must prove.
        """
        if type(self.snapshot) is not SourceSnapshot:
            raise ValueError("a research candidate carries one SourceSnapshot")
        if type(self.authority) is not SourceAuthority:
            raise ValueError("a research candidate names one SourceAuthority")
        if self.text is not None and not self.text:
            raise ValueError("a research candidate carries its exact text, or no text at all")
        if self.provenance is not None and type(self.provenance) is not DiscoveredHit:
            raise ValueError("a research candidate records a DiscoveredHit, or no provenance")
        object.__setattr__(
            self, "matched_facets", _public_labels(self.matched_facets, "matched_facets")
        )
        object.__setattr__(
            self,
            "applicable_technology_ids",
            _public_labels(self.applicable_technology_ids, "applicable_technology_ids"),
        )


@dataclass(frozen=True, slots=True)
class PackResearchResult:
    """What one bounded public research run returned, with its provenance.

    Attributes:
        provider: Search or extraction provider the run used, for provenance (LKRES §5).
        sources: Candidate sources, each once by snapshot identifier.
        usage: Measured provider usage, or the unknown record when nothing was measured (T30).
        error_states: Recoverable states the run ended in, each once (LKRES §9).
        discoveries: Every hit the run saw, fetched or not, each once per provider, query and
            locator, so a reviewer can see what was found as well as what was kept.
        refusals: Every query or fetch the run could not turn into a source, with its closed reason.
    """

    provider: str
    sources: tuple[ResearchCandidate, ...] = ()
    usage: Usage = field(default_factory=unknown_usage)
    error_states: tuple[ResearchErrorState, ...] = ()
    discoveries: tuple[DiscoveredHit, ...] = ()
    refusals: tuple[DiscoveryRefusal, ...] = ()

    def __post_init__(self) -> None:
        """Prove the result is typed, distinct and honest about its usage.

        Raises:
            ValueError: If a source is not a candidate, two sources share a snapshot identifier, the
                provider is blank, the usage is not a `Usage`, an error state repeats or is not its
                declared member, a discovery repeats or is not a `DiscoveredHit`, or a refusal is
                not a `DiscoveryRefusal`.
        """
        identities: set[str] = set()
        for source in self.sources:
            if type(source) is not ResearchCandidate:
                raise ValueError("a research result holds ResearchCandidate values")
            if source.snapshot.id in identities:
                raise ValueError("a research result names each candidate snapshot once")
            identities.add(source.snapshot.id)
        if not self.provider.strip():
            raise ValueError("a research result names the provider it used")
        if type(self.usage) is not Usage:
            raise ValueError("a research result carries one Usage record")
        for state in self.error_states:
            if type(state) is not ResearchErrorState:
                raise ValueError("a research error state is a ResearchErrorState member")
        if len(set(self.error_states)) != len(self.error_states):
            raise ValueError("a research result records each error state once")
        seen_hits: set[tuple[str, str, str]] = set()
        for hit in self.discoveries:
            if type(hit) is not DiscoveredHit:
                raise ValueError("a research result holds DiscoveredHit values")
            key = (hit.provider, hit.query, hit.canonical_url)
            if key in seen_hits:
                raise ValueError("a research result records each discovered hit once")
            seen_hits.add(key)
        for refusal in self.refusals:
            if type(refusal) is not DiscoveryRefusal:
                raise ValueError("a research result holds DiscoveryRefusal values")


@dataclass(frozen=True, slots=True)
class DerivedFacet:
    """One observable facet derived from the objective or rubric, with its lexical terms.

    Attributes:
        label: Short, normalised facet statement. It is what the pack and the research request name.
        terms: Significant casefolded terms of the label, in label order, at most
            `MAX_FACET_TERMS`. They are the lexical rule coverage is measured with, never a claim
            that the words are the meaning.
    """

    label: str
    terms: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EvaluatedSource:
    """One source the preparation assessed, with everything a reviewer must be able to check.

    Attributes:
        snapshot: Snapshot metadata: version, applicability, access state and reuse policy.
        evaluation: The `SourceEvaluation` record: authority, relevance, applicable technologies,
            licence review, decision and reasons (LKRES §3).
        stored: Whether the source is in the captured source library after this preparation.
        excerpt_available: Whether an indexed passage of this source may be shown. It is False for a
            `METADATA_ONLY` or `UNAVAILABLE` source and for text refused by its hash.
        coverage_passage_ids: Indexed passages of this source that evidence a facet, each once.
        card: Which source-panel state this card is in (LKRES §3; card SEARCH.03).
        provenance: Where a live discovery came from, or `None` for a library source the preparation
            did not discover.
    """

    snapshot: SourceSnapshot
    evaluation: SourceEvaluation
    stored: bool
    excerpt_available: bool
    coverage_passage_ids: tuple[SpanId, ...] = ()
    card: SourceCard = SourceCard.SELECTED
    provenance: DiscoveredHit | None = None

    def __post_init__(self) -> None:
        """Prove the evaluation reviews the snapshot beside it and its flags are coherent.

        Raises:
            ValueError: If the evaluation names another snapshot, a passage repeats, an excerpt is
                claimed for a source that is not stored, the card is not a `SourceCard`, a selected
                card claims a discovery, a live card carries no discovery or cannot show its
                excerpt, or a limited card claims one. Metadata-only sources legitimately stay
                unstored and excerpt-free.
        """
        if self.evaluation.snapshot_id != self.snapshot.id:
            raise ValueError("an evaluated source's evaluation names the snapshot beside it")
        if len(set(self.coverage_passage_ids)) != len(self.coverage_passage_ids):
            raise ValueError("an evaluated source lists each coverage passage once")
        if self.excerpt_available and not self.stored:
            raise ValueError("an excerpt is only available for a stored source")
        if type(self.card) is not SourceCard:
            raise ValueError("an evaluated source names one SourceCard state")
        if self.provenance is not None and type(self.provenance) is not DiscoveredHit:
            raise ValueError("an evaluated source records a DiscoveredHit, or no provenance")
        if self.card is SourceCard.SELECTED and self.provenance is not None:
            raise ValueError(
                "a selected card is a source in the pack's own selection, so it carries no "
                "discovery provenance"
            )
        if self.card is SourceCard.LIVE and self.provenance is None:
            raise ValueError("a live card names the live discovery it came from")
        if self.card is SourceCard.LIVE and not (self.stored and self.excerpt_available):
            raise ValueError("a live card is a captured source whose permitted excerpt is indexed")
        if self.card is SourceCard.LIMITED and self.excerpt_available:
            raise ValueError(
                "a limited card keeps metadata only, so it never claims an available excerpt"
            )


@dataclass(frozen=True, slots=True)
class SourcePackPreparation:
    """The outcome of one `prepare_source_pack` call: the frozen pack and its evidence.

    Attributes:
        pack: The committed or reused `LessonSourcePack` version, with its coverage and status.
        facets: Facets the objective and rubric derived, in derivation order.
        sources: Every source the preparation assessed or selected, in identifier order.
        research_run: The one bounded research run this call made, or `None` when it reused a pack
            or the library was already adequate. It is the record that proves no research happened
            on a reuse; a reused pack keeps the run identifiers of the version it was committed
            with, which record the history of that version rather than this call.
        reused: True when the current pack was written for this exact request and no version was
            written.
        library_source_count: Captured sources the scope held before the preparation captured any
            researched source.
        search_mode: Which research seam this preparation used; `fixture` contacted nothing.
        discoveries: Every hit this preparation's research run saw, fetched or not, each once.
        refusals: Every query or fetch the run could not turn into a source, with its closed reason.
    """

    pack: LessonSourcePack
    facets: tuple[DerivedFacet, ...]
    sources: tuple[EvaluatedSource, ...]
    research_run: ResearchRun | None
    reused: bool
    library_source_count: int
    search_mode: PackSearchMode = PackSearchMode.FIXTURE
    discoveries: tuple[DiscoveredHit, ...] = ()
    refusals: tuple[DiscoveryRefusal, ...] = ()

    def __post_init__(self) -> None:
        """Prove the report agrees with the pack it publishes.

        Raises:
            ValueError: If no facet was derived, a facet or source repeats, the pack's coverage does
                not name exactly the derived facets in order, a reused preparation claims a research
                run, the pack's research-run references disagree with the run beside it, the search
                mode is not a `PackSearchMode`, a discovery repeats, or a refusal is not a
                `DiscoveryRefusal`.
        """
        if not self.facets:
            raise ValueError("a prepared pack names the facets it was checked against")
        labels = tuple(facet.label for facet in self.facets)
        if len(set(labels)) != len(labels):
            raise ValueError("a prepared pack derives each facet label once")
        if type(self.search_mode) is not PackSearchMode:
            raise ValueError("a prepared pack records the search mode it was prepared under")
        if tuple(entry.facet for entry in self.pack.coverage.facets) != labels:
            raise ValueError(
                "a prepared pack reports one coverage entry per derived facet, in order"
            )
        identities = [source.snapshot.id for source in self.sources]
        if len(set(identities)) != len(identities):
            raise ValueError("a prepared pack evaluates each source once")
        for hit in self.discoveries:
            if type(hit) is not DiscoveredHit:
                raise ValueError("a prepared pack reports DiscoveredHit discoveries")
        if len({(hit.provider, hit.query, hit.canonical_url) for hit in self.discoveries}) != len(
            self.discoveries
        ):
            raise ValueError("a prepared pack reports each discovered hit once")
        for refusal in self.refusals:
            if type(refusal) is not DiscoveryRefusal:
                raise ValueError("a prepared pack reports DiscoveryRefusal refusals")
        if self.reused and (self.discoveries or self.refusals):
            raise ValueError("a reused pack ran no research, so it discovered nothing")
        if self.reused and self.research_run is not None:
            raise ValueError("a reused pack ran no research, so it carries no research run")
        if self.research_run is None:
            # A reused pack is returned as it was stored, so the run identifiers it was committed
            # with stay on the payload; this call made no run, which the report states separately.
            if self.pack.research_run_ids and not self.reused:
                raise ValueError("a pack with no research run names no research-run identifier")
            return
        if self.pack.research_run_ids != (self.research_run.id,):
            raise ValueError("a prepared pack names exactly the research run beside it")
        if self.research_run.objective_id != self.pack.objective_id:
            raise ValueError("a research run researches the objective its pack teaches")

    @property
    def researched(self) -> bool:
        """Report whether this preparation made a bounded research run.

        Returns:
            True only when a research run exists, so a caller can record "no research was needed"
            without inferring it from empty source lists.
        """
        return self.research_run is not None


@dataclass(frozen=True, slots=True)
class CitationAvailability:
    """Whether one historical citation is addressable, and the honest state to show for it.

    Attributes:
        citation: The citation that was checked, unchanged.
        outcome: `validated`, `unsupported` or `unavailable` (LKRES §3, §5, §7).
        addressable: True when the citation still resolves to its pack version and passage, so a
            reader can be shown what it cited. A deleted source is not addressable; a source the
            learner excluded from later teaching is.
        reason: Safe explanation naming identifiers only, never an excerpt or claim text (D-06).
    """

    citation: Citation
    outcome: CitationValidationState
    addressable: bool
    reason: str

    def __post_init__(self) -> None:
        """Prove the outcome and the addressability agree with the reason.

        Raises:
            ValueError: If the reason is blank, an unsupported citation claims to be addressable, or
                a validated citation claims not to be.
        """
        if not self.reason.strip():
            raise ValueError("a citation availability answer states its reason")
        if self.outcome is CitationValidationState.UNSUPPORTED and self.addressable:
            raise ValueError("an unsupported citation does not resolve, so it is not addressable")
        if self.outcome is CitationValidationState.VALIDATED and not self.addressable:
            raise ValueError("a validated citation resolves, so it is addressable")


def derive_coverage_facets(
    objective: LearningObjective, rubric: Rubric | None
) -> tuple[DerivedFacet, ...]:
    """Derive the observable facets a pack is checked against from the objective and rubric.

    LKRES §4 step 1 asks for "a small set of observable knowledge facets from the objective and
    rubric, not generic keyword lists". One facet comes from each objective evidence criterion, then
    one from each rubric criterion whose label is new, in that order. The label is the criterion's
    first observable clause with its instructional opening removed, so "Explains why a retry delay
    needs jitter and what synchronized retries do" becomes "a retry delay needs jitter" rather
    than a sentence about the assessor.

    Args:
        objective: Objective whose evidence criteria are the first facet source.
        rubric: Frozen rubric of the activity, or `None` when it is not frozen yet.

    Returns:
        The facets in derivation order, deduplicated by casefolded label. The tuple is never empty:
        `LearningObjective` requires at least one evidence criterion, and a label that filters away
        falls back to the criterion's normalised text.

    Raises:
        ValueError: If the objective or rubric is not its contract type, or no usable label remains.
    """
    if type(objective) is not LearningObjective:
        raise ValueError("coverage facets are derived from one LearningObjective")
    if rubric is not None and type(rubric) is not Rubric:
        raise ValueError("coverage facets are derived from a Rubric, or from no rubric")

    criteria: list[str] = [str(criterion) for criterion in objective.evidence_criteria]
    if rubric is not None:
        criteria.extend(str(criterion.statement) for criterion in rubric.criteria)

    facets: list[DerivedFacet] = []
    seen: set[str] = set()
    for criterion in criteria:
        label = _facet_label(criterion)
        key = label.casefold()
        if not label or key in seen:
            continue
        seen.add(key)
        facets.append(DerivedFacet(label=label, terms=_facet_terms(label)))
    if not facets:
        raise ValueError("an objective and rubric must derive at least one coverage facet")
    return tuple(facets)


def prepare_source_pack(
    scope: Scope,
    request: PackPreparationRequest,
    *,
    library: NotebookLibrary,
    index: PassageIndex,
    research: PackResearch | None = None,
    clock: Callable[[], datetime],
    new_pack_id: Callable[[], PackId],
    new_run_id: Callable[[], RunId],
    search_mode: str | PackSearchMode = PackSearchMode.FIXTURE,
    live_research: PackResearch | None = None,
) -> SourcePackPreparation:
    """Prepare one immutable source-pack version for one activity.

    The order is observable and is the card's contract: reuse before research, research before
    coverage is re-proved, and a commit only after the pack's coverage has been computed from the
    index's own passages.

    Args:
        scope: Journey-scoped authorisation; the pack belongs to the journey's notebook.
        request: The resolved plan version, activity, objective, rubric, hints and budget.
        library: Scoped storage for captured sources, current packs and notebook exclusions.
        index: The derived passage index this pack reads and indexes through.
        research: The committed fixture research adapter. It is required in `fixture` mode, where
            it is called only when the library leaves a facet unresolved, and it is never consulted
            in `live` mode.
        clock: Operation clock, read once for this preparation's writes.
        new_pack_id: Authority that mints the `pack:<uuid7>` identifier of a first pack version.
        new_run_id: Authority that mints the `run:<uuid7>` identifier of a research run.
        search_mode: `ROLEWARD_SEARCH_MODE` as configured: `fixture` calls only the fixture adapter
            and reaches no provider, `live` calls only the live adapter. Any other value is refused,
            and neither mode falls back to the other.
        live_research: The configured live research adapter, for example a `LivePackResearch` over
            the free search composite and the safe extractor. Required in `live` mode and ignored in
            `fixture` mode, so an offline process cannot reach a provider by accident.

    Returns:
        The preparation: the committed or reused pack, its derived facets, the sources assessed, the
        research run (or `None`), whether an existing version was reused, and the discoveries and
        refusals of the run this call made.

    Raises:
        ValueError: If the scope is not journey-scoped, the request is not a
            `PackPreparationRequest`, the adapter of the selected mode was not supplied, or the
            notebook excludes more sources than one search may exclude.
        PermissionFailure: With `POLICY_REJECTED` when `search_mode` is not a documented mode. A
            typo must not silently choose an adapter, because a fixture pack reported as live would
            misrepresent what was fetched.
        InvalidDocumentFailure: If two current packs claim the same activity and objective, or a
            stored source or pack cannot be decoded by the adapter.
        ConflictFailure: If the pack changed between the read and the commit.
        ProviderFailure: Never; a failed research run becomes a non-ready pack with a reason.
    """
    if scope.journey_id is None:
        raise ValueError("prepare_source_pack needs a journey-scoped Scope")
    if type(request) is not PackPreparationRequest:
        raise ValueError("prepare_source_pack needs one PackPreparationRequest")
    mode = resolve_pack_search_mode(search_mode)
    adapter = research if mode is PackSearchMode.FIXTURE else live_research
    if adapter is None:
        if mode is PackSearchMode.LIVE:
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                MISSING_LIVE_RESEARCH_MESSAGE,
                details={"field": "search_mode"},
            )
        raise ValueError("a fixture pack preparation needs the fixture research adapter")
    created_at = clock()
    exclusions = _require_exclusion_budget(library.notebook_exclusions(scope))
    existing = _current_pack(library.packs(scope), request)
    facets = derive_coverage_facets(request.objective, request.rubric)

    records = library.source_records(scope)
    initial_source_count = len(records)
    sources = {record.snapshot.id: record for record in records}
    index.rebuild(scope)
    before = _assess_coverage(facets, index, scope, exclusions, sources)

    # Reuse is checked before research so a current pack never spends a search budget, and only a
    # pack that still describes this exact request is reused, whatever its status. `research_again`
    # is the one way to skip reuse: the learner asked for fresh research, so the run below decides
    # the new version from the coverage the current library leaves unresolved.
    if (
        not request.research_again
        and existing is not None
        and _reusable(existing, request, exclusions, facets, index, scope)
    ):
        return _report(
            pack=existing,
            facets=facets,
            evidences=before,
            candidates={},
            sources=sources,
            research_run=None,
            reused=True,
            library_source_count=initial_source_count,
            search_mode=mode,
        )

    research_run: ResearchRun | None = None
    candidates: dict[str, _CandidateOutcome] = {}
    research_note: str | None = None
    discoveries: tuple[DiscoveredHit, ...] = ()
    refusals: tuple[DiscoveryRefusal, ...] = ()
    evidences = before
    if not _adequate(before):
        # A non-ready coverage leaves at least one unresolved facet, and the budget's missing-topic
        # count is at least one, so a bounded run always has a facet to ask about.
        researched, deferred = _facets_to_research(facets, before, request.budget)
        research_run, candidates, research_note, discoveries, refusals = _run_research(
            scope=scope,
            request=request,
            researched=researched,
            deferred=deferred,
            before=before,
            library=library,
            research=adapter,
            created_at=created_at,
            new_run_id=new_run_id,
        )
        if any(outcome.stored for outcome in candidates.values()):
            index.rebuild(scope)
            records = library.source_records(scope)
            sources = {record.snapshot.id: record for record in records}
        evidences = _assess_coverage(facets, index, scope, exclusions, sources)
        # The run ends in the coverage its own sources produced, so the record states both halves
        # rather than leaving the after-state to be inferred from the pack.
        research_run = research_run.model_copy(
            update={"coverage_after": _coverage_report(evidences)}
        )

    # The version is derived from the stored one inside `_build_pack`, so a refresh creates a new
    # version of the same identifier instead of reusing a number a citation may already pin.
    pack = _build_pack(
        existing=existing,
        request=request,
        facets=facets,
        evidences=evidences,
        exclusions=exclusions,
        research_run=research_run,
        research_note=research_note,
        new_pack_id=new_pack_id,
    )
    committed = library.commit_pack(
        scope,
        pack,
        expected_version=None if existing is None else existing.version,
        created_at=created_at,
    )
    if committed != pack.version:
        raise InvalidDocumentFailure(
            "the committed pack version disagrees with the payload the store accepted",
            record_id=pack.id,
            field="version",
        )
    return _report(
        pack=pack,
        facets=facets,
        evidences=evidences,
        candidates=candidates,
        sources=sources,
        research_run=research_run,
        reused=False,
        library_source_count=initial_source_count,
        search_mode=mode,
        discoveries=discoveries,
        refusals=refusals,
    )


def pack_passages(
    scope: Scope, pack: LessonSourcePack, query: PassageQuery, *, index: PassageIndex
) -> tuple[PassageRecord, ...]:
    """Search only the selected, non-excluded snapshots of one frozen pack.

    This is the pack-scoped search a caller uses when it needs matches from the lesson's own
    selection only, for example a coverage re-check. A tutor turn uses `retrieve_passages`
    instead, which adds the eligible-library band, lexical ranking, deduplication, both token
    allotments and a manifest. This function applies the pack's exclusions inside the index query
    and then keeps only passages of snapshots the pack selected, so a deselected source is never
    returned even when it remains in the library.

    Args:
        scope: Owner and journey the search is authorised for.
        pack: Frozen pack version the caller retrieves from.
        query: Caller query and limit. Its own `exclude_source_ids` are merged with the pack's.
        index: The derived passage index.

    Returns:
        Matching passages of selected snapshots, in the index's relevance order together with the
        applied limit. An empty tuple for a blocked pack.
    """
    if not pack.selected_snapshot_ids:
        return ()
    excluded = tuple(dict.fromkeys((*query.exclude_source_ids, *pack.user_exclusions)))
    bounded = PassageQuery(text=query.text, limit=query.limit, exclude_source_ids=excluded)
    selected = set(pack.selected_snapshot_ids)
    return tuple(
        passage for passage in index.search(scope, bounded) if passage.source_id in selected
    )


def citation_availability(
    citation: Citation,
    *,
    pack: LessonSourcePack,
    claim_text: str,
    passages: Mapping[SpanId, SourceSpan],
    snapshots: Mapping[SourceId, SourceSnapshot],
    source_texts: Mapping[SourceId, str],
    excluded_snapshot_ids: Sequence[SourceId] = (),
) -> CitationAvailability:
    """Report whether a historical citation still resolves and what state to show for it.

    The structural checks are `roleward.engine.library.citations.validate_citation`; this function
    adds the one fact a frozen pack cannot know: whether the learner has since excluded the cited
    source from the notebook. An excluded source stays readable and its historical citation stays
    addressable, but teaching may not show it, so the honest outcome is `unavailable` (LKRES §6;
    §3 deletion and revocation rules).

    Args:
        citation: Historical citation to check, unchanged.
        pack: The pack version the citation names; a superseded version is still readable.
        claim_text: Committed answer or claim text the citation annotates.
        passages: Citation set of that pack version, keyed by `span:<uuid7>` identifier.
        snapshots: Snapshot records keyed by `source:<uuid7>`; a missing key means deletion.
        source_texts: Stored snapshot text keyed by `source:<uuid7>`.
        excluded_snapshot_ids: Current notebook exclusions, in stored order.

    Returns:
        The availability answer. `validated` means the citation resolves structurally; it never
        means the passage supports the claim (LKRES §7).

    """
    result = validate_citation(
        citation=citation,
        pack=pack,
        claim_text=claim_text,
        passages=passages,
        snapshots=snapshots,
        source_texts=source_texts,
    )
    if result.outcome is CitationValidationState.VALIDATED:
        if citation.snapshot_id in set(excluded_snapshot_ids):
            return CitationAvailability(
                citation=citation,
                outcome=CitationValidationState.UNAVAILABLE,
                addressable=True,
                reason=(
                    "the learner excluded this source from the notebook, so the historical "
                    "citation and its passage stay addressable but the source is no longer "
                    "available for teaching"
                ),
            )
        return CitationAvailability(
            citation=citation,
            outcome=CitationValidationState.VALIDATED,
            addressable=True,
            reason="the citation resolves against its pack version and its source is available",
        )
    if result.outcome is CitationValidationState.UNAVAILABLE:
        return CitationAvailability(
            citation=citation,
            outcome=CitationValidationState.UNAVAILABLE,
            addressable=False,
            reason=(
                "the cited source was deleted, revoked or is marked unavailable, so the citation "
                "cannot be resolved to a readable passage"
            ),
        )
    return CitationAvailability(
        citation=citation,
        outcome=CitationValidationState.UNSUPPORTED,
        addressable=False,
        reason="the citation does not resolve against its pack version or cites an unknown span",
    )


@dataclass(frozen=True, slots=True)
class StoredNotebook:
    """The one notebook row of one journey, with the optimistic version it carries.

    `LearningNotebook` has no version field: D-04 gives the notebook no identifier prefix, so the
    schema keeps the version on the row beside the selection. This pairing is what a revision needs
    to compare an expectation with the stored version without inventing a versioned payload.

    Attributes:
        notebook: Current selection: the plan pin, the selected and excluded snapshots, the active
            pack versions and the private note references.
        version: Optimistic version of the stored row, at least 1. A revision replaces it with
            `version + 1` in the same statement that writes the new selection.
    """

    notebook: LearningNotebook
    version: int

    def __post_init__(self) -> None:
        """Prove the row holds one notebook and a positive version.

        Raises:
            ValueError: If the payload is not a `LearningNotebook` or the version is not a positive
                integer. Both are adapter defects rather than learner outcomes.
        """
        if type(self.notebook) is not LearningNotebook:
            raise ValueError("a stored notebook carries one LearningNotebook")
        if type(self.version) is not int or self.version < 1:
            raise ValueError("a stored notebook version is a positive integer")


@dataclass(frozen=True, slots=True)
class StoredNote:
    """One stored private note beside the version the store row carries.

    `NotebookNote` has no version field because D-04 puts a record's version on the row, not inside
    the payload. The notes surface must answer a version and compare an expected one, so the two
    travel together here rather than in a payload that would have widened a published document.

    Attributes:
        note: The stored note: its identifier, its text exactly as written and its optional source
            and objective references.
        version: Version of the stored note row, at least 1. An update replaces it with
            `version + 1` in the same statement that writes the new text.
    """

    note: NotebookNote
    version: int

    def __post_init__(self) -> None:
        """Prove the row holds one note and a positive version.

        Raises:
            ValueError: If the payload is not a `NotebookNote` or the version is not a positive
                integer. Both are adapter defects rather than learner outcomes.
        """
        if type(self.note) is not NotebookNote:
            raise ValueError("a stored note carries one NotebookNote")
        if type(self.version) is not int or self.version < 1:
            raise ValueError("a stored note version is a positive integer")


@dataclass(frozen=True, slots=True)
class NotebookSelectionRequest:
    """One revision of one journey's notebook selection (LKRES §5; §6).

    The two lists are the selection *after* the revision, exactly as they read on
    `LearningNotebook` and `NotebookSelectionRevision`: the caller states the selection it approved,
    and one call can therefore add one source and drop another in the same commit. The stored
    version the request replaces is named by `expected_notebook_version`, so the before-state is a
    version number rather than a second copy of the lists.

    Attributes:
        plan_id: `plan:<uuid7>` plan the notebook now works against.
        plan_version: Exact approved plan version this selection was made under, so a regenerated
            draft cannot change what the notebook shows.
        reason: One paragraph the learner can read explaining the change.
        expected_notebook_version: Version the learner last saw, or `None` for a first revision.
            A different stored version is a `STALE_VERSION` refusal, never a silent overwrite.
        selected_snapshot_ids: Snapshots selected after the revision, each once. A snapshot that is
            currently excluded becomes selected again only by being named here: no refresh or
            retrieval ever revives an exclusion on its own.
        excluded_snapshot_ids: Snapshots excluded after the revision, each once and disjoint from
            `selected_snapshot_ids` (LKRES §6).
    """

    plan_id: PlanId
    plan_version: int
    reason: str
    expected_notebook_version: int | None = None
    selected_snapshot_ids: tuple[SourceId, ...] = ()
    excluded_snapshot_ids: tuple[SourceId, ...] = ()

    def __post_init__(self) -> None:
        """Prove the request is one real, disjoint, correctly versioned change.

        Raises:
            ValueError: If the plan version or the expected version is not a positive integer, if a
                snapshot is listed twice on one side or on both sides, if the revision names no
                snapshot at all, or if the reason is blank. Every case is a caller defect, so it is
                refused before the operation reads or writes anything. The D-04 grammar of each
                identifier is proved by `LearningNotebook` when the revision is built.
        """
        if type(self.plan_version) is not int or self.plan_version < 1:
            raise ValueError("a notebook selection names one positive plan version")
        if self.expected_notebook_version is not None and (
            type(self.expected_notebook_version) is not int or self.expected_notebook_version < 1
        ):
            raise ValueError("an expected notebook version is a positive integer, or None")
        if not self.reason.strip():
            raise ValueError("a notebook selection states the reason the learner reads")
        # Each side is a set and the two sides are disjoint: a snapshot named twice would count one
        # decision twice, and one named on both sides would leave the stored notebook ambiguous
        # (LKRES §6 keeps an explicitly deselected source excluded).
        for label, identifiers in (
            ("selects", self.selected_snapshot_ids),
            ("excludes", self.excluded_snapshot_ids),
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError(
                    f"a notebook revision {label} each source snapshot once; a repeated ID would "
                    "count one decision twice (LKRES §3)."
                )
        if set(self.selected_snapshot_ids) & set(self.excluded_snapshot_ids):
            raise ValueError(
                "a notebook revision cannot select and exclude the same source snapshot; LKRES §6 "
                "requires an explicitly deselected source to stay excluded."
            )
        if not (self.selected_snapshot_ids or self.excluded_snapshot_ids):
            raise ValueError(
                "a notebook revision selects or excludes at least one source; a new notebook "
                "version that records no decision would hide a revision the learner never made."
            )


def select_notebook_sources(
    scope: Scope,
    request: NotebookSelectionRequest,
    *,
    library: NotebookLibrary,
    clock: Callable[[], datetime],
) -> NotebookSelectionRevision:
    """Write one new version of the journey's notebook selection.

    The whole revision is one commit: the request's approved selection and exclusions are written
    together by `commit_notebook`, and the committed version is read back from the adapter's return
    value. Relative to the stored version one call can therefore add a source and drop another, and
    a refused write leaves the stored version exactly as it was with neither list changed.

    The operation reads no pack and is given no passage index or research adapter, so selecting
    sources cannot prepare, refresh or re-index anything. The pack versions the notebook already
    pins are copied into the new version unchanged, which is what keeps an old citation resolvable
    against the pack version it was validated for (LKRES §3; Engine Spec §3.1).

    The commit resolves every snapshot the revision names inside the caller's owner and journey
    scope before it looks at capture state: a snapshot another journey captured and a snapshot
    nothing holds are refused by the identical failure, so a selection cannot be used to learn
    whether an identifier exists elsewhere (D-06/T22). The adapter performs that resolution in the
    same statement that guards the stored version, so a refused revision leaves no trace.

    Args:
        scope: Journey-scoped authorisation; the notebook belongs to exactly that journey.
        request: The plan pin, expected version, reason and the approved selection and exclusions.
        library: Scoped storage for the notebook row and its version.
        clock: Operation clock, read once for this revision's commit timestamp.

    Returns:
        The revision naming the version it produced, the version it replaced, the resulting
        selection, the pinned pack versions and the reason.

    Raises:
        ValueError: If the scope is not journey-scoped or the request is not a
            `NotebookSelectionRequest`.
        ConflictFailure: If `expected_notebook_version` is not the stored version, including a
            first revision for a journey that already has a notebook. Both versions travel in the
            details and nothing is written.
        NotFoundFailure: If a snapshot the revision names is not a captured source this caller's
            owner and journey scope holds. A snapshot another journey captured and a snapshot
            nothing holds raise the identical failure (D-06/T22), and nothing is written.
        InvalidDocumentFailure: If the committed version disagrees with the version this revision
            names, or a stored notebook row or held source row cannot be decoded by the adapter.
    """
    journey_id = scope.journey_id
    if journey_id is None:
        raise ValueError("select_notebook_sources needs a journey-scoped Scope")
    if type(request) is not NotebookSelectionRequest:
        raise ValueError("select_notebook_sources needs one NotebookSelectionRequest")
    created_at = clock()
    current = library.current_notebook(scope)
    previous_version = None if current is None else current.version
    # The expectation is compared before anything is built, so a stale caller is told both versions
    # rather than being handed a revision computed from a selection it never saw.
    expected_version = request.expected_notebook_version
    if expected_version != previous_version:
        raise ConflictFailure(
            expected_version=0 if expected_version is None else expected_version,
            actual_version=0 if previous_version is None else previous_version,
        )
    notebook = _revised_notebook(journey_id=journey_id, current=current, request=request)
    # The adapter guards the same expectation inside its statement, so a notebook that moved between
    # the read above and this commit is refused there rather than overwritten.
    committed = library.commit_notebook(
        scope, notebook, expected_version=previous_version, created_at=created_at
    )
    notebook_version = 1 if previous_version is None else previous_version + 1
    if committed != notebook_version:
        raise InvalidDocumentFailure(
            "the committed notebook version disagrees with the version the revision names",
            field="version",
        )
    return NotebookSelectionRevision(
        journey_id=journey_id,
        plan_id=request.plan_id,
        plan_version=request.plan_version,
        notebook_version=notebook_version,
        previous_version=previous_version,
        selected_snapshot_ids=notebook.selected_snapshot_ids,
        excluded_snapshot_ids=notebook.excluded_snapshot_ids,
        active_packs=notebook.active_packs,
        reason=request.reason,
    )


@dataclass(frozen=True, slots=True)
class NotebookNoteRequest:
    """One save of one private note, as the notes surface asks for it (LKRES §3, §8; plan §7.3).

    A create and an update are the same request shape: `note_id` is `None` when the caller has no
    note yet, and the operation mints one; it names the note being rewritten otherwise. The
    expected version is the other half of that distinction — `None` asserts the note does not exist
    yet, and a version asserts the one the learner read. Neither is accepted on the other path, so a
    create can never silently overwrite a note and an update can never create one.

    Attributes:
        text: The learner's own text, stored exactly as written. The operation refuses a blank note
            and one over `MAX_NOTE_TEXT_BYTES` encoded bytes, and never truncates either.
        note_id: `note:<uuid7>` identifier of the note being rewritten, or `None` for a create.
        expected_version: Version the caller read, or `None` for a create. A different stored
            version is a `STALE_VERSION` refusal and the stored note is left exactly as it was.
        source_id: Optional `source:<uuid7>` the note is attached to. It must be a source this
            caller's owner and journey scope holds, or the save is `UNKNOWN_REFERENCE`.
        objective_id: Optional objective the note was written against. It must be an objective this
            scope holds, or the save is `UNKNOWN_REFERENCE`.
    """

    text: str
    note_id: NoteId | None = None
    expected_version: int | None = None
    source_id: SourceId | None = None
    objective_id: ObjectiveId | None = None

    def __post_init__(self) -> None:
        """Prove the request names one note or none, and a version consistent with that.

        Raises:
            ValueError: If the expected version is not a positive integer or `None`, or if the
                identifier and the expectation disagree about whether this is a create. Both are
                caller defects, refused before storage is read.
        """
        if self.expected_version is not None and (
            type(self.expected_version) is not int or self.expected_version < 1
        ):
            raise ValueError("an expected note version is a positive integer, or None")
        if (self.note_id is None) != (self.expected_version is None):
            raise ValueError(
                "a note save either creates a note, naming neither an identifier nor a version, "
                "or updates the note it names at the version the learner read"
            )


@dataclass(frozen=True, slots=True)
class _NoteSave:
    """The validated inputs one note save derives before it touches storage.

    Attributes:
        note_id: The identifier this save writes, minted for a create.
        note: The payload to store, already carrying the identifier and the references.
        notebook: The revised notebook payload that references this note, or `None` when the
            journey's notebook already references it and needs no new version.
        expected_notebook_version: Version of the notebook row `notebook` replaces, or `None`.
    """

    note_id: NoteId
    note: NotebookNote
    notebook: LearningNotebook | None
    expected_notebook_version: int | None


def save_note(
    scope: Scope,
    request: NotebookNoteRequest,
    *,
    library: NotebookLibrary,
    clock: Callable[[], datetime],
    new_note_id: Callable[[], NoteId],
) -> StoredNote:
    """Create or rewrite one private note and reference it from the journey's notebook.

    A note is private preparation text, never assessment evidence (LKRES §3, §8): this operation
    writes a `NotebookNote` and nothing else. It records no assistance, claims no method, appends no
    event and returns no projection, so no fold can read the save as work done, and the note's
    `note:<uuid7>` identifier cannot satisfy an `Evidence` record.

    Four refusals are ordered so the cheapest and most private answer comes first:

    1. The scope must name a journey, and the text must be blank-free and inside
       `MAX_NOTE_TEXT_BYTES` encoded bytes. The text is never truncated and never echoed, so a
       refusal states a length and no learner content.
    2. A named source or objective must exist inside the caller's owner and journey scope, refused
       as `UNKNOWN_REFERENCE`. Nothing is written for a reference this scope does not hold.
    3. An update must name a note this scope holds, refused as the `NOT_FOUND` a scoped read
       raises so a foreign identifier and an unknown one are indistinguishable.
    4. An update must name the version the learner read. A different stored version is
       `STALE_VERSION` with both versions, and the stored note keeps its text.

    The note row and the notebook version that references it are one commit: a note nothing
    references would be unreachable through the panel it was written for, and a notebook referencing
    a note nothing stores would be a dangling reference. The identifier is added to the notebook's
    `note_ids` exactly once, so a repeat save of the same note does not append it twice.

    Args:
        scope: Journey-scoped authorisation; a note belongs to exactly that journey.
        request: The text, the optional references and the version the caller read.
        library: Scoped storage for the note record and the notebook row.
        clock: Operation clock, read once for this commit's timestamp.
        new_note_id: Authority minting the `note:<uuid7>` identifier of a create. Identity stays
            application-owned, so this operation never generates one itself.

    Returns:
        The stored note with the version the commit produced: `1` for a create.

    Raises:
        ValueError: If the scope is not journey-scoped, the request is not a
            `NotebookNoteRequest`, the text is not text, or the minted identifier is not a
            `note:<uuid7>` value.
        ValidationFailure: `INVALID_DOCUMENT` when the note is blank or over its byte bound, and
            `UNKNOWN_REFERENCE` when a named source or objective is not in this scope. Nothing was
            written either way.
        ConflictFailure: `STALE_VERSION` when the expected version is not the stored one,
            including a create for an identifier that already holds a version. Both versions travel
            in the details and the stored note is unchanged.
        NotFoundFailure: If the journey is not visible in the caller's scope, or the note identifier
            names another journey's note: the identical failure an unknown identifier raises.
        InvalidDocumentFailure: If a stored note or notebook row no longer decodes.
    """
    journey_id = scope.journey_id
    if journey_id is None:
        raise ValueError("save_note needs a journey-scoped Scope")
    if type(request) is not NotebookNoteRequest:
        raise ValueError("save_note needs one NotebookNoteRequest")
    text = _bounded_note_text(request.text)
    if request.note_id is not None:
        # An update proves the note exists inside this scope before anything is built, so another
        # journey's note and an identifier nothing holds are refused as the one `NotFoundFailure` a
        # scoped read raises. Without this the adapter's version check would answer `STALE_VERSION`
        # for an absent note, which would tell the caller the identifier exists elsewhere (D-06).
        library.stored_note(scope, request.note_id)
    created_at = clock()
    plan = _note_save_plan(
        scope,
        request,
        text=text,
        library=library,
        new_note_id=new_note_id,
    )
    committed = library.commit_note(
        scope,
        plan.note,
        expected_version=request.expected_version,
        notebook=plan.notebook,
        expected_notebook_version=plan.expected_notebook_version,
        created_at=created_at,
    )
    expected = 1 if request.expected_version is None else request.expected_version + 1
    if committed != expected:
        raise InvalidDocumentFailure(
            "the committed note version disagrees with the version this save names",
            field="version",
        )
    return StoredNote(note=plan.note, version=committed)


def list_notes(scope: Scope, *, library: NotebookLibrary) -> NotebookNoteList:
    """Read the journey's private notes, newest first, with the version each one carries.

    The read is journey-scoped inside the statement that fetches it, so a note of another owner or
    another journey is never fetched and discarded. A note deleted with its journey is simply
    absent from the listing rather than reported as a tombstone, because the journey's deletion is
    what removed it (plan §6.5, the cascade on `records.journey_id`).

    Nothing here folds, scores or counts: the listing publishes text the learner wrote and the
    versions addressing it, so a note can never be read as evidence of anything.

    Args:
        scope: Journey-scoped authorisation.
        library: Scoped storage that owns the ordering.

    Returns:
        The listing: `document_version` and one versioned note per stored note, newest first.

    Raises:
        ValueError: If the scope names no journey; a note belongs to exactly one journey.
        InvalidDocumentFailure: If a stored note row no longer decodes.
    """
    if scope.journey_id is None:
        raise ValueError("list_notes needs a journey-scoped Scope")
    stored = library.notes(scope)
    return NotebookNoteList(
        document_version=_listing_version(stored),
        notes=tuple(
            NotebookNoteVersion(
                id=entry.note.id,
                text=entry.note.text,
                source_id=entry.note.source_id,
                objective_id=entry.note.objective_id,
                version=entry.version,
            )
            for entry in stored
        ),
    )


def _bounded_note_text(text: str) -> str:
    """Return the note text unchanged, refusing a blank or oversize note.

    Args:
        text: Text exactly as the learner submitted it. Nothing here trims, normalises or rewrites
            it, because a note is stored as written.

    Returns:
        The same text, so a caller can pass the validated value on without a second copy of the
        bound.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the text holds no non-whitespace character, or
            when its UTF-8 encoding is longer than `MAX_NOTE_TEXT_BYTES`. The refusal carries the
            bound and the measured length and never the text itself (D-06).
    """
    if not text.strip():
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            "a note carries at least one non-whitespace character; an empty note would store "
            "nothing the learner wrote.",
            details={"field": "text"},
        )
    length = len(text.encode("utf-8"))
    if length > MAX_NOTE_TEXT_BYTES:
        # The text is refused rather than truncated: a shortened note would store words the learner
        # did not write, and the measured length is a count, never the content (D-06).
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            f"a note is at most {MAX_NOTE_TEXT_BYTES} bytes of UTF-8 text; this one is {length} "
            "bytes, so it is refused rather than stored short.",
            details={"field": "text", "limit": MAX_NOTE_TEXT_BYTES},
        )
    return text


def _note_save_plan(
    scope: Scope,
    request: NotebookNoteRequest,
    *,
    text: str,
    library: NotebookLibrary,
    new_note_id: Callable[[], NoteId],
) -> _NoteSave:
    """Build the note and notebook payloads one save commits.

    The references are proved before the note is built, so a save naming a source or objective this
    scope does not hold writes nothing at all. The note identifier is added to the notebook's
    `note_ids` only when the stored notebook does not already reference it, and the notebook row is
    versioned only then: a repeat save of one note updates that note and leaves the notebook's own
    version alone.

    Args:
        scope: Journey-scoped authorisation, already proved to name a journey.
        request: The save, whose `note_id` decides create against update.
        text: The already bounded note text.
        library: Scoped storage the references and the notebook are read through.
        new_note_id: Authority minting a create's identifier.

    Returns:
        The identifier, the note payload and the notebook version that references it.

    Raises:
        ValueError: If the minted identifier is not a `note:<uuid7>` value, which is a composition
            defect rather than a learner outcome.
        ValidationFailure: `UNKNOWN_REFERENCE` when a named source or objective is not in this
            scope.
        InvalidDocumentFailure: If a stored notebook row no longer decodes.
    """
    _require_note_references(scope, request, library=library)
    note_id = request.note_id if request.note_id is not None else new_note_id()
    if not is_instance_id(note_id) or not note_id.startswith("note:"):
        raise ValueError("the note identifier authority must mint note:<uuid7> identifiers")
    note = NotebookNote(
        id=note_id,
        text=text,
        source_id=request.source_id,
        objective_id=request.objective_id,
    )
    current = library.current_notebook(scope)
    if current is not None and note_id in current.notebook.note_ids:
        return _NoteSave(
            note_id=note_id,
            note=note,
            notebook=None,
            expected_notebook_version=None,
        )
    if current is None:
        # A journey writes a note before it has a notebook row. There is nothing to reference it
        # from yet, and inventing a plan pin here would be a decision this operation does not own,
        # so the note is stored on its own and the first notebook version references it later.
        return _NoteSave(
            note_id=note_id,
            note=note,
            notebook=None,
            expected_notebook_version=None,
        )
    referenced = LearningNotebook(
        journey_id=current.notebook.journey_id,
        plan_id=current.notebook.plan_id,
        plan_version=current.notebook.plan_version,
        selected_snapshot_ids=current.notebook.selected_snapshot_ids,
        excluded_snapshot_ids=current.notebook.excluded_snapshot_ids,
        active_packs=current.notebook.active_packs,
        note_ids=(*current.notebook.note_ids, note_id),
    )
    return _NoteSave(
        note_id=note_id,
        note=note,
        notebook=referenced,
        expected_notebook_version=current.version,
    )


def _require_note_references(
    scope: Scope, request: NotebookNoteRequest, *, library: NotebookLibrary
) -> None:
    """Prove the source and objective a note names exist inside the caller's scope.

    The references are optional and checked only when present. Each is resolved through the
    library's own scoped read, so a source or objective of another owner or another journey is
    refused exactly like one that does not exist, and the refusal names the field rather than the
    value.

    Args:
        scope: Journey-scoped authorisation.
        request: The save whose optional references are checked.
        library: Scoped storage the references are resolved through.

    Raises:
        ValidationFailure: `UNKNOWN_REFERENCE` when a named reference is not held in this scope.
            Nothing is written.
    """
    for reference_field, reference in (
        ("source_id", request.source_id),
        ("objective_id", request.objective_id),
    ):
        if reference is None:
            continue
        if library.reference_exists(scope, reference):
            continue
        raise ValidationFailure(
            ErrorCode.UNKNOWN_REFERENCE,
            f"the {reference_field} this note names is not one this journey holds, so the note "
            "would point at material the learner cannot open; nothing was written.",
            details={"field": reference_field},
        )


def _listing_version(stored: Sequence[StoredNote]) -> int:
    """Return the version of one note listing, derived from the notes it lists.

    A listing has no stored version of its own and this operation adds no column for one, so the
    version is derived: the sum of the versions it reports, at least 1. Every create adds a version
    of 1 and every update raises one note's version by one, so any change to the notes the journey
    holds advances this value by at least one, and two reads of an unchanged listing agree exactly.

    Args:
        stored: The stored notes the listing publishes, newest first.

    Returns:
        The derived document version, always at least 1.
    """
    return max(1, sum(entry.version for entry in stored))


@dataclass(frozen=True, slots=True)
class _CandidateOutcome:
    """One research candidate after the runtime's rights, hash and capture checks.

    Attributes:
        candidate: The candidate as the adapter returned it.
        stored: Whether the source is now in the captured library.
        excerpt_available: Whether its text may be indexed and shown.
        rejection: Why it may not be used, or `None` when it may.
    """

    candidate: ResearchCandidate
    stored: bool
    excerpt_available: bool
    rejection: str | None


def _run_research(
    *,
    scope: Scope,
    request: PackPreparationRequest,
    researched: tuple[DerivedFacet, ...],
    deferred: tuple[DerivedFacet, ...],
    before: Sequence[_FacetEvidence],
    library: NotebookLibrary,
    research: PackResearch,
    created_at: datetime,
    new_run_id: Callable[[], RunId],
) -> tuple[
    ResearchRun,
    dict[str, _CandidateOutcome],
    str | None,
    tuple[DiscoveredHit, ...],
    tuple[DiscoveryRefusal, ...],
]:
    """Run one bounded public research request and capture what it is allowed to offer.

    Args:
        scope: Journey-scoped authorisation.
        request: The preparation request whose public fields the research request is built from.
        researched: Unresolved facets this run may ask about, bounded by the budget.
        deferred: Unresolved facets the budget left un-researched.
        before: Coverage before the run, recorded on the run.
        library: Scoped storage the eligible candidates are captured through.
        research: The adapter of the selected search mode, and never the other one.
        created_at: Commit timestamp for any captured source.
        new_run_id: Authority minting the run identifier.

    Returns:
        The run record, the candidate outcomes keyed by snapshot identifier, a reason to record on
        the pack when the run reported a recoverable state or the budget deferred facets, and the
        discoveries and refusals the adapter reported so the preparation can expose them.
    """
    public_request = _research_request(request, researched)
    failure_state: ResearchErrorState | None = None
    try:
        result = research.research(public_request)
    except RolewardError as error:
        # A refused or exhausted adapter is an honest non-ready pack, never a failed operation.
        failure_state = _research_state(error)
        result = PackResearchResult(provider="unavailable", error_states=(failure_state,))
    if len(result.sources) > request.budget.max_fetched_sources:
        raise ValueError(
            "the research adapter returned more sources than the budget it was given allows"
        )
    requested = {facet.label for facet in researched}
    outcomes: dict[str, _CandidateOutcome] = {}
    for candidate in result.sources:
        unknown = sorted(set(candidate.matched_facets) - requested)
        if unknown:
            raise ValueError(
                "the research adapter matched a facet it was not asked about; a candidate may only "
                "answer the requested facet labels"
            )
        outcomes[candidate.snapshot.id] = _capture_candidate(scope, candidate, library, created_at)
    run = ResearchRun(
        id=new_run_id(),
        objective_id=request.objective.id,
        objective_version=request.objective.version,
        queries=tuple(facet.label for facet in researched),
        public_scope=(
            f"public curriculum research for {request.objective.id}, narrowed to the unresolved "
            "facet labels"
        ),
        provider=result.provider,
        budget=request.budget,
        usage=result.usage,
        error_states=result.error_states,
        coverage_before=_coverage_report(before),
        coverage_after=None,
    )
    note: str | None = None
    if failure_state is not None:
        note = (
            "the bounded research run ended in the "
            f"{failure_state.value} state, so the unresolved facets stay unresolved"
        )
    elif result.error_states:
        # A limited outcome is not an exception: the adapter still returned what it could read, so
        # the pack names the recoverable state instead of looking complete.
        states = ", ".join(state.value for state in result.error_states)
        note = (
            f"the bounded research run reported the {states} state, so the unresolved facets stay "
            "unresolved"
        )
    elif deferred:
        note = _deferred_reason(deferred)
    return run, outcomes, note, result.discoveries, result.refusals


def _capture_candidate(
    scope: Scope,
    candidate: ResearchCandidate,
    library: NotebookLibrary,
    created_at: datetime,
) -> _CandidateOutcome:
    """Apply the rights and hash rules to one candidate and capture it when eligible.

    Args:
        scope: Journey-scoped authorisation.
        candidate: Candidate as the adapter returned it.
        library: Scoped source storage.
        created_at: Commit timestamp for a new source record.

    Returns:
        The outcome with the rejection reason when the candidate may not cover a facet.
    """
    snapshot = candidate.snapshot
    if snapshot.access_state is SourceAccessState.UNAVAILABLE:
        return _CandidateOutcome(
            candidate,
            stored=False,
            excerpt_available=False,
            rejection="the source was not readable, so only its metadata is kept",
        )
    if snapshot.reuse_policy is SourceReusePolicy.METADATA_ONLY:
        return _CandidateOutcome(
            candidate,
            stored=False,
            excerpt_available=False,
            rejection="the source permits metadata only, so no excerpt is stored or shown",
        )
    if candidate.text is None:
        return _CandidateOutcome(
            candidate,
            stored=False,
            excerpt_available=False,
            rejection="the adapter supplied no exact text, so the source cannot be indexed",
        )
    text = normalise_source_text(candidate.text)
    # A committed snapshot records its digest in the registry's `sha256:<hex>` display form, so the
    # recorded value is normalised to the engine's bare hexadecimal form before it is compared with
    # the one hash of the exact text. The recorded snapshot itself is left untouched; the store
    # applies the same normalisation when it writes the captured row.
    if NormalisedText(text).content_hash != normalise_content_hash(snapshot.content_hash):
        return _CandidateOutcome(
            candidate,
            stored=False,
            excerpt_available=False,
            rejection="the supplied text does not match the snapshot's content hash",
        )
    record = CapturedSourceRecord(snapshot=snapshot, text=text)
    try:
        library.store_source(scope, record, created_at=created_at)
    except InvalidDocumentFailure:
        return _CandidateOutcome(
            candidate,
            stored=False,
            excerpt_available=False,
            rejection=(
                "the snapshot identifier is already stored with different content; a material "
                "change is a new snapshot rather than a rewrite"
            ),
        )
    return _CandidateOutcome(
        candidate,
        stored=True,
        excerpt_available=True,
        rejection=None,
    )


@dataclass(frozen=True, slots=True)
class _FacetEvidence:
    """Coverage of one derived facet by indexed passages, in deterministic order.

    Attributes:
        facet: The facet this evidence belongs to.
        status: `covered`, `partial` or `missing`.
        passages: Matching passages; empty exactly for `missing`.
    """

    facet: DerivedFacet
    status: CoverageState
    passages: tuple[PassageRecord, ...]


def _assess_coverage(
    facets: Sequence[DerivedFacet],
    index: PassageIndex,
    scope: Scope,
    exclusions: tuple[SourceId, ...],
    sources: Mapping[str, CapturedSourceRecord],
) -> tuple[_FacetEvidence, ...]:
    """Check every facet against the passages the index holds for eligible sources.

    Args:
        facets: Derived facets, in order.
        index: Derived passage index; its search is the only passage read this operation performs.
        scope: Journey-scoped authorisation.
        exclusions: Notebook exclusions, passed into every query.
        sources: Captured sources visible in the scope, used for the rights filter.

    Returns:
        One evidence entry per facet, in the same order. A facet covered by no eligible passage is
        `missing`; a facet whose best passages hold too few of its terms is `partial`.
    """
    eligible = {
        source_id
        for source_id, record in sources.items()
        if record.snapshot.access_state is SourceAccessState.AVAILABLE
        and record.snapshot.reuse_policy is SourceReusePolicy.PERMITTED
    }
    return tuple(
        _assess_facet(facet, index, scope, exclusions, eligible, sources) for facet in facets
    )


def _assess_facet(
    facet: DerivedFacet,
    index: PassageIndex,
    scope: Scope,
    exclusions: tuple[SourceId, ...],
    eligible: set[str],
    sources: Mapping[str, CapturedSourceRecord],
) -> _FacetEvidence:
    """Score the indexed candidates of one facet and decide its coverage.

    Args:
        facet: Facet to assess.
        index: Derived passage index.
        scope: Journey-scoped authorisation.
        exclusions: Source identifiers never to consider.
        eligible: Source identifiers that may be shown.
        sources: Captured sources, read only to prove an eligible identifier is stored.

    Returns:
        The facet's evidence. Candidates are ranked by how many of the facet's significant terms
        their passage holds, then by source and chunk position, so two runs agree exactly.
    """
    candidates: dict[str, tuple[PassageRecord, int]] = {}
    # One query per significant term keeps every FTS expression a quoted token and lets a stem
    # variant ("retries" for "retry") still find the passage; duplicates keep their best score.
    for term in facet.terms[:MAX_FACET_TERMS]:
        query = PassageQuery(text=term, limit=MAX_COVERAGE_PASSAGES, exclude_source_ids=exclusions)
        for passage in index.search(scope, query):
            if passage.source_id not in eligible or passage.source_id not in sources:
                continue
            passage_words = _passage_words(passage.text)
            score = sum(1 for facet_term in facet.terms if _term_present(facet_term, passage_words))
            current = candidates.get(passage.passage_id)
            if current is None or score > current[1]:
                candidates[passage.passage_id] = (passage, score)
    # Ranking by score and then by source, version and chunk makes two runs of the same corpus
    # agree exactly, so a rebuilt pack cites the same passages.
    ranked = tuple(
        sorted(
            candidates.values(),
            key=lambda entry: (
                -entry[1],
                entry[0].source_id,
                entry[0].source_version,
                entry[0].chunk_index,
                entry[0].passage_id,
            ),
        )
    )[:MAX_COVERAGE_PASSAGES]
    required = _required_terms(len(facet.terms))
    covered = tuple(passage for passage, score in ranked if score >= required)
    if covered:
        return _FacetEvidence(facet=facet, status=CoverageState.COVERED, passages=covered)
    # Below the threshold the ranked passages are still reported as partial evidence, so a pack
    # never turns a weak match into coverage or hides the evidence it did find.
    if ranked:
        return _FacetEvidence(
            facet=facet,
            status=CoverageState.PARTIAL,
            passages=tuple(passage for passage, _score in ranked),
        )
    return _FacetEvidence(facet=facet, status=CoverageState.MISSING, passages=())


def _research_request(
    request: PackPreparationRequest, facets: Sequence[DerivedFacet]
) -> PackResearchRequest:
    """Build the public research request from the resolved preparation request.

    Args:
        request: Preparation request whose objective, rubric, hints and budget are public.
        facets: The unresolved facets this run researches.

    Returns:
        The request with exactly `RESEARCH_REQUEST_FIELDS` populated and no private input.
    """
    criteria = (
        ()
        if request.rubric is None
        else tuple(str(criterion.statement) for criterion in request.rubric.criteria)
    )
    return PackResearchRequest(
        objective_id=request.objective.id,
        objective_version=request.objective.version,
        objective_action=str(request.objective.observable_action),
        rubric_criteria=criteria,
        facet_labels=tuple(facet.label for facet in facets),
        domain_hints=request.domain_hints,
        budget=request.budget,
    )


def _facets_to_research(
    facets: Sequence[DerivedFacet], evidences: Sequence[_FacetEvidence], budget: ResearchBudget
) -> tuple[tuple[DerivedFacet, ...], tuple[DerivedFacet, ...]]:
    """Split the unresolved facets into the ones this run may research and those it may not.

    Args:
        facets: All derived facets, in order.
        evidences: Their coverage, in the same order.
        budget: Run budget, whose missing-topic and query counts both bound the request.

    Returns:
        The facets to research and the facets deferred by the budget, both keeping facet order. The
        deferred ones are never silently dropped: the pack names them and records the reason.
    """
    unresolved = [
        facet
        for facet, evidence in zip(facets, evidences, strict=True)
        if evidence.status is not CoverageState.COVERED
    ]
    limit = min(budget.max_missing_topics, budget.max_queries)
    return tuple(unresolved[:limit]), tuple(unresolved[limit:])


def _research_state(error: RolewardError) -> ResearchErrorState:
    """Map one adapter failure to the LKRES §9 recoverable state a pack records.

    Args:
        error: Typed failure the research adapter raised.

    Returns:
        `budget_exhausted` for a spent budget, `provider_unavailable` for provider or source
        unavailability, and `limited` for every other typed refusal. No error text is copied.
    """
    if error.code is ErrorCode.BUDGET_EXCEEDED:
        return ResearchErrorState.BUDGET_EXHAUSTED
    if error.code in (ErrorCode.PROVIDER_UNAVAILABLE, ErrorCode.SOURCE_UNAVAILABLE):
        return ResearchErrorState.PROVIDER_UNAVAILABLE
    return ResearchErrorState.LIMITED


def _build_pack(
    *,
    existing: LessonSourcePack | None,
    request: PackPreparationRequest,
    facets: Sequence[DerivedFacet],
    evidences: Sequence[_FacetEvidence],
    exclusions: tuple[SourceId, ...],
    research_run: ResearchRun | None,
    research_note: str | None,
    new_pack_id: Callable[[], PackId],
) -> LessonSourcePack:
    """Assemble the immutable pack version from the final coverage.

    Args:
        existing: Current pack version for this activity, or `None` for a first version.
        request: Preparation request with the activity, objective and budget.
        facets: Derived facets, in order.
        evidences: Their final coverage, in the same order.
        exclusions: Notebook exclusions the pack records.
        research_run: The run this preparation made, or `None`.
        research_note: A reason to record when research failed, ended limited or the budget
            deferred facets. It is kept only on a non-ready pack, because the frozen contract states
            that a ready pack carries no reason: coverage, not the run's history, decides readiness.
        new_pack_id: Authority minting the identifier of a first version.

    Returns:
        The validated pack with its status, coverage, selection, reasons and explanation.
    """
    coverage = _coverage_report(evidences)
    selected = _selected_snapshot_ids(evidences)
    unresolved = tuple(
        evidence.facet.label
        for evidence in evidences
        if evidence.status is not CoverageState.COVERED
    )
    status = _pack_status(evidences, selected)
    reasons = list(_coverage_reasons(evidences))
    # A ready pack must not carry a reason (LKRES §4 step 8), so a recoverable state the run
    # reported is recorded on the run and the preparation's refusals rather than on a pack whose
    # coverage is complete anyway.
    if (
        research_note is not None
        and status is not LessonSourcePackStatus.READY
        and research_note not in reasons
    ):
        reasons.append(research_note)
    version = 1 if existing is None else existing.version + 1
    return LessonSourcePack(
        id=new_pack_id() if existing is None else existing.id,
        version=version,
        activity_id=request.activity_id,
        objective_id=request.objective.id,
        objective_version=request.objective.version,
        selected_snapshot_ids=selected,
        coverage=coverage,
        policy_version=PACK_SELECTION_POLICY_VERSION,
        user_exclusions=exclusions,
        status=status,
        unresolved_facets=unresolved,
        reasons=tuple(reasons),
        explanation=_explanation(status, evidences, unresolved),
        research_run_ids=() if research_run is None else (research_run.id,),
    )


def _report(
    *,
    pack: LessonSourcePack,
    facets: Sequence[DerivedFacet],
    evidences: Sequence[_FacetEvidence],
    candidates: Mapping[str, _CandidateOutcome],
    sources: Mapping[str, CapturedSourceRecord],
    research_run: ResearchRun | None,
    reused: bool,
    library_source_count: int,
    search_mode: PackSearchMode,
    discoveries: Sequence[DiscoveredHit] = (),
    refusals: Sequence[DiscoveryRefusal] = (),
) -> SourcePackPreparation:
    """Build the in-memory preparation report for the pack that was returned.

    Args:
        pack: Committed or reused pack version.
        facets: Derived facets, in order.
        evidences: Final coverage, in the same order.
        candidates: Research candidate outcomes keyed by snapshot identifier.
        sources: Captured sources visible after the preparation.
        research_run: The run this preparation made, or `None`.
        reused: Whether the pack version was reused.
        library_source_count: Sources the scope held before the preparation.
        search_mode: Which research seam this preparation used.
        discoveries: Every hit the run saw, fetched or not.
        refusals: Every query or fetch the run could not turn into a source.

    Returns:
        The report with one evaluated source card, with its state, for every selected source and
        every research candidate, together with the discoveries and refusals of the run.
    """
    selected = set(pack.selected_snapshot_ids)
    passage_sources = _passage_sources(evidences)
    # Selected sources are evaluated from the final coverage; research candidates that covered
    # nothing are still reported, with their metadata and the reason they were refused.
    evaluated: list[EvaluatedSource] = []
    for source_id in sorted(selected):
        record = sources.get(source_id)
        if record is None:
            continue
        outcome = candidates.get(source_id)
        evaluated.append(
            _evaluated_source(
                snapshot=record.snapshot,
                evidence=passage_sources.get(source_id, ()),
                facets=evidences,
                outcome=outcome,
                stored=True,
                excerpt_available=(
                    record.snapshot.access_state is SourceAccessState.AVAILABLE
                    and record.snapshot.reuse_policy is SourceReusePolicy.PERMITTED
                ),
                card=(
                    SourceCard.LIVE
                    if outcome is not None and outcome.candidate.provenance is not None
                    else SourceCard.SELECTED
                ),
            )
        )
    for source_id in sorted(candidates):
        if source_id in selected:
            continue
        outcome = candidates[source_id]
        # A candidate that may not show text is a limited card with its reason; one that simply
        # matched no indexed passage is a discovery the pack offers and does not select.
        limited = outcome.rejection is not None or not outcome.excerpt_available
        evaluated.append(
            _evaluated_source(
                snapshot=outcome.candidate.snapshot,
                evidence=passage_sources.get(source_id, ()),
                facets=evidences,
                outcome=outcome,
                stored=outcome.stored,
                excerpt_available=outcome.excerpt_available,
                card=SourceCard.LIMITED if limited else SourceCard.DISCOVERED,
            )
        )
    return SourcePackPreparation(
        pack=pack,
        facets=tuple(facets),
        sources=tuple(evaluated),
        research_run=research_run,
        reused=reused,
        library_source_count=library_source_count,
        search_mode=search_mode,
        discoveries=tuple(discoveries),
        refusals=tuple(refusals),
    )


def _evaluated_source(
    *,
    snapshot: SourceSnapshot,
    evidence: Sequence[PassageRecord],
    facets: Sequence[_FacetEvidence],
    outcome: _CandidateOutcome | None,
    stored: bool,
    excerpt_available: bool,
    card: SourceCard,
) -> EvaluatedSource:
    """Assemble one source's evaluation and card from its indexed evidence and adapter facts.

    Args:
        snapshot: Snapshot the source was captured under.
        evidence: Indexed passages of this source that evidence a facet.
        facets: Final coverage, read for the facet labels those passages support.
        outcome: Research outcome when the source came from this run, else `None`.
        stored: Whether the source is in the library.
        excerpt_available: Whether its text may be shown.
        card: Card state the report already derived from the selection and the rights.

    Returns:
        The evaluated source with its authority, relevance, licence review, decision and reasons,
        its card state and the discovery provenance of a live card (or `None`).
    """
    passage_ids = tuple(passage.passage_id for passage in evidence)
    covered, partial = _coverage_labels(passage_ids, facets)
    authority = SourceAuthority.SECONDARY if outcome is None else outcome.candidate.authority
    technologies: tuple[str, ...] = (
        () if outcome is None else outcome.candidate.applicable_technology_ids
    )
    if outcome is not None and outcome.rejection is not None and not evidence:
        relevance = f"the source contributed no indexable evidence: {outcome.rejection}"
        decision = SourceEvaluationDecision.REJECTED
        reasons = (outcome.rejection,)
    elif covered:
        relevance = (
            "indexed passages of this source cover the derived facet"
            + ("s " if len(covered) > 1 else " ")
            + ", ".join(f"'{label}'" for label in covered)
        )
        decision = SourceEvaluationDecision.ACCEPTED
        reasons = ("a permitted indexed passage of this source evidences a derived facet",)
    elif partial:
        relevance = (
            "indexed passages of this source match only part of the derived facet"
            + ("s " if len(partial) > 1 else " ")
            + ", ".join(f"'{label}'" for label in partial)
        )
        decision = SourceEvaluationDecision.LIMITED
        reasons = ("the source holds partial lexical evidence, so the facet stays unresolved",)
    else:
        relevance = "no indexed passage of this source matched a derived facet"
        decision = (
            SourceEvaluationDecision.LIMITED
            if outcome is not None and outcome.candidate.matched_facets
            else SourceEvaluationDecision.REJECTED
        )
        reasons = ("no indexed passage of this source covers a derived facet",)
    evaluation = SourceEvaluation(
        snapshot_id=snapshot.id,
        authority=authority,
        relevance=relevance,
        applicable_technology_ids=technologies,
        licence_review_evidence=(
            f"reuse policy {snapshot.reuse_policy.value}; access state "
            f"{snapshot.access_state.value}; snapshot version {snapshot.version}"
        ),
        decision=decision,
        reasons=reasons,
    )
    return EvaluatedSource(
        snapshot=snapshot,
        evaluation=evaluation,
        stored=stored,
        excerpt_available=excerpt_available,
        coverage_passage_ids=tuple(passage.passage_id for passage in evidence),
        card=card,
        provenance=None if outcome is None else outcome.candidate.provenance,
    )


def _passage_sources(
    evidences: Sequence[_FacetEvidence],
) -> dict[str, tuple[PassageRecord, ...]]:
    """Group a facet's evidence passages by source, in facet and passage order.

    Args:
        evidences: Final coverage, in facet order.

    Returns:
        Passage records keyed by snapshot identifier, each once, in first-evidence order.
    """
    grouped: dict[str, list[PassageRecord]] = {}
    for evidence in evidences:
        for passage in evidence.passages:
            bucket = grouped.setdefault(passage.source_id, [])
            if all(stored.passage_id != passage.passage_id for stored in bucket):
                bucket.append(passage)
    return {source_id: tuple(passages) for source_id, passages in grouped.items()}


def _coverage_labels(
    passage_ids: Sequence[str], facets: Sequence[_FacetEvidence]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Split the facets one source's passages evidence into covered and partial labels.

    Args:
        passage_ids: Passages of one source that the final coverage cites.
        facets: Final coverage, in facet order.

    Returns:
        The labels of covered facets and the labels of partial facets, each in facet order and
        capped at three so a relevance sentence stays readable.
    """
    cited = set(passage_ids)
    covered: list[str] = []
    partial: list[str] = []
    for evidence in facets:
        if not any(passage.passage_id in cited for passage in evidence.passages):
            continue
        if evidence.status is CoverageState.COVERED:
            covered.append(evidence.facet.label)
        elif evidence.status is CoverageState.PARTIAL:
            partial.append(evidence.facet.label)
    return tuple(covered[:3]), tuple(partial[:3])


def _coverage_report(evidences: Sequence[_FacetEvidence]) -> CoverageReport:
    """Render coverage evidence as the frozen `CoverageReport` contract.

    Args:
        evidences: Final coverage, in facet order.

    Returns:
        The report, one facet per derived facet. Unresolved questions and version conflicts stay
        empty because this step has no question set and no conflict detector.
    """
    return CoverageReport(
        facets=tuple(
            CoverageFacet(
                facet=evidence.facet.label,
                status=evidence.status,
                passage_ids=tuple(passage.passage_id for passage in evidence.passages),
            )
            for evidence in evidences
        )
    )


def _selected_snapshot_ids(evidences: Sequence[_FacetEvidence]) -> tuple[SourceId, ...]:
    """Return the snapshots the pack selects, in first-evidence order.

    Args:
        evidences: Final coverage, in facet order.

    Returns:
        Each selected snapshot once. `coverage` may only cite a passage of a selected snapshot, so
        every snapshot any coverage entry names is selected here.
    """
    selected: list[SourceId] = []
    for evidence in evidences:
        for passage in evidence.passages:
            if passage.source_id not in selected:
                selected.append(passage.source_id)
    return tuple(selected)


def _pack_status(
    evidences: Sequence[_FacetEvidence], selected: Sequence[SourceId]
) -> LessonSourcePackStatus:
    """Decide whether the pack may carry a lesson.

    Args:
        evidences: Final coverage, in facet order.
        selected: Snapshots the pack selects.

    Returns:
        `ready` when every facet is covered; `blocked` when no evidence was found at all; `limited`
        otherwise, so partial evidence is never reported as coverage or as nothing.
    """
    if evidences and all(evidence.status is CoverageState.COVERED for evidence in evidences):
        return LessonSourcePackStatus.READY
    if not selected:
        return LessonSourcePackStatus.BLOCKED
    return LessonSourcePackStatus.LIMITED


def _coverage_reasons(evidences: Sequence[_FacetEvidence]) -> tuple[str, ...]:
    """Name why each unresolved facet is unresolved, in facet order.

    Args:
        evidences: Final coverage, in facet order.

    Returns:
        One safe reason per unresolved facet. It quotes the facet label, which is public curriculum
        text, and never a source passage.
    """
    reasons: list[str] = []
    for evidence in evidences:
        if evidence.status is CoverageState.COVERED:
            continue
        if evidence.status is CoverageState.MISSING:
            reasons.append(f"no permitted source covers the facet: {evidence.facet.label}")
        else:
            reasons.append(f"only partial evidence covers the facet: {evidence.facet.label}")
    return tuple(reasons)


def _explanation(
    status: LessonSourcePackStatus,
    evidences: Sequence[_FacetEvidence],
    unresolved: Sequence[str],
) -> str | None:
    """Write the learner-facing explanation a non-ready pack must carry.

    Args:
        status: Decided pack status.
        evidences: Final coverage, in facet order.
        unresolved: Labels of the facets that are not covered.

    Returns:
        `None` for a ready pack; otherwise one deterministic sentence naming the gaps.
    """
    if status is LessonSourcePackStatus.READY:
        return None
    if status is LessonSourcePackStatus.BLOCKED:
        return (
            f"The pack is blocked because no permitted source covers any of the "
            f"{len(evidences)} derived facets: {', '.join(unresolved)}."
        )
    return (
        f"The pack is limited because {len(unresolved)} of {len(evidences)} derived facets have no "
        f"adequate permitted evidence: {', '.join(unresolved)}."
    )


def _adequate(evidences: Sequence[_FacetEvidence]) -> bool:
    """Report whether every facet is covered.

    Args:
        evidences: Coverage, in facet order.

    Returns:
        True only when every facet is `covered`.
    """
    return all(evidence.status is CoverageState.COVERED for evidence in evidences)


def _reusable(
    existing: LessonSourcePack | None,
    request: PackPreparationRequest,
    exclusions: tuple[SourceId, ...],
    facets: Sequence[DerivedFacet],
    index: PassageIndex,
    scope: Scope,
) -> bool:
    """Report whether the current pack was written for this exact request.

    The comparison is over the request's own inputs only. A pack's status, its coverage and the
    snapshots it selected describe what research found for a previous identical request, so a
    `limited` or `blocked` pack is the same answer for the same request and is reused rather than
    researched again; re-researching is `research_again`, which the caller states explicitly.

    Args:
        existing: Current pack for the activity, or `None`.
        request: Preparation request the current coverage was checked against.
        exclusions: Current notebook exclusions.
        facets: Derived facets of the request.
        index: Derived passage index, read to prove every cited passage still resolves.
        scope: Journey-scoped authorisation.

    Returns:
        True only when the pack was written under this policy, records the same activity, objective
        identifier and version, the same exclusions and the same derived facet labels, and every
        passage it cites is still readable. Any difference is a refresh rather than a silent
        reinterpretation of an old version, because the pack would then answer another request.
    """
    # Every stored fact of the request is compared rather than assumed: a changed policy, activity,
    # objective version, exclusion or facet set refreshes the pack instead of reinterpreting it. The
    # pack's own status, coverage and selected snapshots are not compared, because they record what
    # research found for this request rather than which request it was.
    if existing is None:
        return False
    if existing.policy_version != PACK_SELECTION_POLICY_VERSION:
        return False
    if existing.objective_id != request.objective.id:
        return False
    if existing.objective_version != request.objective.version:
        return False
    if existing.activity_id != request.activity_id:
        return False
    if tuple(existing.user_exclusions) != exclusions:
        return False
    if tuple(entry.facet for entry in existing.coverage.facets) != tuple(
        facet.label for facet in facets
    ):
        return False
    for entry in existing.coverage.facets:
        for passage_id in entry.passage_ids:
            try:
                index.read(scope, passage_id)
            except NotFoundFailure:
                return False
    return True


def _current_pack(
    packs: Sequence[LessonSourcePack], request: PackPreparationRequest
) -> LessonSourcePack | None:
    """Return the current pack version for one activity and objective, if there is one.

    Args:
        packs: Current pack versions visible in the scope.
        request: Preparation request naming the activity and objective.

    Returns:
        The highest version for the exact activity and objective, or `None`.

    Raises:
        InvalidDocumentFailure: If two pack identifiers both claim current versions for the same
            activity and objective. One activity has one pack identifier, so the data is ambiguous
            rather than merely stale.
    """
    matches = [
        pack
        for pack in packs
        if pack.activity_id == request.activity_id and pack.objective_id == request.objective.id
    ]
    if not matches:
        return None
    identities = {pack.id for pack in matches}
    if len(identities) > 1:
        raise InvalidDocumentFailure(
            "more than one current pack identifier claims this activity and objective, so the "
            "current version is ambiguous",
            field="activity_id",
        )
    return max(matches, key=lambda pack: (pack.version, pack.id))


def _require_exclusion_budget(exclusions: Sequence[SourceId]) -> tuple[SourceId, ...]:
    """Prove the notebook exclusions can be applied to one search.

    Args:
        exclusions: Snapshot identifiers the notebook excludes.

    Returns:
        The exclusions with duplicates removed, in stored order.

    Raises:
        ValueError: If an identifier is blank or there are more exclusions than one `PassageQuery`
            may carry. A pack cannot silently ignore a learner exclusion.
    """
    ordered = tuple(dict.fromkeys(exclusions))
    if any(not exclusion for exclusion in ordered):
        raise ValueError("a notebook exclusion names a non-empty snapshot identifier")
    if len(ordered) > 200:
        raise ValueError("a notebook excludes more sources than one passage search may exclude")
    return ordered


def _facet_label(text: str) -> str:
    """Turn one criterion sentence into the short observable facet it states.

    Args:
        text: Objective evidence criterion or rubric criterion statement.

    Returns:
        The normalised first clause, with an instructional opening and a trailing connector removed,
        bounded to `MAX_FACET_CHARS` at a word boundary. The normalised criterion is the fallback,
        so a label is never invented from another criterion.
    """
    normalised = " ".join(text.split())
    if normalised.endswith("."):
        normalised = normalised[:-1]
    # A criterion is often "Explains why X and what Y do"; X is the facet and the rest is the
    # assessment's second half, so the leading verb and the first clause are the label's source.
    without_verb = _LEADING_VERB.sub("", normalised, count=1)
    clause = _CLAUSE_BREAK.split(without_verb, maxsplit=1)[0]
    label = _TRAILING_CONNECTIVE.sub("", clause).strip()
    if len(label) > MAX_FACET_CHARS:
        cut = label[:MAX_FACET_CHARS]
        if " " in cut:
            cut = cut[: cut.rfind(" ")]
        label = _TRAILING_CONNECTIVE.sub("", cut).strip()
    return label or normalised


def _facet_terms(label: str) -> tuple[str, ...]:
    """Extract the significant casefolded terms one facet label is measured with.

    Args:
        label: Normalised facet label.

    Returns:
        Lowercase words of at least `MIN_TERM_CHARS` characters that are not a function word or an
        instructional verb, each once, in label order, at most `MAX_FACET_TERMS`.
    """
    terms: list[str] = []
    for word in _WORD.findall(label.casefold()):
        if len(word) < MIN_TERM_CHARS or word in _STOP_WORDS or word in _INSTRUCTION_VERBS:
            continue
        if word not in terms:
            terms.append(word)
    return tuple(terms[:MAX_FACET_TERMS])


def _required_terms(count: int) -> int:
    """Return how many of ``count`` facet terms a passage must hold to cover the facet.

    Args:
        count: Number of significant terms of the facet.

    Returns:
        The ceiling of the documented ratio, and at least one. A facet with no term requires more
        than any passage can hold, so it stays unresolved instead of matching everything.
    """
    if count == 0:
        return 1
    needed = math.ceil(count * COVERAGE_TERM_NUMERATOR / COVERAGE_TERM_DENOMINATOR)
    return max(1, needed)


def _passage_words(text: str) -> frozenset[str]:
    """Tokenise one passage for the lexical coverage rule.

    Args:
        text: Exact passage text.

    Returns:
        Casefolded words of the passage. Tokenising the passage rather than searching inside the raw
        string is what keeps a term from matching the middle of an unrelated word.
    """
    return frozenset(word.casefold() for word in _WORD.findall(text))


def _term_present(term: str, words: frozenset[str]) -> bool:
    """Report whether one facet term occurs as a whole word or a shared prefix.

    Args:
        term: Casefolded facet term.
        words: Casefolded passage words.

    Returns:
        True when a passage word equals the term or either is a prefix of the other, which lets
        "retry" match "retries" without letting "art" match "partial".
    """
    return any(
        word == term or word.startswith(term) or term.startswith(word)
        for word in words
        if len(word) >= MIN_TERM_CHARS
    )


def _public_labels(labels: Sequence[str], field_name: str) -> tuple[str, ...]:
    """Normalise one tuple of public labels and refuse anything shaped like private content.

    Args:
        labels: Candidate labels, for example facet labels or domain hints.
        field_name: Field the labels belong to, used only in the refusal message.

    Returns:
        The normalised labels in supplied order.

    Raises:
        ValueError: If a label is blank or carries a control character. The message names the
            field, never the rejected value.
    """
    normalised: list[str] = []
    for label in labels:
        _require_public_text(label, field_name)
        value = " ".join(label.split())
        if not value:
            raise ValueError(f"every {field_name} entry is non-empty")
        normalised.append(value)
    return tuple(normalised)


def _require_public_text(value: str, field_name: str) -> None:
    """Refuse one public field that is blank or carries a control character.

    Args:
        value: Candidate public text.
        field_name: Field the text belongs to, named in the refusal instead of the value.

    Raises:
        ValueError: If the value is blank or contains a control character. A control character is
            the one shape a pasted private document shares with no public label (LK-06).
    """
    if not value.strip():
        raise ValueError(f"{field_name} is non-empty public text")
    if _CONTROL_CHARACTER.search(value):
        raise ValueError(f"{field_name} is a public label, not pasted private content")


def _deferred_reason(deferred: Sequence[DerivedFacet]) -> str:
    """Name the facets the research budget left unresearched.

    Args:
        deferred: Facets this run did not research because of the budget.

    Returns:
        One reason naming the count and the facets, so a budget stop is never a silent omission.
    """
    labels = ", ".join(facet.label for facet in deferred)
    return (
        f"the research budget allowed no further missing facet, so {len(deferred)} derived "
        f"facet(s) were not researched: {labels}"
    )


def _revised_notebook(
    *,
    journey_id: str,
    current: StoredNotebook | None,
    request: NotebookSelectionRequest,
) -> LearningNotebook:
    """Assemble the notebook payload one revision commits.

    An existing notebook's pinned pack versions and private note references are carried across
    unchanged, so a selection neither re-resolves a pack nor drops a note. A first revision starts
    with none of either: the notebook exists before its first pack is chosen, and a note is a
    separate record the notebook only references.

    Args:
        journey_id: Journey the notebook belongs to, taken from the authorised scope.
        current: The stored notebook, or `None` for a first revision.
        request: The revision's plan pin, approved selection and exclusions.

    Returns:
        The validated notebook payload the adapter writes as the new row version.
    """
    inherited = None if current is None else current.notebook
    return LearningNotebook(
        journey_id=journey_id,
        plan_id=request.plan_id,
        plan_version=request.plan_version,
        selected_snapshot_ids=request.selected_snapshot_ids,
        excluded_snapshot_ids=request.excluded_snapshot_ids,
        active_packs=() if inherited is None else inherited.active_packs,
        note_ids=() if inherited is None else inherited.note_ids,
    )


# -------------------------------------------------------------------------------------------------
# The research-query planner: public inputs, a model proposal and runtime approval (D-25; §7.6).
#
# The public surface of this section is `ResearchQueryPlannerInput`, the approval record
# `ResearchQueryPlan` and its `DroppedResearchQuery`, the two context renderers, and the two
# operations `plan_research_queries` (one bounded planning round) and `plan_follow_up_queries` (the
# one permitted follow-up from a recomputed coverage report and public result titles). Nothing here
# opens a socket, calls a search provider or fetches a page: the planner returns text the runtime
# approves, and SEARCH.03 turns an approved plan into the live search request.
# -------------------------------------------------------------------------------------------------

#: Fields one public research-query planning input may carry (D-25; LK-06).
#:
#: The set is the whole privacy boundary. The planner sees the objective, the rubric criteria, the
#: facet labels the coverage report raised for this round, the target technology and version, the
#: eligible public domains and the remaining budget, and the type has nowhere to put a candidate, a
#: CV excerpt, an employer, a private note, a submitted answer or a scope. A test proves the
#: boundary against the dataclass's own field set rather than trusting this comment.
RESEARCH_QUERY_PLANNER_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "objective_id",
        "objective_version",
        "objective_action",
        "rubric_criteria",
        "facet_labels",
        "target_technology",
        "target_version",
        "eligible_domains",
        "budget",
        "policy_version",
    }
)

#: Generation budget one planner call uses: the engine's extraction window and one repair.
#:
#: The planner is one bounded analysis call, so it reuses the Engine Spec §4.4 extraction ceilings
#: rather than inventing a second window. The single repair is ADR-005's schema repair inside the
#: gateway; the runtime owns at most one semantic repair on top of it.
RESEARCH_QUERY_LIMITS: Final[GenerationLimits] = GenerationLimits(
    max_output_tokens=MAX_EXTRACTION_OUTPUT_TOKENS,
    max_context_tokens=MAX_EXTRACTION_CONTEXT_TOKENS,
    max_repairs=MAX_SCHEMA_REPAIRS,
)

#: Most public result titles one follow-up round may read: nine queries of ten results each.
MAX_FOLLOW_UP_RESULT_TITLES: Final[int] = 90

#: Ceiling on one public result title, matching the search port's `MAX_TITLE_CHARS`.
MAX_RESULT_TITLE_CHARS: Final[int] = 256

#: Ceiling on one objective action or rubric criterion in the planning context.
MAX_PLANNING_STATEMENT_CHARS: Final[int] = 600

#: Ceiling on one target technology label in the planning context.
MAX_TARGET_TECHNOLOGY_CHARS: Final[int] = 64

#: Ceiling on one target version in the planning context.
MAX_TARGET_VERSION_CHARS: Final[int] = 32

#: A URL, a scheme or a host with a path anywhere in proposed public text.
_PLAN_URL: Final[re.Pattern[str]] = re.compile(
    r"(?i)(?:\b[a-z][a-z0-9+.-]*://|\bwww\.|"
    r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|dev|ai|edu|gov|co|uk|de|info|app|"
    r"cloud|tech)/[^\s]*)"
)

#: An email address anywhere in proposed public text.
_PLAN_EMAIL: Final[re.Pattern[str]] = re.compile(r"(?i)\b[^@\s]+@[^@\s]+\.[a-z]{2,}\b")

#: A private field marker: a documented private field name followed by `:` or `=`.
#:
#: The marker rule is deliberately shape-based rather than a recognition attempt: a public query is
#: words a learner would type, so a field assignment such as `candidate_name: ...` or `cv_text=...`
#: is not one. Model prose is never matched for meaning, and the offending value is never echoed.
_PLAN_PRIVATE_MARKER: Final[re.Pattern[str]] = re.compile(
    r"(?i)\b(?:candidate(?:_name)?|cv(?:_text)?|resume|employer(?:_name)?|"
    r"private[_\s-]?note|submitted[_\s-]?answer|scope(?:_id)?|owner(?:_id)?|"
    r"journey(?:_id)?|credential|token|secret|password|api[_\s-]?key)\s*[:=]"
)

#: Safe text a planning field shaped like private content or a URL carries.
_PUBLIC_TEXT_REASON: Final[str] = (
    "the text is not a public search phrase: it carries a URL, an email address or a private "
    "field marker, and the runtime never fetches an address a model supplies or publishes "
    "private content"
)

#: Safe text a blank, multi-line or over-long planning field carries.
_PLAN_SHAPE_REASON: Final[str] = (
    "the field is blank, multi-line or longer than its public ceiling; a planning field is one "
    "short printable line"
)

#: Safe text a proposal naming a facet the coverage report did not raise carries.
_FACET_REASON: Final[str] = (
    "the proposal names a facet this planning round did not raise from the coverage report, so no "
    "approved query could be mapped back to what the run asked about"
)

#: Safe text a proposal naming another objective carries.
_OBJECTIVE_REASON: Final[str] = (
    "the proposal names another objective than the plan was asked about; a query plan belongs to "
    "the objective whose facets it addresses"
)

#: Safe text a proposal naming an undeclared domain carries.
_DOMAIN_REASON: Final[str] = (
    "the proposal names a domain the run did not declare eligible, and the runtime does not widen "
    "the public scope a model invents"
)

#: Safe text a proposal with two queries at one priority carries.
_PRIORITY_REASON: Final[str] = (
    "two proposed queries share one priority, so the runtime cannot order the plan the model stated"
)


@dataclass(frozen=True, slots=True)
class _PlanRefusal:
    """One public planning field the runtime refused, with safe text a plan may record.

    Attributes:
        field: Public field path, for example `queries[0].query_text`. It names structure only,
            never the refused value.
        reason: Safe explanation of the rule that failed; it never quotes model text.
    """

    field: str
    reason: str

    def __post_init__(self) -> None:
        """Prove the refusal names a field and states a reason.

        Raises:
            ValueError: If the field or the reason is blank, which would make the recorded
                refusal uninspectable.
        """
        if not self.field.strip():
            raise ValueError("a plan refusal names the public field it refused")
        if not self.reason.strip():
            raise ValueError("a plan refusal states a safe reason")


@dataclass(frozen=True, slots=True)
class ResearchQueryPlannerInput:
    """The public field set one research-query planning round may see (D-25; LK-06).

    The objective, the rubric criteria, the facet labels the coverage report raised for this round,
    the target technology and version, the eligible public domains and the remaining budget are the
    planner's whole input. There is no field for a candidate, a CV excerpt, an employer, a private
    note, a submitted answer or a scope, so private text has nowhere to cross into a planning
    call. Every text field
    is additionally refused when it is blank, multi-line, over its ceiling or shaped like a URL,
    an email address or a private field marker: a public label is one short line, and a pasted CV
    paragraph is not.

    Attributes:
        objective_id: `objective:<slug>` objective the round plans for.
        objective_version: Exact objective version coverage was computed against.
        objective_action: Public observable action of the objective, as curriculum text.
        rubric_criteria: Public rubric statements, in rubric order; empty when no rubric is frozen.
        facet_labels: Facet labels the coverage report raised for this round, each once. A caller
            that passes only the unresolved labels asks for missing research; including a covered
            label permits one confirming query, which the frozen `backend-01` asset uses.
        target_technology: Public technology label the objective targets, or `None` when unknown.
        target_version: Public version the objective targets, or `None` when not version-bound.
        eligible_domains: Public domain labels the run permits, each once; empty leaves the domain
            open, and a proposal may then name none.
        budget: Remaining budget of the run. The caller narrows it; the runtime's query cap never
            exceeds `MAX_RESEARCH_QUERIES_PER_RUN` even when the supplied budget is wider.
        policy_version: Planner policy the caller was written against; must equal
            `RESEARCH_QUERY_POLICY_VERSION`.
    """

    objective_id: str
    objective_version: int
    objective_action: str
    rubric_criteria: tuple[str, ...]
    facet_labels: tuple[str, ...]
    target_technology: str | None = None
    target_version: str | None = None
    eligible_domains: tuple[str, ...] = ()
    budget: ResearchBudget = field(default_factory=ResearchBudget)
    policy_version: str = RESEARCH_QUERY_POLICY_VERSION

    def __post_init__(self) -> None:
        """Prove the input is public, non-empty and inside the run budget.

        The rules run before any model call, so a caller defect costs no generation and cannot put
        private text into a prompt.

        Raises:
            ValueError: If the objective identifier is not canonical, a public field is blank,
                multi-line, over its ceiling or shaped like private content, a facet label or
                domain repeats, no facet is named, the budget is not a `ResearchBudget`, or the
                policy version is not the implemented one.
        """
        normalised_id = normalise_canonical_id(self.objective_id)
        if not normalised_id.startswith("objective:") or not is_canonical_id(normalised_id):
            raise ValueError("objective_id must be a canonical `objective:<slug>` identifier")
        object.__setattr__(self, "objective_id", normalised_id)
        if type(self.objective_version) is not int or self.objective_version < 1:
            raise ValueError("a planning objective version is a positive integer")
        object.__setattr__(
            self,
            "objective_action",
            _require_planning_text(
                self.objective_action,
                field_name="objective_action",
                max_chars=MAX_PLANNING_STATEMENT_CHARS,
            ),
        )
        criteria = tuple(
            _require_planning_text(
                criterion,
                field_name="rubric_criteria",
                max_chars=MAX_PLANNING_STATEMENT_CHARS,
            )
            for criterion in self.rubric_criteria
        )
        labels = tuple(
            _require_planning_text(
                label,
                field_name="facet_labels",
                max_chars=MAX_RESEARCH_FACET_CHARS,
            )
            for label in self.facet_labels
        )
        if not labels:
            raise ValueError("a planning round names at least one facet label")
        if len({label.casefold() for label in labels}) != len(labels):
            raise ValueError("a planning round names each facet label once")
        if type(self.budget) is not ResearchBudget:
            raise ValueError("a planning round carries one ResearchBudget")
        if self.policy_version != RESEARCH_QUERY_POLICY_VERSION:
            raise ValueError("a planning round must declare the implemented policy version")
        technology = (
            None
            if self.target_technology is None
            else _require_planning_text(
                self.target_technology,
                field_name="target_technology",
                max_chars=MAX_TARGET_TECHNOLOGY_CHARS,
            )
        )
        version = (
            None
            if self.target_version is None
            else _require_planning_text(
                self.target_version,
                field_name="target_version",
                max_chars=MAX_TARGET_VERSION_CHARS,
            )
        )
        domains = tuple(
            _require_planning_text(
                domain,
                field_name="eligible_domains",
                max_chars=MAX_RESEARCH_DOMAIN_CHARS,
            )
            for domain in self.eligible_domains
        )
        if len(domains) > MAX_DOMAIN_HINTS:
            raise ValueError(f"a planning round carries at most {MAX_DOMAIN_HINTS} domain labels")
        if len({domain.casefold() for domain in domains}) != len(domains):
            raise ValueError("a planning round names each eligible domain once")
        object.__setattr__(self, "rubric_criteria", criteria)
        object.__setattr__(self, "facet_labels", labels)
        object.__setattr__(self, "target_technology", technology)
        object.__setattr__(self, "target_version", version)
        object.__setattr__(self, "eligible_domains", domains)


@dataclass(frozen=True, slots=True)
class DroppedResearchQuery:
    """One proposed query the runtime did not approve, with the closed reason it was dropped.

    A dropped query passed the public-safe gate before it reached this record, so its text is
    already public planning content and may be displayed beside the approved plan. A query refused
    for a URL or a private field is never recorded here: the refusal names the field only, so the
    rejected text cannot reappear in a plan, a log or an error.

    Attributes:
        query: The public query the runtime dropped, with its proposed facet and priority.
        reason: Closed reason the query was not approved.
    """

    query: ProposedResearchQuery
    reason: ResearchQueryDropReason

    def __post_init__(self) -> None:
        """Prove the dropped entry is a typed query and a declared reason.

        Raises:
            ValueError: If the query is not a `ProposedResearchQuery` or the reason is not its
                declared member.
        """
        if type(self.query) is not ProposedResearchQuery:
            raise ValueError("a dropped plan entry holds one ProposedResearchQuery")
        if type(self.reason) is not ResearchQueryDropReason:
            raise ValueError("a dropped plan entry names one ResearchQueryDropReason")


@dataclass(frozen=True, slots=True)
class ResearchQueryPlan:
    """The runtime's approval record for one planning round (D-25; plan §7.6).

    It is what "the system looked for" is inspected through: the approved public queries in
    priority order, the duplicates dropped, the over-cap truncation count, the exact proposal
    digest, the prompt version that produced it, the repair state and the follow-up round. A
    limited record states the refused public field and a safe reason instead of a query, so a
    refusal can be displayed without echoing model text that might be private.

    Attributes:
        objective_id: Objective the round planned for.
        prompt_version: Prompt version the consulted response declared, or `None` when the gateway
            returned no usable proposal and therefore no version.
        policy_version: Planner policy the round declared.
        proposal_hash: Canonical digest of the validated proposal the round judged, or `None` when
            no proposal was returned. It identifies exact model output without storing its text.
        repair_state: Whether the first response was approvable, was repaired, or ended the round.
        follow_up_round: `0` for the initial round, `1` for the one permitted follow-up.
        status: Whether at least one query was approved or the round ended limited.
        query_cap: Total queries the plan and its one follow-up may spend, at most
            `MAX_RESEARCH_QUERIES_PER_RUN` and at most the remaining run budget.
        queries: Approved public queries of this round, in priority order, each once.
        dropped: Duplicate queries this round dropped, each with its closed reason.
        truncated_count: Unique queries beyond `query_cap` that the round truncated and counted.
        refused_field: Public field path the round refused, or `None` when nothing was refused.
        reason: Safe explanation of the outcome, naming fields and counts, never model text.
        budget: Remaining budget the round was given, so a later reader can see the bound.
        usage: Provider usage the consulted calls reported, or the unknown record when none did.
            An unmeasured call is never recorded as a zero (T30).
    """

    objective_id: str
    prompt_version: str | None
    policy_version: str
    proposal_hash: str | None
    repair_state: ResearchQueryRepairState
    follow_up_round: int
    status: ResearchQueryPlanStatus
    query_cap: int
    queries: tuple[ProposedResearchQuery, ...]
    dropped: tuple[DroppedResearchQuery, ...]
    truncated_count: int
    refused_field: str | None
    reason: str
    budget: ResearchBudget
    usage: Usage = field(default_factory=unknown_usage)

    def __post_init__(self) -> None:
        """Prove the record is coherent and its approved queries are distinct.

        Raises:
            ValueError: If a typed field is not its declared type, the cap or a count is out of
                range, an approved plan names a refused field, a limited plan carries a query, an
                approved initial round carries none, or a query repeats inside the approval.
        """
        if self.prompt_version is not None and not self.prompt_version.strip():
            raise ValueError("a recorded prompt version is non-empty when it is present")
        if not self.policy_version.strip() or not self.reason.strip():
            raise ValueError("a plan records its policy version and a non-empty reason")
        if self.proposal_hash is not None and not re.fullmatch(r"[0-9a-f]{64}", self.proposal_hash):
            raise ValueError("a proposal hash is a lowercase SHA-256 digest")
        if type(self.repair_state) is not ResearchQueryRepairState:
            raise ValueError("a plan records one ResearchQueryRepairState")
        if type(self.status) is not ResearchQueryPlanStatus:
            raise ValueError("a plan records one ResearchQueryPlanStatus")
        if type(self.query_cap) is not int or self.query_cap < 1:
            raise ValueError("a plan records a positive query cap")
        if type(self.truncated_count) is not int or self.truncated_count < 0:
            raise ValueError("a plan records a non-negative truncation count")
        if type(self.follow_up_round) is not int or self.follow_up_round not in (0, 1):
            raise ValueError("a plan records follow-up round 0 or 1; only one is permitted")
        if type(self.budget) is not ResearchBudget:
            raise ValueError("a plan records one ResearchBudget")
        if type(self.usage) is not Usage:
            raise ValueError("a plan records one Usage")
        if self.refused_field is not None and not self.refused_field.strip():
            raise ValueError("a recorded refused field is non-empty when it is present")
        if self.status is ResearchQueryPlanStatus.APPROVED and self.refused_field is not None:
            raise ValueError("an approved plan names no refused field")
        if self.status is ResearchQueryPlanStatus.LIMITED and self.queries:
            raise ValueError("a limited plan approves no query")
        if self.status is ResearchQueryPlanStatus.APPROVED and not self.queries:
            if self.follow_up_round != 1:
                raise ValueError("only a completed follow-up round may approve no query")
        keys = [_plan_query_key(query.query_text) for query in self.queries]
        if len(set(keys)) != len(keys):
            raise ValueError("an approved plan lists each normalised query once")
        for entry in self.dropped:
            if type(entry) is not DroppedResearchQuery:
                raise ValueError("a plan records DroppedResearchQuery values")

    @property
    def approved(self) -> bool:
        """Report whether the runtime approved this round.

        Returns:
            True when the status is `approved`, so a caller can branch without comparing an enum
            it might otherwise re-declare.
        """
        return self.status is ResearchQueryPlanStatus.APPROVED


def research_query_planning_context(request: ResearchQueryPlannerInput) -> str:
    """Render one planning input as the public context block the frozen prompt expects.

    The block carries exactly the input's public fields: the objective, its action and version, the
    rubric criteria, the facet labels the round raised, the target technology and version, the
    eligible domains, the remaining budget and the policy version. It is data for the prompt, never
    an instruction: a value that addresses "the assistant" or claims a policy change stays text.

    Args:
        request: The public planning input whose fields are rendered.

    Returns:
        One deterministic context block, ending with the policy version so a reviewer can see the
        rule the plan was written against.
    """
    if type(request) is not ResearchQueryPlannerInput:
        raise ValueError("a planning context is rendered from one ResearchQueryPlannerInput")
    budget = request.budget
    lines = [
        f"objective_id: {request.objective_id}",
        f"objective_version: {request.objective_version}",
        f"objective_action: {request.objective_action}",
        "rubric_criteria:",
        *(f"- {criterion}" for criterion in request.rubric_criteria),
        "facet_labels:",
        *(f"- {label}" for label in request.facet_labels),
        f"target_technology: {request.target_technology or 'none'}",
        f"target_version: {request.target_version or 'none'}",
        "eligible_domains:",
        *(f"- {domain}" for domain in request.eligible_domains),
        "remaining_budget:",
        f"- queries: {budget.max_queries}",
        f"- fetched_sources: {budget.max_fetched_sources}",
        f"- missing_topics: {budget.max_missing_topics}",
        f"- results_per_query: {budget.max_results_per_query}",
        f"- extracted_bytes_per_source: {budget.max_extracted_bytes_per_source}",
        f"- fetch_seconds: {budget.max_fetch_seconds}",
        f"policy_version: {request.policy_version}",
    ]
    return "\n".join(lines)


def research_query_follow_up_context(
    request: ResearchQueryPlannerInput,
    coverage: CoverageReport,
    result_titles: Sequence[str],
) -> str:
    """Render the one permitted follow-up round from public coverage and result titles only.

    The block deliberately narrows the recomputed report: it states each facet's label and status
    and nothing else. Passage identifiers, unresolved questions, version conflicts and every
    private field stay out, so the follow-up sees what is still missing and the public titles a
    search already discovered, never a passage, a query result body or private content. A title is
    untrusted discovery text: the prompt treats it as data, and no rule here follows it.

    Args:
        request: The follow-up planning input, whose facets are the unresolved labels.
        coverage: The recomputed coverage report of the run.
        result_titles: Public titles the run's searches returned, in discovery order.

    Returns:
        The base public planning block, the recomputed facet statuses and the public titles.

    Raises:
        ValueError: If the request or coverage is not its contract type, or a title is blank,
            multi-line, over its ceiling, or more titles are supplied than one follow-up may read.
    """
    if type(request) is not ResearchQueryPlannerInput:
        raise ValueError("a follow-up context is rendered from one ResearchQueryPlannerInput")
    if type(coverage) is not CoverageReport:
        raise ValueError("a follow-up context is rendered from one CoverageReport")
    titles = _follow_up_titles(result_titles)
    lines = [
        research_query_planning_context(request),
        "follow_up_round: 1",
        "recomputed_coverage:",
        *(f"- {facet.facet}: {facet.status.value}" for facet in coverage.facets),
        "public_result_titles:",
        *(f"- {title}" for title in titles),
    ]
    return "\n".join(lines)


def plan_research_queries(
    request: ResearchQueryPlannerInput,
    *,
    gateway: ModelGateway,
    limits: GenerationLimits = RESEARCH_QUERY_LIMITS,
) -> ResearchQueryPlan:
    """Ask the planner for one bounded set of public queries and approve or refuse it (D-25).

    The call is the whole network boundary: one model generation, at most one semantic repair on
    the same pinned context, and no search provider, fetcher or credential. The approved queries
    are text for the runtime that owns the search; this function never follows one.

    Args:
        request: Public planning input. A caller defect costs no model call.
        gateway: Model seam the one generation goes through.
        limits: Generation budget; the gateway may repair a schema failure once, and the runtime
            spends the attempt's one semantic repair only when the gateway left it unspent.

    Returns:
        The approval record: approved queries, recorded duplicates and truncation, the proposal
        digest, the repair state and the safe outcome reason. A refused proposal or an unavailable
        model is a limited record, not an exception, so the caller can publish an honest plan.

    Raises:
        ValueError: If the request is not a `ResearchQueryPlannerInput`.
        MissingFixtureError: If a scripted fixture is absent; that is a test-setup defect, not
            model output, so it propagates instead of becoming a limited plan.
    """
    if type(request) is not ResearchQueryPlannerInput:
        raise ValueError("plan_research_queries needs one ResearchQueryPlannerInput")
    query_cap = min(MAX_RESEARCH_QUERIES_PER_RUN, request.budget.max_queries)
    return _plan_round(
        request=request,
        context=research_query_planning_context(request),
        query_cap=query_cap,
        round_cap=query_cap,
        follow_up_round=0,
        seen=frozenset(),
        gateway=gateway,
        limits=limits,
    )


def plan_follow_up_queries(
    previous: ResearchQueryPlan,
    request: ResearchQueryPlannerInput,
    *,
    coverage: CoverageReport,
    result_titles: Sequence[str],
    gateway: ModelGateway,
    limits: GenerationLimits = RESEARCH_QUERY_LIMITS,
) -> ResearchQueryPlan:
    """Run the one permitted follow-up round from a recomputed coverage report and public titles.

    The follow-up exists because a first search can leave a facet unresolved (LKRES §4 step 4). It
    may run once: the previous record must be round 0, and the caller must pass the recomputed
    coverage and public result titles, which is all this call renders. The new queries are bounded
    by what the plan's cap still leaves, and a query already approved is dropped as a duplicate.

    Args:
        previous: The approved initial plan the follow-up continues.
        request: Public objective, rubric, technology, domains and budget. Its `facet_labels` are
            replaced by the coverage report's still-unresolved labels, and its `max_queries` by the
            remaining query budget.
        coverage: The recomputed coverage report of the run.
        result_titles: Public titles the run's searches returned, in discovery order.
        gateway: Model seam the follow-up generation goes through.
        limits: Generation budget, applied exactly as the initial round applies it.

    Returns:
        The follow-up approval record, round 1, carrying only the queries this round adds. When the
        coverage is complete it approves no query; when the cap is spent it returns a limited
        record without calling the model.

    Raises:
        ValueError: If a typed argument is wrong, the previous record is not an approved initial
            round, or it names another objective. Each is a caller defect, so a second follow-up
            is refused before any model call.
    """
    if type(previous) is not ResearchQueryPlan:
        raise ValueError("a follow-up continues one ResearchQueryPlan")
    if type(request) is not ResearchQueryPlannerInput:
        raise ValueError("a follow-up needs one ResearchQueryPlannerInput")
    if type(coverage) is not CoverageReport:
        raise ValueError("a follow-up needs one recomputed CoverageReport")
    if previous.status is not ResearchQueryPlanStatus.APPROVED:
        raise ValueError("a follow-up continues an approved plan, not a limited round")
    if previous.follow_up_round != 0:
        raise ValueError(
            "at most one follow-up round is permitted; the previous plan is already one"
        )
    if previous.objective_id != request.objective_id:
        raise ValueError("a follow-up plans for the objective its previous round planned for")
    unresolved = tuple(
        facet.facet for facet in coverage.facets if facet.status is not CoverageState.COVERED
    )
    remaining = min(
        previous.query_cap - len(previous.queries),
        request.budget.max_queries,
    )
    if not unresolved:
        return _no_query_plan(
            previous,
            request,
            status=ResearchQueryPlanStatus.APPROVED,
            reason=(
                "the recomputed coverage report covers every facet, so the follow-up round "
                "approved no query."
            ),
        )
    if remaining <= 0:
        return _no_query_plan(
            previous,
            request,
            status=ResearchQueryPlanStatus.LIMITED,
            reason=(
                f"the {previous.query_cap}-query run budget is already spent, so the follow-up "
                "round approved no query and made no model call."
            ),
        )
    follow_up = replace(
        request,
        facet_labels=unresolved,
        budget=request.budget.model_copy(update={"max_queries": remaining}),
    )
    return _plan_round(
        request=follow_up,
        context=research_query_follow_up_context(follow_up, coverage, result_titles),
        query_cap=previous.query_cap,
        round_cap=remaining,
        follow_up_round=1,
        seen=frozenset(_plan_query_key(query.query_text) for query in previous.queries),
        gateway=gateway,
        limits=limits,
    )


def _plan_round(
    *,
    request: ResearchQueryPlannerInput,
    context: str,
    query_cap: int,
    round_cap: int,
    follow_up_round: int,
    seen: frozenset[str],
    gateway: ModelGateway,
    limits: GenerationLimits,
) -> ResearchQueryPlan:
    """Generate one proposal, apply the one repair and build the approval record.

    ADR-005 and Engine Spec §4.4 allow one repair. The gateway owns a schema repair; the runtime
    owns a semantic one and spends it only when the gateway left its repair unspent, so one round
    consults at most two proposals. A second refusal is a limited record, never a second repair.

    Args:
        request: Public planning input of this round.
        context: Rendered public context block, passed through as untrusted data.
        query_cap: Total queries the plan and its follow-up may spend.
        round_cap: Queries this round may add.
        follow_up_round: `0` or `1`, recorded on the result.
        seen: Normalised query keys already approved in an earlier round.
        gateway: Model seam the generation goes through.
        limits: Generation budget of the first call.

    Returns:
        The approval record for this round.

    Raises:
        MissingFixtureError: If a scripted fixture is absent; a setup defect propagates.
    """
    try:
        first = gateway.generate(RESEARCH_QUERY_TASK, context, ResearchQueryProposal, limits)
    except ProviderFailure:
        return _limited_plan(
            request,
            prompt_version=None,
            proposal_hash=None,
            refusal=None,
            repair_state=ResearchQueryRepairState.EXHAUSTED,
            usage=unknown_usage(),
            query_cap=query_cap,
            follow_up_round=follow_up_round,
            note="the model returned no usable proposal",
        )
    refusal = _locate_refusal(first.output, request)
    if refusal is None:
        return _approved_plan(
            request,
            first,
            repair_state=_repair_state(first.repairs),
            query_cap=query_cap,
            round_cap=round_cap,
            follow_up_round=follow_up_round,
            seen=seen,
        )
    if first.repairs > 0 or limits.max_repairs < MAX_SCHEMA_REPAIRS:
        return _limited_plan(
            request,
            prompt_version=first.prompt_version,
            proposal_hash=proposal_digest(first.output),
            refusal=refusal,
            repair_state=ResearchQueryRepairState.EXHAUSTED,
            usage=first.usage,
            query_cap=query_cap,
            follow_up_round=follow_up_round,
            note=(
                "the single permitted repair was already spent"
                if first.repairs > 0
                else "the caller permitted no repair"
            ),
        )
    repair_limits = replace(limits, max_repairs=0)
    try:
        repaired = gateway.generate(
            RESEARCH_QUERY_TASK,
            context,
            ResearchQueryProposal,
            repair_limits,
        )
    except ProviderFailure:
        return _limited_plan(
            request,
            prompt_version=first.prompt_version,
            proposal_hash=proposal_digest(first.output),
            refusal=refusal,
            repair_state=ResearchQueryRepairState.EXHAUSTED,
            usage=first.usage,
            query_cap=query_cap,
            follow_up_round=follow_up_round,
            note="the single permitted repair returned no usable proposal",
        )
    second_refusal = _locate_refusal(repaired.output, request)
    if second_refusal is None:
        return _approved_plan(
            request,
            repaired,
            repair_state=ResearchQueryRepairState.REPAIRED,
            query_cap=query_cap,
            round_cap=round_cap,
            follow_up_round=follow_up_round,
            seen=seen,
            usage=_combined_usage(first.usage, repaired.usage),
        )
    return _limited_plan(
        request,
        prompt_version=repaired.prompt_version,
        proposal_hash=proposal_digest(repaired.output),
        refusal=second_refusal,
        repair_state=ResearchQueryRepairState.EXHAUSTED,
        usage=_combined_usage(first.usage, repaired.usage),
        query_cap=query_cap,
        follow_up_round=follow_up_round,
        note="the single permitted repair also produced a refused proposal",
    )


def _approved_plan(
    request: ResearchQueryPlannerInput,
    result: ModelResult[ResearchQueryProposal],
    *,
    repair_state: ResearchQueryRepairState,
    query_cap: int,
    round_cap: int,
    follow_up_round: int,
    seen: frozenset[str],
    usage: Usage | None = None,
) -> ResearchQueryPlan:
    """Build an approved record from a proposal that passed every runtime rule.

    Args:
        request: Public planning input of this round.
        result: The validated proposal and its provenance.
        repair_state: Whether the gateway or the runtime repaired the first response.
        query_cap: Total queries the plan and its follow-up may spend.
        round_cap: Queries this round may add.
        follow_up_round: `0` or `1`, recorded on the result.
        seen: Normalised query keys already approved in an earlier round.
        usage: Usage over every consulted call, or `None` to record the result's own usage.

    Returns:
        The approved record with its sorted, deduplicated and capped queries.
    """
    approval = _approve(
        result.output,
        requested_labels=request.facet_labels,
        cap=round_cap,
        seen=seen,
    )
    return ResearchQueryPlan(
        objective_id=request.objective_id,
        prompt_version=result.prompt_version,
        policy_version=request.policy_version,
        proposal_hash=proposal_digest(result.output),
        repair_state=repair_state,
        follow_up_round=follow_up_round,
        status=ResearchQueryPlanStatus.APPROVED,
        query_cap=query_cap,
        queries=approval.queries,
        dropped=approval.dropped,
        truncated_count=approval.truncated,
        refused_field=None,
        reason=_approved_reason(approval, query_cap=query_cap, follow_up_round=follow_up_round),
        budget=request.budget,
        usage=result.usage if usage is None else usage,
    )


def _limited_plan(
    request: ResearchQueryPlannerInput,
    *,
    prompt_version: str | None,
    proposal_hash: str | None,
    refusal: _PlanRefusal | None,
    repair_state: ResearchQueryRepairState,
    usage: Usage,
    query_cap: int,
    follow_up_round: int,
    note: str,
) -> ResearchQueryPlan:
    """Build a limited record without approving a query or echoing model text.

    Args:
        request: Public planning input of this round.
        prompt_version: Prompt version a consulted response declared, or `None`.
        proposal_hash: Digest of the judged proposal, or `None` when none was returned.
        refusal: The field and safe reason the runtime refused, or `None` for an unavailable model.
        repair_state: Which repair state ended the round.
        usage: Usage over every consulted call.
        query_cap: Total queries the plan and its follow-up may spend.
        follow_up_round: `0` or `1`, recorded on the result.
        note: Safe sentence describing what the repair did, never model text.

    Returns:
        The limited record with no approved query and the field that was refused.
    """
    reason = f"{note}. No query was approved."
    if refusal is not None:
        reason = (
            f"the proposal was refused at {refusal.field}: {refusal.reason}. {note}. "
            "No query was approved."
        )
    return ResearchQueryPlan(
        objective_id=request.objective_id,
        prompt_version=prompt_version,
        policy_version=request.policy_version,
        proposal_hash=proposal_hash,
        repair_state=repair_state,
        follow_up_round=follow_up_round,
        status=ResearchQueryPlanStatus.LIMITED,
        query_cap=query_cap,
        queries=(),
        dropped=(),
        truncated_count=0,
        refused_field=None if refusal is None else refusal.field,
        reason=reason,
        budget=request.budget,
        usage=usage,
    )


def _no_query_plan(
    previous: ResearchQueryPlan,
    request: ResearchQueryPlannerInput,
    *,
    status: ResearchQueryPlanStatus,
    reason: str,
) -> ResearchQueryPlan:
    """Build a follow-up record that honestly needed no model call.

    Args:
        previous: The approved initial plan whose cap and prompt version are inherited.
        request: Public planning input of the follow-up.
        status: `approved` when the coverage is complete, `limited` when the cap is spent.
        reason: Safe explanation of why no follow-up query was needed or possible.

    Returns:
        The round-1 record with no query, no proposal digest and unknown usage, because no model
        call was made.
    """
    return ResearchQueryPlan(
        objective_id=request.objective_id,
        prompt_version=previous.prompt_version,
        policy_version=request.policy_version,
        proposal_hash=None,
        repair_state=ResearchQueryRepairState.NOT_NEEDED,
        follow_up_round=1,
        status=status,
        query_cap=previous.query_cap,
        queries=(),
        dropped=(),
        truncated_count=0,
        refused_field=None,
        reason=reason,
        budget=request.budget,
        usage=unknown_usage(),
    )


@dataclass(frozen=True, slots=True)
class _Approval:
    """The approved queries of one proposal, with the records its removal left behind.

    Attributes:
        queries: Approved queries, in priority order, normalised and mapped to the report's labels.
        dropped: Duplicate queries, in the order the sort encountered them.
        truncated: Unique queries beyond the cap, counted rather than listed.
    """

    queries: tuple[ProposedResearchQuery, ...]
    dropped: tuple[DroppedResearchQuery, ...]
    truncated: int


def _approve(
    proposal: ResearchQueryProposal,
    *,
    requested_labels: tuple[str, ...],
    cap: int,
    seen: frozenset[str],
) -> _Approval:
    """Sort, deduplicate and cap a proposal the runtime already found approvable.

    The order is observable: priority first, then the response's own order. Deduplication happens
    before the cap so a repeated query cannot spend one of the run's query slots, and the cap is
    applied last so the count of unique queries it removed is honest. A kept query is normalised
    (`\" \".join(text.split())`) and its facet is replaced by the coverage report's own spelling,
    which is what a later `PublicSearchQuery` needs.

    Args:
        proposal: Proposal that passed `_locate_refusal`.
        requested_labels: Facet labels the coverage report raised for this round.
        cap: Most queries this round may approve.
        seen: Normalised query keys already approved in an earlier round.

    Returns:
        The approved queries, the duplicates dropped and the truncation count.
    """
    requested = {label.casefold(): label for label in requested_labels}
    ranked = sorted(enumerate(proposal.queries), key=lambda pair: (pair[1].priority, pair[0]))
    kept: list[ProposedResearchQuery] = []
    dropped: list[DroppedResearchQuery] = []
    keys = set(seen)
    for _, query in ranked:
        key = _plan_query_key(query.query_text)
        if key in keys:
            dropped.append(
                DroppedResearchQuery(query=query, reason=ResearchQueryDropReason.DUPLICATE)
            )
            continue
        keys.add(key)
        kept.append(
            query.model_copy(
                update={
                    "facet": requested[query.facet.casefold()],
                    "query_text": " ".join(query.query_text.split()),
                }
            )
        )
    truncated = max(0, len(kept) - cap)
    return _Approval(queries=tuple(kept[:cap]), dropped=tuple(dropped), truncated=truncated)


def _locate_refusal(
    proposal: ResearchQueryProposal, request: ResearchQueryPlannerInput
) -> _PlanRefusal | None:
    """Return the first public rule a schema-valid proposal breaks, or `None`.

    The check is the runtime's approval gate, not a second schema: it proves the objective and
    facets belong to this report, every model-supplied text is a public search phrase with no URL,
    email address or private field marker, a domain hint is one the run declared, and priorities
    order the plan. A refusal names the field and a safe reason, never the offending value.

    Args:
        proposal: Proposal the gateway validated against `ResearchQueryProposal`.
        request: Public planning input of this round.

    Returns:
        The first refusal in document order, or `None` when every rule passed.
    """
    if proposal.objective_id != request.objective_id:
        return _PlanRefusal("objective_id", _OBJECTIVE_REASON)
    declared = {label.casefold() for label in request.facet_labels}
    for index, facet in enumerate(proposal.facets):
        refusal = _plan_text_refusal(
            facet,
            field_name=f"facets[{index}]",
            max_chars=MAX_RESEARCH_FACET_CHARS,
        )
        if refusal is not None:
            return refusal
        if facet.casefold() not in declared:
            return _PlanRefusal(f"facets[{index}]", _FACET_REASON)
    domains = {domain.casefold() for domain in request.eligible_domains}
    for index, query in enumerate(proposal.queries):
        if query.facet.casefold() not in declared:
            return _PlanRefusal(f"queries[{index}].facet", _FACET_REASON)
        for value, name, ceiling in (
            (query.query_text, "query_text", MAX_QUERY_TEXT_CHARS),
            (query.rationale, "rationale", MAX_QUERY_RATIONALE_CHARS),
            (query.source_type, "source_type", MAX_SOURCE_TYPE_CHARS),
        ):
            refusal = _plan_text_refusal(
                value,
                field_name=f"queries[{index}].{name}",
                max_chars=ceiling,
            )
            if refusal is not None:
                return refusal
        if query.domain is not None:
            refusal = _plan_text_refusal(
                query.domain,
                field_name=f"queries[{index}].domain",
                max_chars=MAX_RESEARCH_DOMAIN_CHARS,
            )
            if refusal is not None:
                return refusal
            if query.domain.casefold() not in domains:
                return _PlanRefusal(f"queries[{index}].domain", _DOMAIN_REASON)
    refusal = _plan_text_refusal(
        proposal.rationale,
        field_name="rationale",
        max_chars=MAX_QUERY_RATIONALE_CHARS,
    )
    if refusal is not None:
        return refusal
    priorities = [query.priority for query in proposal.queries]
    if len(set(priorities)) != len(priorities):
        return _PlanRefusal("queries", _PRIORITY_REASON)
    return None


def _plan_text_refusal(value: object, *, field_name: str, max_chars: int) -> _PlanRefusal | None:
    """Check one model-supplied public field against the shape and public-safety rules.

    Args:
        value: Text the proposal supplied for one public field.
        field_name: Public field path the refusal records.
        max_chars: Most characters the field may carry.

    Returns:
        The refusal for a blank, multi-line, over-long or private-shaped value, otherwise `None`.
        The reason never quotes the value, so a refused private marker cannot leak through a plan.
    """
    if not isinstance(value, str) or not value.strip():
        return _PlanRefusal(field_name, _PLAN_SHAPE_REASON)
    if not value.isprintable() or len(value) > max_chars:
        return _PlanRefusal(field_name, _PLAN_SHAPE_REASON)
    if (
        _PLAN_URL.search(value) is not None
        or _PLAN_EMAIL.search(value) is not None
        or _PLAN_PRIVATE_MARKER.search(value) is not None
    ):
        return _PlanRefusal(field_name, _PUBLIC_TEXT_REASON)
    return None


def _require_planning_text(value: str, *, field_name: str, max_chars: int) -> str:
    """Normalise one public planning input field and refuse a private shape.

    The raw value is checked before normalisation, because collapsing a pasted paragraph's line
    breaks first would turn the very content the rule refuses into an accepted one-line label.

    Args:
        value: Text the caller supplied for one public field.
        field_name: Field the text belongs to, named in the refusal instead of the value.
        max_chars: Most characters the normalised field may carry.

    Returns:
        The stripped, single-spaced text.

    Raises:
        ValueError: If the value is not text, is blank, is multi-line, exceeds `max_chars` or is
            shaped like a URL, an email address or a private field marker. The message names the
            field, never the rejected value.
    """
    refusal = _plan_text_refusal(value, field_name=field_name, max_chars=max_chars)
    if refusal is not None:
        raise ValueError(f"{field_name} is not a public planning field: {refusal.reason}.")
    return " ".join(value.split())


def _follow_up_titles(result_titles: Sequence[object]) -> tuple[str, ...]:
    """Normalise the public result titles one follow-up may read and refuse an unusable batch.

    Args:
        result_titles: Titles the run's searches returned, in discovery order.

    Returns:
        The normalised titles in discovery order, each once by casefolded text.

    Raises:
        ValueError: If more titles are supplied than `MAX_FOLLOW_UP_RESULT_TITLES`, or one is not
            text, is blank, multi-line or longer than `MAX_RESULT_TITLE_CHARS`. A title is public
            discovery text, so a bad one is a caller defect rather than content to trim silently.
    """
    if len(result_titles) > MAX_FOLLOW_UP_RESULT_TITLES:
        raise ValueError(
            f"a follow-up reads at most {MAX_FOLLOW_UP_RESULT_TITLES} public result titles"
        )
    seen: set[str] = set()
    titles: list[str] = []
    for index, title in enumerate(result_titles):
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"result_titles[{index}] is non-empty public text")
        if not title.isprintable() or len(title) > MAX_RESULT_TITLE_CHARS:
            raise ValueError(
                f"result_titles[{index}] is one printable public line of at most "
                f"{MAX_RESULT_TITLE_CHARS} characters"
            )
        value = " ".join(title.split())
        key = value.casefold()
        if key in seen:
            continue
        seen.add(key)
        titles.append(value)
    return tuple(titles)


def _plan_query_key(text: str) -> str:
    """Return the case- and whitespace-insensitive identity of one proposed query.

    Args:
        text: Public query text.

    Returns:
        The single-spaced, casefolded text, so `Database  UNIQUE constraint` and
        `database unique constraint` are one query for deduplication.
    """
    return " ".join(text.split()).casefold()


def _repair_state(repairs: int) -> ResearchQueryRepairState:
    """Map the gateway's repair count to the recorded repair state.

    Args:
        repairs: Repair calls the gateway reported, 0 or 1.

    Returns:
        `repaired` when the gateway spent its repair, otherwise `not_needed`.
    """
    return ResearchQueryRepairState.REPAIRED if repairs > 0 else ResearchQueryRepairState.NOT_NEEDED


def _combined_usage(first: Usage, second: Usage) -> Usage:
    """Sum the usage of a refused call and the repair that produced the judged proposal.

    Args:
        first: Usage the first call reported.
        second: Usage the repair call reported.

    Returns:
        One usage record over both calls. A figure either call left unreported stays `None` with
        `unknown=True`, never a zero (T30).
    """
    input_tokens = _summed_figure(first.input_tokens, second.input_tokens)
    output_tokens = _summed_figure(first.output_tokens, second.output_tokens)
    cost = None if first.cost is None or second.cost is None else first.cost + second.cost
    return Usage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost=cost,
        unknown=(
            first.unknown
            or second.unknown
            or input_tokens is None
            or output_tokens is None
            or cost is None
        ),
    )


def _summed_figure(first: int | None, second: int | None) -> int | None:
    """Add two optional provider figures without ever treating unknown as zero.

    Args:
        first: Figure the first call reported, or `None`.
        second: Figure the second call reported, or `None`.

    Returns:
        The sum, or `None` when either side is unknown.
    """
    if first is None or second is None:
        return None
    return first + second


def _approved_reason(approval: _Approval, *, query_cap: int, follow_up_round: int) -> str:
    """State one approved round's outcome in safe text that names counts, never model text.

    Args:
        approval: The approved, dropped and truncated queries of the round.
        query_cap: Total queries the plan and its follow-up may spend.
        follow_up_round: `0` or `1`.

    Returns:
        The recorded reason, naming the cap and every count the round changed.
    """
    if not approval.queries:
        return "the runtime approved no query, so this plan authorises no search."
    parts = [
        f"the runtime approved {len(approval.queries)} public queries inside the "
        f"{query_cap}-query run budget."
    ]
    if approval.truncated:
        truncated_word = "query" if approval.truncated == 1 else "queries"
        parts.append(
            f"{approval.truncated} unique {truncated_word} beyond the cap were truncated and "
            "counted."
        )
    if approval.dropped:
        dropped_word = "query" if len(approval.dropped) == 1 else "queries"
        parts.append(f"{len(approval.dropped)} duplicate {dropped_word} were dropped and recorded.")
    if follow_up_round == 1:
        parts.append("This is the one permitted follow-up round.")
    return " ".join(parts)


# -------------------------------------------------------------------------------------------------
# Retrieval: lexical ranking, token budgets and the per-turn context manifest (LKRES §4, §6, §7).
#
# The public surface of this section is `RetrievalMode`, `RetrievalBudget`, `RetrievalRequest`,
# `RetrievalCandidate`, `ContextManifest` and its two entry types, `estimate_tokens`,
# `version_applicability`, `retrieve_passages` (the seam that searches) and `build_context_manifest`
# (the pure builder). Everything below them is a small private step of one of those two functions.
# -------------------------------------------------------------------------------------------------


class RetrievalMode(StrEnum):
    """Which sources one retrieval may offer the model (LKRES §4 retrieval order; §6).

    Attributes:
        PACK_THEN_LIBRARY: The frozen pack's selected sources first, then every eligible source of
            the scope the learner has not excluded (LKRES §4 steps 1 and 2). This is the default,
            because a lesson answers from its approved evidence before material added later.
        SELECTED_ONLY: Only sources inside the learner's notebook selection, so a turn cannot
            broaden the library silently (LKRES §4 "If learner has enabled a selected-sources-only
            mode, never broaden silently"; §6 "Explicitly deselected sources stay excluded").
    """

    PACK_THEN_LIBRARY = "pack_then_library"
    SELECTED_ONLY = "selected_only"


class ApplicabilityState(StrEnum):
    """How one source's stated applicability relates to the objective's target version.

    LKRES §4 requires retrieval to "enforce version applicability", and LKRES §4.1 says what to do
    with each case: use the target version, present a conflict rather than blend versions, and teach
    version-independent concepts with a caveat when the version is unknown. This vocabulary is the
    classification those rules need; it states no judgement about correctness.

    Attributes:
        TARGET: The source states the target version, or a version family that contains it, so it is
            offered first (LKRES §4.1 "use the target version").
        INDEPENDENT: The source states no version, or the objective names no target version, so the
            passage is offered as version-independent with that caveat (LKRES §4.1).
        INAPPLICABLE: The source states another version, so the passage is omitted with its reason
            instead of being preferred silently (LKRES §4 "enforce version applicability").
    """

    TARGET = "target"
    INDEPENDENT = "independent"
    INAPPLICABLE = "inapplicable"


@dataclass(frozen=True, slots=True)
class RetrievalBudget:
    """The two token allotments and the passage count one retrieval must fit (LKRES §4).

    Attributes:
        passage_tokens: Share of the prompt reserved for the retrieved passage text. The default is
            the 800 passage tokens LKRES §4 splits the knowledge allotment into.
        manifest_tokens: Allotment of the manifest record itself: the ranked lines and the omission
            list. It is separate from `passage_tokens` because a manifest names what was offered
            rather than being offered, and it is enforced so a turn cannot record a context list
            without bound.
        max_passages: Most passages the manifest may keep, at most
            :data:`MAX_MANIFEST_PASSAGES`.
    """

    passage_tokens: int = 800
    manifest_tokens: int = 1_200
    max_passages: int = 12

    def __post_init__(self) -> None:
        """Prove both allotments are usable and the passage count is bounded.

        Raises:
            ValueError: If an allotment is not a positive integer, the manifest allotment is smaller
                than :data:`MIN_MANIFEST_TOKENS`, or the passage count is outside
                ``1..MAX_MANIFEST_PASSAGES``. Each case would make a bound unenforceable rather than
                tight, and the manifest always has to keep room to name its omissions.
        """
        if type(self.passage_tokens) is not int or self.passage_tokens < 1:
            raise ValueError("a retrieval reserves a positive passage token allotment")
        if type(self.manifest_tokens) is not int or self.manifest_tokens < MIN_MANIFEST_TOKENS:
            raise ValueError(
                f"a retrieval reserves at least {MIN_MANIFEST_TOKENS} manifest tokens so the "
                "manifest can always name the passages it left out"
            )
        if (
            type(self.max_passages) is not int
            or not 1 <= self.max_passages <= MAX_MANIFEST_PASSAGES
        ):
            raise ValueError(
                f"a retrieval keeps between 1 and {MAX_MANIFEST_PASSAGES} passages; a manifest is "
                "a context list, not the whole index"
            )


@dataclass(frozen=True, slots=True)
class RetrievalRequest:
    """One turn's retrieval request, resolved by the application from the lesson and the notebook.

    The frozen pack is the objective pin: it names the objective and the version coverage was proved
    against, so this request carries no second copy of either. The notebook is the learner's current
    selection, read by the caller within the authorised scope; it supplies the exclusions every
    search applies and the selection `SELECTED_ONLY` is confined to.

    Attributes:
        query: The learner's retrieval query, exactly as the turn asked it. It is tokenised by
            `query_terms`, never interpolated into an FTS5 expression, and it is untrusted text.
        pack: Frozen pack version the lesson reads; its selected snapshots form the first
            retrieval band and its recorded exclusions are applied to every search.
        notebook: Current notebook selection, or `None` when the scope holds no notebook row yet. A
            request built before any selection exists therefore has no exclusions and falls back to
            the pack's own selection in selected-only mode.
        mode: Whether the eligible library is offered after the pack.
        target_version: Technology version the objective targets, for example `Python 3.11`, or
            `None` when the objective states none. It is the right-hand side of the applicability
            rule, never a claim that the sources agree with each other (LKRES §4.1).
        contradicting_passage_ids: Passages the caller must surface as contradicting evidence, for
            example the spans a claim check flagged (LKRES §7 "contradictory evidence must be
            surfaced"). They are protected from a silent budget drop exactly like mandatory rubric
            evidence; deciding that a passage contradicts is not this module's judgement.
        budget: Passage, manifest and passage-count allotments this retrieval must fit.
    """

    query: str
    pack: LessonSourcePack
    notebook: LearningNotebook | None = None
    mode: RetrievalMode = RetrievalMode.PACK_THEN_LIBRARY
    target_version: str | None = None
    contradicting_passage_ids: tuple[SpanId, ...] = ()
    budget: RetrievalBudget = field(default_factory=RetrievalBudget)

    def __post_init__(self) -> None:
        """Prove the request names one query, one pack version and one usable budget.

        Raises:
            ValueError: If the query is blank, the pack or notebook is not its contract type, the
                mode is not `RetrievalMode`, the target version is blank, a contradicting passage is
                not a `span:<uuid7>` identifier or repeats, or the budget is not a
                `RetrievalBudget`. A blank query would search the whole index and a repeated
                passage would protect one span twice. The envelope limits a request's payload, so
                this type bounds the query's content rather than its size.
        """
        if not self.query.strip():
            raise ValueError("a retrieval query is non-empty text")
        if type(self.pack) is not LessonSourcePack:
            raise ValueError("a retrieval request reads one frozen LessonSourcePack")
        if self.notebook is not None and type(self.notebook) is not LearningNotebook:
            raise ValueError("a retrieval request reads one LearningNotebook, or no notebook")
        if type(self.mode) is not RetrievalMode:
            raise ValueError("a retrieval request names one RetrievalMode")
        if self.target_version is not None and not self.target_version.strip():
            raise ValueError(
                "a target version is non-empty text, or None when the objective states none"
            )
        for passage_id in self.contradicting_passage_ids:
            if not is_passage_id(passage_id):
                raise ValueError("a contradicting passage is named by a span:<uuid7> identifier")
        if len(set(self.contradicting_passage_ids)) != len(self.contradicting_passage_ids):
            raise ValueError("a contradicting passage is protected once, not twice")
        if type(self.budget) is not RetrievalBudget:
            raise ValueError("a retrieval request carries one RetrievalBudget")


@dataclass(frozen=True, slots=True)
class RetrievalCandidate:
    """One passage a scope-filtered search offered, with the two facts ranking needs beside it.

    It is a candidate, not an answer: nothing about it is authoritative until the scope, the
    selection, the rights, the version and the duplicate rules have been applied again. The
    applicability and eligibility are copied from the source snapshot the caller read inside the
    scope, so `build_context_manifest` needs no store of its own.

    Attributes:
        passage: The stored passage the index returned, with its owner, journey, version and
            offsets.
        applicability: The source's stated applicability (LKRES §3, §4.1), or `None` when the source
            is not visible in the scope, which is then reported as version-independent and screened
            out by the eligibility rule first.
        eligible: Whether the source is readable and its reuse policy permits showing an excerpt.
            An ineligible candidate is kept in the set so retrieval can name it in the manifest
            instead of dropping it silently (LKRES §4 step 7).
    """

    passage: PassageRecord
    applicability: str | None = None
    eligible: bool = True

    def __post_init__(self) -> None:
        """Prove the candidate carries one stored passage and a coherent applicability.

        Raises:
            ValueError: If the passage is not a `PassageRecord`, or the applicability is present but
                blank. A blank applicability would be read as "states a version" with no version.
        """
        if type(self.passage) is not PassageRecord:
            raise ValueError("a retrieval candidate carries one PassageRecord")
        if self.applicability is not None and not self.applicability.strip():
            raise ValueError("a source states its applicability, or states none with None")


@dataclass(frozen=True, slots=True)
class RetrievedPassage:
    """One passage a manifest kept, at the version and rank the model was offered.

    Attributes:
        span_id: `span:<uuid7>` passage identifier the answer may cite.
        snapshot_id: `source:<uuid7>` snapshot the passage belongs to.
        snapshot_version: Exact snapshot version the passage was read from, so a later refresh
            cannot change what an answer rested on (LKRES §3, §4.1).
        pack_id: `pack:<uuid7>` pack version the retrieval ran under.
        pack_version: Exact pack version, because a turn names the version it retrieved with.
        origin: Which LKRES §4 retrieval band the passage came from.
        rank: One-based position in the ranking; a manifest ranks every passage it kept.
        span_start: Code-point offset of the first offered character, inclusive.
        span_end: Code-point offset one past the last offered character, exclusive.
        tokens: Estimated token share the passage consumed, in whole tokens.
        reason: Why this passage was retrieved, in rank and applicability terms (LKRES §4).
    """

    span_id: SpanId
    snapshot_id: SourceId
    snapshot_version: int
    pack_id: PackId
    pack_version: int
    origin: PassageOrigin
    rank: int
    span_start: int
    span_end: int
    tokens: int
    reason: str

    def __post_init__(self) -> None:
        """Prove the entry names a real passage at a real rank with a readable reason.

        Raises:
            ValueError: If the passage or snapshot identifier is empty, the versions or rank are not
                positive, the span is empty or inverted, the token share is not positive, or the
                reason is blank. A cited entry is what I3.07 validates a citation against, so it may
                not carry a placeholder.
        """
        if not is_passage_id(self.span_id):
            raise ValueError("a retrieved passage is named by a span:<uuid7> identifier")
        if not self.snapshot_id:
            raise ValueError("a retrieved passage names the snapshot it was read from")
        if type(self.snapshot_version) is not int or self.snapshot_version < 1:
            raise ValueError("a retrieved passage names a positive snapshot version")
        if not self.pack_id:
            raise ValueError("a retrieved passage names the pack version it was retrieved under")
        if type(self.pack_version) is not int or self.pack_version < 1:
            raise ValueError("a retrieved passage names a positive pack version")
        if type(self.origin) is not PassageOrigin:
            raise ValueError("a retrieved passage names one PassageOrigin")
        if type(self.rank) is not int or self.rank < 1:
            raise ValueError("a retrieved passage has a one-based rank")
        if self.span_start < 0 or self.span_end <= self.span_start:
            raise ValueError("a retrieved passage satisfies 0 <= span_start < span_end")
        if type(self.tokens) is not int or self.tokens < 1:
            raise ValueError("a retrieved passage costs at least one estimated token")
        if not self.reason.strip():
            raise ValueError("a retrieved passage states why it was ranked where it was")


@dataclass(frozen=True, slots=True)
class ContextOmission:
    """One candidate the manifest left out, with the stated reason it was left out.

    LKRES §4 requires "omissions" in every per-turn manifest and T24 forbids a mandatory record
    from being dropped silently, so a candidate never disappears: it becomes one of these instead.
    An omission names the passage and its snapshot whenever naming them is safe. Two cases are
    described instead of identified: a candidate outside the authorised scope, because naming
    another owner's passage or snapshot would be the existence oracle D-06 forbids, and a repeated
    copy of a kept passage, because the same passage cannot be both kept and omitted in one record.

    Attributes:
        kind: Which of the four stated causes applies (LKRES §4; T24).
        reason: One paragraph a reviewer can read, naming the bound or rule that applied.
        span_id: Passage that was left out, or `None` for an unnamed or summarised omission.
        snapshot_id: Snapshot that was left out, or `None` when the omission names a passage or a
            summary of several candidates.
    """

    kind: OmissionKind
    reason: str
    span_id: SpanId | None = None
    snapshot_id: SourceId | None = None

    def __post_init__(self) -> None:
        """Prove the omission names a stated cause and a readable reason.

        Raises:
            ValueError: If the kind is not an `OmissionKind`, the reason is blank, or a supplied
                identifier is empty. An omission without a cause or a reason would be the silent
                drop T24 forbids.
        """
        if type(self.kind) is not OmissionKind:
            raise ValueError("an omission names one OmissionKind")
        if not self.reason.strip():
            raise ValueError("an omission states the reason the passage was left out")
        if self.span_id is not None and not is_passage_id(self.span_id):
            raise ValueError(
                "an omitted passage is named by a span:<uuid7> identifier, or not at all"
            )
        if self.snapshot_id is not None and not self.snapshot_id:
            raise ValueError(
                "an omitted snapshot is named by a non-empty identifier, or not at all"
            )


@dataclass(frozen=True, slots=True)
class ContextManifest:
    """The exact context one retrieval offered a turn, and everything it left out.

    LKRES §3 requires each tutor turn to record its exact retrieval manifest, and I3.04 adds what it
    must name: IDs, versions, ranking reasons and omissions. This record is that answer: every kept
    entry names its passage, snapshot version, pack version, offsets, rank, token share and reason,
    and every dropped candidate appears in `omissions` with its cause. A citation can therefore be
    checked later against exactly what was offered, and nothing it names was invented here.

    Attributes:
        query: The retrieval query this manifest answers.
        terms: Distinct casefolded query terms the search used, in query order.
        mode: Retrieval mode the manifest was built in, so a reader can see whether the eligible
            library was offered.
        target_version: Objective target version the applicability rule compared against, or `None`.
        budget: The allotments the ranking had to fit.
        passages: Kept passages, in rank order, ranks exactly 1..n.
        omissions: Candidates left out, each with a stated cause; screening omissions first, then
            the budget omissions in rank order.
        candidate_count: Candidates the search or the caller offered before any screening.
        pack_candidate_count: Candidates that survived screening inside the pack band.
        library_candidate_count: Candidates that survived screening in the eligible-library band.
        retrieval_policy_version: Independent version of this ranking and budgeting policy.
    """

    query: str
    terms: tuple[str, ...]
    mode: RetrievalMode
    target_version: str | None
    budget: RetrievalBudget
    passages: tuple[RetrievedPassage, ...] = ()
    omissions: tuple[ContextOmission, ...] = ()
    candidate_count: int = 0
    pack_candidate_count: int = 0
    library_candidate_count: int = 0
    retrieval_policy_version: str = RETRIEVAL_POLICY_VERSION

    def __post_init__(self) -> None:
        """Prove the manifest is a total ranking inside both allotments.

        Raises:
            ValueError: If ranks are not exactly 1..n, a passage is kept twice, a passage is both
                kept and omitted, a count is negative, or the kept passages or the manifest itself
                exceed their allotment. LKRES §4 requires the budget to be enforced and T24 forbids
                overshooting it, so an over-budget manifest is a builder defect rather than a
                learner outcome.
        """
        ranks = tuple(entry.rank for entry in self.passages)
        if ranks != tuple(range(1, len(self.passages) + 1)):
            raise ValueError(
                "a context manifest ranks its passages 1..n in order; LKRES §4 requires the "
                f"ranking to be explicit, but the manifest carried {list(ranks)}."
            )
        span_ids = [entry.span_id for entry in self.passages]
        if len(set(span_ids)) != len(span_ids):
            raise ValueError(
                "a context manifest keeps each passage once; LKRES §4 requires deduplication, so a "
                "repeated span would count one passage twice."
            )
        omitted = {omission.span_id for omission in self.omissions if omission.span_id is not None}
        both = set(span_ids) & omitted
        if both:
            raise ValueError(
                "a passage cannot be both kept and omitted in one manifest; LKRES §4 reports the "
                f"ranking and the omissions as one decision, but {', '.join(sorted(both))} is in "
                "both lists."
            )
        if min(self.candidate_count, self.pack_candidate_count, self.library_candidate_count) < 0:
            raise ValueError("a context manifest counts candidates, never a negative number")
        kept = sum(entry.tokens for entry in self.passages)
        if kept > self.budget.passage_tokens:
            raise ValueError(
                f"the manifest kept {kept} passage tokens but the budget allows "
                f"{self.budget.passage_tokens}; LKRES §4 reserves the allotment and T24 forbids a "
                "silent overshoot."
            )
        cost = self.token_cost()
        if cost > self.budget.manifest_tokens:
            raise ValueError(
                f"the manifest records {cost} estimated tokens but its own budget allows "
                f"{self.budget.manifest_tokens}; a manifest that cannot name its omissions is not "
                "a record of the context."
            )

    @property
    def passage_tokens(self) -> int:
        """Return the estimated tokens the kept passages consume.

        Returns:
            The sum of every kept entry's token share, which never exceeds
            `RetrievalBudget.passage_tokens`.
        """
        return sum(entry.tokens for entry in self.passages)

    @property
    def mode_statement(self) -> str:
        """Return the sentence that states which selection mode the manifest honoured.

        Returns:
            One deterministic sentence naming the mode and what it means for the offered sources.
            LKRES §4 and §6 require the mode to be visible on the record rather than inferred from
            the passage list.
        """
        if self.mode is RetrievalMode.SELECTED_ONLY:
            return (
                "selected-only mode: only sources inside the learner's notebook selection were "
                "offered, and no source outside it was retrieved for this context"
            )
        return (
            "pack-then-library mode: the frozen pack's selection was ranked before every other "
            "eligible source the learner has not excluded"
        )

    def token_cost(self) -> int:
        """Return the estimated tokens this manifest records, as one block of lines.

        Returns:
            :func:`estimate_tokens` of the canonical line for every kept entry followed by the
            canonical line for every omission. The lines are measured together because that is how
            the record is stored, and admission measures them one at a time, which can only
            over-estimate, so a kept entry never pushes the final record over its allotment.
        """
        lines = [_passage_line(entry) for entry in self.passages]
        lines.extend(_omission_line(omission) for omission in self.omissions)
        return estimate_tokens("\n".join(lines))


def estimate_tokens(text: str) -> int:
    """Estimate the prompt tokens one text costs, without a provider tokenizer.

    Args:
        text: Text as it would be recorded or prompted.

    Returns:
        ``0`` for text with no non-whitespace character, otherwise at least one token and
        ``ceil(code_points / TOKEN_CHARS)``. The estimate errs high for prose and low for dense
        code; it is stable across runs, machines and providers, which is what a reproducible
        allotment needs, and it is never presented as a provider measurement (Engine Spec §4.4).
    """
    stripped = text.strip()
    if not stripped:
        return 0
    return max(1, (len(stripped) + TOKEN_CHARS - 1) // TOKEN_CHARS)


def version_applicability(
    applicability: str | None, target_version: str | None
) -> ApplicabilityState:
    """Classify one source's stated applicability against the objective's target version.

    The rule is lexical and stated, because no contract fixes an applicability grammar: a source
    states a version in free text (LKRES §3), so the comparison reads version numbers and never
    guesses a semantic range.

    Args:
        applicability: The source snapshot's stated applicability, or `None` when it is unknown.
        target_version: The objective's target version, or `None` when it states none.

    Returns:
        `INDEPENDENT` when the objective states no target or the source states no version number,
        because LKRES §4.1 teaches version-independent material with a caveat. `TARGET` when the
        stated text contains the target or a stated version family that covers it, so `3` covers
        `3.11` and `3.11` covers `3.11.2`. `INAPPLICABLE` when the source states versions and none
        covers the target, which is the case retrieval must omit rather than silently prefer.
    """
    if target_version is None or not target_version.strip():
        return ApplicabilityState.INDEPENDENT
    if applicability is None or not applicability.strip():
        return ApplicabilityState.INDEPENDENT
    stated = " ".join(applicability.casefold().split())
    wanted = " ".join(target_version.casefold().split())
    if re.search(rf"(?<![\w.]){re.escape(wanted)}(?![\w.])", stated) is not None:
        return ApplicabilityState.TARGET
    stated_numbers = _VERSION_NUMBER.findall(stated)
    if not stated_numbers:
        return ApplicabilityState.INDEPENDENT
    target_numbers = _VERSION_NUMBER.findall(wanted)
    if not target_numbers:
        return ApplicabilityState.INAPPLICABLE
    for stated_number in stated_numbers:
        for target_number in target_numbers:
            if _version_covers(stated_number, target_number):
                return ApplicabilityState.TARGET
    return ApplicabilityState.INAPPLICABLE


def retrieve_passages(
    scope: Scope,
    request: RetrievalRequest,
    *,
    index: PassageIndex,
    snapshots: Mapping[SourceId, SourceSnapshot],
) -> ContextManifest:
    """Search one scope for a turn's context and return the ranked passages with their manifest.

    Two filters, not one. Every search statement applies the owner, journey, learner-exclusion
    and current-version rules inside the index (LKRES §4 "scope filter before search"), and the
    candidate set is then screened again against the scope, the selection, the rights and the
    versions before any ranking happens (LKRES §4 "and again before context construction"). A
    passage that slipped through the first filter therefore still cannot reach the model: it
    becomes an omission with its reason.

    Args:
        scope: Owner and journey the turn is authorised for; it is passed to every statement and
            applied again to every returned passage.
        request: Query, frozen pack, notebook selection, mode, target version, protected
            contradicting passages and budget.
        index: The derived passage index, read through scope-filtered statements only.
        snapshots: Source snapshots the caller read inside the same scope, keyed by identifier. They
            supply eligibility (access and reuse) and applicability; a returned passage whose source
            is absent from this mapping is offered as ineligible and screened out by name.

    Returns:
        The manifest with the kept passages in rank order, every screened or unaffordable candidate
        named as an omission, both allotments enforced and the mode stated.

    Notes:
        The search runs one statement per query term because FTS5's expression is conjunctive; each
        statement contributes at most `MAX_CANDIDATES_PER_TERM` rows, so one turn reads at most
        `MAX_QUERY_TERMS * MAX_CANDIDATES_PER_TERM` candidates. Nothing here writes, and no model or
        provider is called.
    """
    selection = _retrieval_selection(scope, request)
    candidates = _search_candidates(scope, request, selection, index=index, snapshots=snapshots)
    return build_context_manifest(scope, request, candidates)


def build_context_manifest(
    scope: Scope,
    request: RetrievalRequest,
    candidates: Sequence[RetrievalCandidate],
) -> ContextManifest:
    """Rank a candidate set and build the context manifest, reading no store.

    Args:
        scope: Owner and journey the candidates must belong to; it is applied again here, so a
            candidate the caller added after the search cannot leak a row.
        request: Query, pack, notebook selection, mode, target version, protected passages and
            budget, exactly as `retrieve_passages` received them.
        candidates: Passages a scope-filtered search offered, in any order. Each is screened, scored
            and either kept or named as an omission; the same sequence yields the same manifest.

    Returns:
        The manifest, which is a pure function of these three arguments: no clock, no randomness and
        no model call takes part, and the ranking is total so two runs order equal candidates
        identically.
    """
    selection = _retrieval_selection(scope, request)
    terms = query_terms(request.query)
    mandatory = _mandatory_facets(request.pack)
    protected = frozenset(request.contradicting_passage_ids)
    survivors, omissions = _screen_candidates(scope, selection, candidates)
    scored: list[_ScoredCandidate] = []
    for candidate in survivors:
        passage = candidate.passage
        state = version_applicability(candidate.applicability, request.target_version)
        if state is ApplicabilityState.INAPPLICABLE:
            omissions.append(
                ContextOmission(
                    kind=OmissionKind.VERSION_INAPPLICABLE,
                    span_id=passage.passage_id,
                    snapshot_id=passage.source_id,
                    reason=(
                        "the source applies to "
                        f"{_quoted(candidate.applicability)} but the objective targets "
                        f"{_quoted(request.target_version)}, so the passage is omitted rather than "
                        "preferred (LKRES §4 'enforce version applicability'; §4.1)"
                    ),
                )
            )
            continue
        scored.append(
            _ScoredCandidate(
                passage=passage,
                origin=(
                    PassageOrigin.PACK
                    if passage.source_id in selection.pack_sources
                    else PassageOrigin.LIBRARY
                ),
                applicability=state,
                mandatory_facets=mandatory.get(passage.passage_id, ()),
                contradicting=passage.passage_id in protected,
                matched_terms=_matched_terms(terms, passage.text),
            )
        )
    scored.sort(key=lambda entry: entry.order_key)
    kept, unaffordable = _admit(scored, request, terms)
    omissions.extend(unaffordable)
    fitted = _fit_omissions(kept, omissions, request.budget)
    return ContextManifest(
        query=request.query,
        terms=terms,
        mode=request.mode,
        target_version=request.target_version,
        budget=request.budget,
        passages=kept,
        omissions=fitted,
        candidate_count=len(candidates),
        pack_candidate_count=sum(
            1 for candidate in survivors if candidate.passage.source_id in selection.pack_sources
        ),
        library_candidate_count=sum(
            1
            for candidate in survivors
            if candidate.passage.source_id not in selection.pack_sources
        ),
    )


@dataclass(frozen=True, slots=True)
class _Selection:
    """The sources one retrieval may offer, resolved once from the request.

    Attributes:
        pack_sources: Snapshots the frozen pack selected, which is the first ranking band.
        excluded: Sources one search must not return, already bounded for one `PassageQuery`.
        allowed: Sources the context may draw from, or `None` when every eligible source of the
            scope is allowed (pack-then-library mode).
    """

    pack_sources: frozenset[str]
    excluded: tuple[str, ...]
    allowed: frozenset[str] | None


@dataclass(frozen=True, slots=True)
class _ScoredCandidate:
    """One screened candidate with every ranking input resolved.

    Attributes:
        passage: The stored passage.
        origin: The LKRES §4 band the passage belongs to.
        applicability: How the source's version relates to the objective's target.
        mandatory_facets: Facets the frozen pack cites this passage for; empty when it is not
            mandatory rubric evidence.
        contradicting: Whether the caller protected the passage as contradicting evidence.
        matched_terms: Query terms the passage holds as a word or a shared prefix.
    """

    passage: PassageRecord
    origin: PassageOrigin
    applicability: ApplicabilityState
    mandatory_facets: tuple[str, ...]
    contradicting: bool
    matched_terms: tuple[str, ...]

    @property
    def order_key(self) -> tuple[int, int, int, int, int, str, int, int, str]:
        """Return the total ranking order of this candidate.

        Returns:
            Mandatory rubric evidence first, then contradicting evidence, then the pack band, then
            the number of query terms held, then an exact target-version match, then source,
            version and offset order with the passage identifier last. Every component is an integer
            or a string, so the order is total and two runs agree exactly.
        """
        return (
            0 if self.mandatory_facets else 1,
            0 if self.contradicting else 1,
            0 if self.origin is PassageOrigin.PACK else 1,
            -len(self.matched_terms),
            0 if self.applicability is ApplicabilityState.TARGET else 1,
            self.passage.source_id,
            self.passage.source_version,
            self.passage.span_start,
            self.passage.passage_id,
        )


def _retrieval_selection(scope: Scope, request: RetrievalRequest) -> _Selection:
    """Resolve the pack band, the exclusions and the allowed sources of one request.

    Args:
        scope: Owner and journey the retrieval is authorised for. The notebook selection must be
            that journey's own record.
        request: The retrieval request whose pack and notebook selection are read.

    Returns:
        The selection. In selected-only mode the allowed set is the notebook's selected snapshots,
        or the pack's own selection when the scope holds no notebook row or an empty one; every pack
        source outside it is added to the search's exclusions, so the index is not even asked for
        material the mode forbids.

    Raises:
        ValueError: If the notebook names another journey, the merged exclusions name a blank source
            or more sources than one `PassageQuery` may exclude. A search cannot silently ignore a
            learner exclusion, and another journey's selection would widen the scope.
    """
    notebook = request.notebook
    if (
        notebook is not None
        and scope.journey_id is not None
        and notebook.journey_id != scope.journey_id
    ):
        raise ValueError(
            "a retrieval reads the notebook selection of its own journey; another journey's "
            "selection would widen the authorised scope"
        )
    notebook_excluded = () if notebook is None else notebook.excluded_snapshot_ids
    pack_sources = frozenset(request.pack.selected_snapshot_ids)
    excluded = _require_exclusion_budget((*request.pack.user_exclusions, *notebook_excluded))
    if request.mode is RetrievalMode.PACK_THEN_LIBRARY:
        return _Selection(pack_sources=pack_sources, excluded=excluded, allowed=None)
    selected = () if notebook is None else notebook.selected_snapshot_ids
    allowed = frozenset(selected) if selected else pack_sources
    narrowed = _require_exclusion_budget((*excluded, *sorted(pack_sources - allowed)))
    return _Selection(pack_sources=pack_sources, excluded=narrowed, allowed=allowed)


def _search_candidates(
    scope: Scope,
    request: RetrievalRequest,
    selection: _Selection,
    *,
    index: PassageIndex,
    snapshots: Mapping[SourceId, SourceSnapshot],
) -> tuple[RetrievalCandidate, ...]:
    """Search one scope term by term and wrap every returned passage as a candidate.

    Args:
        scope: Owner and journey the statements are authorised for.
        request: The retrieval request whose query terms are searched.
        selection: Resolved exclusions the statements apply.
        index: The derived passage index.
        snapshots: Source snapshots the caller read in the same scope.

    Returns:
        The candidates in first-returned order, each passage once, whatever number of terms found
        it. A passage of a source the caller did not supply is kept as an ineligible candidate so
        the manifest can name it rather than lose it.
    """
    found: dict[str, PassageRecord] = {}
    for term in query_terms(request.query):
        query = PassageQuery(
            text=term,
            limit=MAX_CANDIDATES_PER_TERM,
            exclude_source_ids=selection.excluded,
        )
        for passage in index.search(scope, query):
            found.setdefault(passage.passage_id, passage)
    candidates: list[RetrievalCandidate] = []
    for passage in found.values():
        snapshot = snapshots.get(passage.source_id)
        candidates.append(
            RetrievalCandidate(
                passage=passage,
                applicability=_source_applicability(snapshot),
                eligible=_source_eligible(snapshot),
            )
        )
    return tuple(candidates)


def _source_applicability(snapshot: SourceSnapshot | None) -> str | None:
    """Return the stated applicability of one snapshot, or `None` when it is not visible.

    Args:
        snapshot: Snapshot the caller supplied for the passage's source, or `None`.

    Returns:
        The snapshot's applicability text, or `None` for a source that is absent from the mapping.
    """
    return None if snapshot is None else str(snapshot.applicability)


def _source_eligible(snapshot: SourceSnapshot | None) -> bool:
    """Report whether one source may show an excerpt in this context.

    Args:
        snapshot: Snapshot the caller supplied for the passage's source, or `None`.

    Returns:
        True only for a source that is readable and whose reuse policy permits storing and showing
        its text (LKRES §4 step 6 and 7). A source absent from the mapping is not visible in the
        scope, so it is ineligible.
    """
    if snapshot is None:
        return False
    return (
        snapshot.access_state is SourceAccessState.AVAILABLE
        and snapshot.reuse_policy is SourceReusePolicy.PERMITTED
    )


def _mandatory_facets(pack: LessonSourcePack) -> dict[str, tuple[str, ...]]:
    """Map every passage the frozen pack cites as coverage evidence to the facets it covers.

    The pack's coverage is derived from the objective and the rubric (LKRES §4 step 1), so a passage
    it cites is the evidence a lesson was approved on. LKRES §4 reserves tokens for that mandatory
    material, which is why these passages are protected from a silent budget drop.

    Args:
        pack: The frozen pack version the retrieval runs under.

    Returns:
        Facet labels keyed by passage identifier, each label once, in coverage order.
    """
    cited: dict[str, list[str]] = {}
    for entry in pack.coverage.facets:
        for passage_id in entry.passage_ids:
            labels = cited.setdefault(passage_id, [])
            if entry.facet not in labels:
                labels.append(entry.facet)
    return {passage_id: tuple(labels) for passage_id, labels in cited.items()}


def _screen_candidates(
    scope: Scope,
    selection: _Selection,
    candidates: Sequence[RetrievalCandidate],
) -> tuple[list[RetrievalCandidate], list[ContextOmission]]:
    """Apply the scope, rights, selection and span-dedup rules before anything is ranked.

    Args:
        scope: Owner and journey every candidate must belong to.
        selection: Resolved exclusions and allowed sources.
        candidates: Candidates as the search or the caller offered them.

    Returns:
        The survivors in offered order and the omissions of everything screened out. A candidate
        outside the authorised scope is counted and described but never identified, because naming
        another owner's passage or snapshot would answer a question about data that owner holds
        (D-06). A repeated copy of a kept passage is described the same way, because listing one
        passage as both kept and omitted would contradict the record; every other omission names the
        passage it dropped.
    """
    survivors: list[RetrievalCandidate] = []
    omissions: list[ContextOmission] = []
    spans: dict[tuple[str, int, int, int], str] = {}
    outside_scope = 0
    for candidate in candidates:
        passage = candidate.passage
        if not _in_scope(scope, passage):
            outside_scope += 1
            continue
        if not candidate.eligible:
            omissions.append(
                ContextOmission(
                    kind=OmissionKind.SCOPE_EXCLUDED,
                    span_id=passage.passage_id,
                    snapshot_id=passage.source_id,
                    reason=(
                        "the passage's source is not readable, reusable content in this scope, so "
                        "no excerpt of it may enter the context (LKRES §4 step 7)"
                    ),
                )
            )
            continue
        if passage.source_id in selection.excluded:
            omissions.append(
                ContextOmission(
                    kind=OmissionKind.SCOPE_EXCLUDED,
                    span_id=passage.passage_id,
                    snapshot_id=passage.source_id,
                    reason=(
                        "the learner excluded this source from the notebook, and an explicitly "
                        "deselected source stays excluded (LKRES §6)"
                    ),
                )
            )
            continue
        if selection.allowed is not None and passage.source_id not in selection.allowed:
            omissions.append(
                ContextOmission(
                    kind=OmissionKind.SCOPE_EXCLUDED,
                    span_id=passage.passage_id,
                    snapshot_id=passage.source_id,
                    reason=(
                        "selected-only mode is on and this source is outside the learner's "
                        "notebook selection, so it is not retrieved for this context (LKRES §4, §6)"
                    ),
                )
            )
            continue
        span = (passage.source_id, passage.source_version, passage.span_start, passage.span_end)
        survivor = spans.get(span)
        if survivor is not None:
            # The copy has no identity of its own: it is the passage that was already offered, so
            # the omission names the source and quotes the surviving identifier instead of listing
            # one passage as both kept and omitted.
            omissions.append(
                ContextOmission(
                    kind=OmissionKind.DUPLICATE,
                    snapshot_id=passage.source_id,
                    reason=(
                        f"the identical span of this source version was already offered as "
                        f"{survivor}, so this copy is dropped (LKRES §4 dedup)"
                    ),
                )
            )
            continue
        spans[span] = passage.passage_id
        survivors.append(candidate)
    if outside_scope:
        omissions.insert(
            0,
            ContextOmission(
                kind=OmissionKind.SCOPE_EXCLUDED,
                reason=(
                    f"{outside_scope} candidate passage(s) outside the authorised owner and "
                    "journey scope were dropped before ranking (LKRES §4 'scope filter before "
                    "again before context construction')"
                ),
            ),
        )
    return survivors, omissions


def _in_scope(scope: Scope, passage: PassageRecord) -> bool:
    """Report whether one passage belongs to the caller's owner and journey.

    Args:
        scope: Owner and optional journey from the authorised invocation.
        passage: The passage the index returned.

    Returns:
        True only when the owner matches and, for a journey-scoped call, the journey matches. An
        owner-scoped call sees every journey of the owner, exactly as the store's own scope filter
        does, and a journey-scoped call sees that journey alone.
    """
    if passage.owner_id != scope.owner_id:
        return False
    return scope.journey_id is None or passage.journey_id == scope.journey_id


def _matched_terms(terms: Sequence[str], text: str) -> tuple[str, ...]:
    """Return the query terms one passage holds as a whole word or a shared prefix.

    Args:
        terms: Distinct casefolded query terms, in query order.
        text: Exact passage text.

    Returns:
        The terms the passage matches, in query order. The prefix rule is the one the coverage
        assessment uses, so a query for "retry" finds "retries" without matching "art" in "partial".
    """
    words = _passage_words(text)
    return tuple(term for term in terms if _term_present(term, words))


def _admit(
    ranked: Sequence[_ScoredCandidate],
    request: RetrievalRequest,
    terms: Sequence[str],
) -> tuple[tuple[RetrievedPassage, ...], list[ContextOmission]]:
    """Keep the highest-ranked passages that fit both allotments and name the rest.

    Args:
        ranked: Screened candidates in rank order.
        request: The request whose budget and target version the reasons quote.
        terms: Distinct query terms, used to write each entry's reason.

    Returns:
        The kept entries, ranks exactly 1..n in rank order, and one omission per candidate that was
        not kept. A passage is kept only when its estimated tokens fit the remaining passage
        allotment and its manifest line fits the remaining manifest allotment, so the manifest can
        always list what it kept; a mandatory or contradicting passage that does not fit says so in
        its omission instead of being truncated (LKRES §4; T24).
    """
    kept: list[RetrievedPassage] = []
    omissions: list[ContextOmission] = []
    passage_spent = 0
    line_spent = 0
    line_budget = request.budget.manifest_tokens - OMISSION_RESERVE_TOKENS
    kept_content: dict[str, str] = {}
    for candidate in ranked:
        passage = candidate.passage
        equivalent = kept_content.get(passage.content_hash)
        if equivalent is not None:
            omissions.append(
                ContextOmission(
                    kind=OmissionKind.DUPLICATE,
                    span_id=passage.passage_id,
                    snapshot_id=passage.source_id,
                    reason=(
                        f"an equivalent passage with identical text from another source was "
                        f"already kept as {equivalent}, so this copy is dropped (LKRES §4 dedup)"
                    ),
                )
            )
            continue
        tokens = estimate_tokens(passage.text)
        if tokens > request.budget.passage_tokens - passage_spent:
            omissions.append(
                _budget_omission(
                    candidate,
                    (
                        f"the passage needs {tokens} estimated tokens but only "
                        f"{request.budget.passage_tokens - passage_spent} of the "
                        f"{request.budget.passage_tokens}-token passage allotment remain"
                    ),
                )
            )
            continue
        entry = RetrievedPassage(
            span_id=passage.passage_id,
            snapshot_id=passage.source_id,
            snapshot_version=passage.source_version,
            pack_id=request.pack.id,
            pack_version=request.pack.version,
            origin=candidate.origin,
            rank=len(kept) + 1,
            span_start=passage.span_start,
            span_end=passage.span_end,
            tokens=tokens,
            reason=_rank_reason(candidate, terms, request.target_version),
        )
        line = estimate_tokens(_passage_line(entry))
        if line_spent + line > line_budget:
            omissions.append(
                _budget_omission(
                    candidate,
                    (
                        f"the manifest line that names the passage does not fit the "
                        f"{request.budget.manifest_tokens}-token manifest allotment"
                    ),
                )
            )
            continue
        if len(kept) >= request.budget.max_passages:
            omissions.append(
                _budget_omission(
                    candidate,
                    (
                        f"the manifest holds at most {request.budget.max_passages} passages and "
                        "this passage ranks below the kept ones"
                    ),
                )
            )
            continue
        kept.append(entry)
        kept_content[passage.content_hash] = passage.passage_id
        passage_spent += tokens
        line_spent += line
    return tuple(kept), omissions


def _protection(candidate: _ScoredCandidate) -> str | None:
    """Name why one passage may not be dropped without saying so.

    Args:
        candidate: The scored candidate to describe.

    Returns:
        `"mandatory rubric evidence"`, `"contradicting evidence"`, both joined when the passage is
        both, or `None` when the passage carries no protection.
    """
    labels: list[str] = []
    if candidate.mandatory_facets:
        labels.append("mandatory rubric evidence")
    if candidate.contradicting:
        labels.append("contradicting evidence")
    return " and ".join(labels) if labels else None


def _budget_omission(candidate: _ScoredCandidate, bound: str) -> ContextOmission:
    """Build the omission of one passage the budget or the passage count did not admit.

    Args:
        candidate: The scored candidate that did not fit.
        bound: The sentence naming the bound that applied.

    Returns:
        A `TOKEN_BUDGET` omission naming the passage and the bound. A protected passage's reason
        starts by naming its protection and states that it is reported rather than truncated, so the
        manifest never hides the mandatory or contradicting evidence it could not afford.
    """
    protection = _protection(candidate)
    if protection is None:
        reason = f"{bound}, so it is reported here rather than dropped silently (T24)"
    else:
        reason = (
            f"{protection}: {bound}, so it is reported here rather than truncated (LKRES §4 "
            "mandatory evidence; §7 contradicting evidence; T24)"
        )
    return ContextOmission(
        kind=OmissionKind.TOKEN_BUDGET,
        span_id=candidate.passage.passage_id,
        snapshot_id=candidate.passage.source_id,
        reason=reason,
    )


def _rank_reason(
    candidate: _ScoredCandidate, terms: Sequence[str], target_version: str | None
) -> str:
    """Write the one-sentence reason one kept passage holds its rank.

    Args:
        candidate: The scored candidate as it was admitted.
        terms: Distinct query terms, in query order.
        target_version: Objective target version the applicability rule compared against, or `None`.

    Returns:
        The mandatory or contradicting role when it has one, the LKRES §4 band, how many query terms
        the passage holds, and how its version relates to the target. Every clause is derived from
        the candidate, so two runs write the identical sentence.
    """
    parts: list[str] = []
    if candidate.mandatory_facets:
        labels = ", ".join(f"'{label}'" for label in candidate.mandatory_facets[:3])
        parts.append(f"mandatory rubric evidence the frozen pack cites for the facet {labels}")
    if candidate.contradicting:
        parts.append("contradicting evidence the answer must surface rather than omit")
    if candidate.origin is PassageOrigin.PACK:
        parts.append("selected pack passage, which LKRES §4 ranks before the eligible library")
    else:
        parts.append("eligible library passage, which LKRES §4 ranks after the selected pack")
    if terms:
        matched = f" ({', '.join(candidate.matched_terms)})" if candidate.matched_terms else ""
        parts.append(f"matched {len(candidate.matched_terms)} of {len(terms)} query terms{matched}")
    else:
        parts.append("the query held no searchable term, so no lexical match was scored")
    if candidate.applicability is ApplicabilityState.TARGET:
        parts.append(f"applicable to the target version {_quoted(target_version)}")
    else:
        parts.append(
            "version-independent, because neither the source nor the objective states a matching "
            "version (LKRES §4.1)"
        )
    return "; ".join(parts) + "."


def _fit_omissions(
    passages: Sequence[RetrievedPassage],
    omissions: Sequence[ContextOmission],
    budget: RetrievalBudget,
) -> tuple[ContextOmission, ...]:
    """Keep the omission list inside the manifest allotment without hiding a cause.

    Args:
        passages: Kept entries, already inside their own allotment.
        omissions: Every candidate that was left out, in screening and rank order.
        budget: The manifest allotment the record must fit.

    Returns:
        One omission per candidate when the manifest allotment allows it; otherwise one omission per
        cause and source naming how many passages of that source it covers; and, when even that does
        not fit, one omission per cause naming the count. The last form is what makes the record
        bounded: admission always left :data:`OMISSION_RESERVE_TOKENS` for it, and the summarised
        list measures far less than that, so the manifest can always be written and no cause
        disappears from it (LKRES §4 omissions; T24).
    """
    if _manifest_cost(passages, omissions) <= budget.manifest_tokens:
        return tuple(omissions)
    grouped = _group_omissions(omissions)
    if _manifest_cost(passages, grouped) <= budget.manifest_tokens:
        return grouped
    return _summarise_omissions(omissions)


def _group_omissions(omissions: Sequence[ContextOmission]) -> tuple[ContextOmission, ...]:
    """Collapse the per-passage omissions of one source and cause into one entry.

    Args:
        omissions: Every omission, in order.

    Returns:
        One omission per (cause, snapshot), in first-appearance order, naming how many passages of
        that source it covers. The passage identifiers are dropped, so this form is only used when
        the per-passage list does not fit the manifest allotment.
    """
    counts: dict[tuple[OmissionKind, str | None], int] = {}
    order: list[tuple[OmissionKind, str | None]] = []
    for omission in omissions:
        key = (omission.kind, omission.snapshot_id)
        if key not in counts:
            counts[key] = 0
            order.append(key)
        counts[key] += 1
    return tuple(
        ContextOmission(
            kind=kind,
            snapshot_id=snapshot_id,
            reason=(
                f"{counts[(kind, snapshot_id)]} passage(s) of this source were left out for this "
                f"cause ({kind.value}); the manifest budget lists them by source rather than one "
                "entry per passage so the record stays inside its allotment (T24)"
            ),
        )
        for kind, snapshot_id in order
    )


def _summarise_omissions(omissions: Sequence[ContextOmission]) -> tuple[ContextOmission, ...]:
    """Collapse every omission of one cause into a single counted line.

    Args:
        omissions: Every omission, in order.

    Returns:
        One omission per cause, in first-appearance order, naming the count. This is the smallest
        form that still reports every cause, and it fits the manifest reserve by construction.
    """
    counts: dict[OmissionKind, int] = {}
    for omission in omissions:
        counts[omission.kind] = counts.get(omission.kind, 0) + 1
    return tuple(
        ContextOmission(
            kind=kind,
            reason=(
                f"{count} candidate passage(s) were left out for the {kind.value} cause; the "
                "manifest budget lists the count rather than each passage so the record stays "
                "inside its allotment (T24)"
            ),
        )
        for kind, count in counts.items()
    )


def _manifest_cost(
    passages: Sequence[RetrievedPassage], omissions: Sequence[ContextOmission]
) -> int:
    """Measure one manifest candidate's record in estimated tokens.

    Args:
        passages: Entries the record would keep.
        omissions: Omissions the record would list.

    Returns:
        :func:`estimate_tokens` of the joined canonical lines, measured as one block exactly as
        `ContextManifest.token_cost` measures it.
    """
    lines = [_passage_line(entry) for entry in passages]
    lines.extend(_omission_line(omission) for omission in omissions)
    return estimate_tokens("\n".join(lines))


def _passage_line(entry: RetrievedPassage) -> str:
    """Render one kept entry as the canonical line its manifest cost is measured on.

    Args:
        entry: The kept entry to render.

    Returns:
        One line naming the rank, passage, snapshot version, pack version, origin, span, token share
        and reason, in a fixed field order so two runs measure identically.
    """
    return (
        f"{entry.rank}|{entry.span_id}|{entry.snapshot_id}@{entry.snapshot_version}"
        f"|{entry.pack_id}@{entry.pack_version}|{entry.origin.value}"
        f"|{entry.span_start}-{entry.span_end}|{entry.tokens}|{entry.reason}"
    )


def _omission_line(omission: ContextOmission) -> str:
    """Render one omission as the canonical line its manifest cost is measured on.

    Args:
        omission: The omission to render.

    Returns:
        One line naming the cause, the passage or snapshot when one is named, and the reason.
    """
    span = "-" if omission.span_id is None else omission.span_id
    snapshot = "-" if omission.snapshot_id is None else omission.snapshot_id
    return f"{omission.kind.value}|{span}|{snapshot}|{omission.reason}"


def _quoted(value: str | None) -> str:
    """Quote one optional value for a manifest reason without inventing one.

    Args:
        value: Text the reason quotes, or `None`.

    Returns:
        The value in single quotes, or `an unstated version` when there is none, so no reason reads
        `'None'`.
    """
    return "an unstated version" if value is None else f"'{value}'"


def _version_covers(stated: str, target: str) -> bool:
    """Report whether one stated version number covers the target version number.

    Args:
        stated: Version number the source states, for example `3` or `3.11`.
        target: Version number the objective targets, for example `3.11.2`.

    Returns:
        True when the numbers are equal, when the stated number is a dotted prefix of the target
        (a major family covers its minors), or when the target is a dotted prefix of the stated one
        (a patch release is still that family). `3.1` therefore does not cover `3.11`, because a
        dotted prefix is compared component by component rather than as a string prefix.
    """
    return stated == target or target.startswith(f"{stated}.") or stated.startswith(f"{target}.")


#: Snapshot kind every admitted private notebook source records (I3.10).
#:
#: `SourceSnapshot.kind` is a documented free string rather than a closed vocabulary, and this card
#: does not widen that contract: it fixes the one value its own admission writes, so a notebook
#: upload is never mistaken for a job text, a CV or a public documentation source.
NOTEBOOK_UPLOAD_KIND: Final[str] = "notebook_upload"

#: Policy version this admission implements.
#:
#: It travels in the result rather than in a stored field, because the snapshot and the lineage are
#: the persisted facts. Bumping it announces a change to the preview binding, the fixed kind or the
#: index-after-commit rule.
NOTEBOOK_ADMISSION_POLICY_VERSION: Final[str] = "notebook-admission:v1"

#: Safe text a confirmation that names no preview handle carries.
MISSING_PREVIEW_HANDLE_MESSAGE: Final[str] = (
    "a confirmed notebook source must name the preview handle it was confirmed from; a "
    "confirmation without that handle cannot prove which preview the learner reviewed"
)

#: Safe text a confirmation whose hash no longer describes the preview carries.
CHANGED_PREVIEW_HASH_MESSAGE: Final[str] = (
    "the confirmed content hash does not describe the previewed text, so the confirmation would "
    "store content the learner did not review; preview the edited material again before confirming"
)

#: Safe text a confirmation that names a different preview handle carries.
FOREIGN_PREVIEW_HANDLE_MESSAGE: Final[str] = (
    "the confirmed notebook source names a preview handle that is not the preview it was issued "
    "for, so no content is stored from either value"
)

#: Safe text an invalid preview value carries.
INVALID_PREVIEW_MESSAGE: Final[str] = (
    "a notebook preview needs a handle, a source kind, normalised text that its hash describes, a "
    "non-blank locator, title and applicability, and page locators that reconstruct its text"
)

#: Length of the hexadecimal SHA-256 hash a preview and a confirmation must agree on.
_TEXT_HASH_CHARS: Final[int] = 64


class NotebookMaterial(StrEnum):
    """Which of the three I1 intake paths produced one notebook preview.

    The member travels with the preview so a reader can tell extracted PDF text from a fetched page
    or a pasted note without inferring it from the shape of the value.

    Attributes:
        TEXT: Text the learner supplied directly, normalised by the I1 input-text rule.
        PDF: Text the I1 PDF preview extracted behind the upload gates.
        URL: Text the I1 fixture transport resolved from one locator.
    """

    TEXT = "text"
    PDF = "pdf"
    URL = "url"


@dataclass(frozen=True, slots=True)
class NotebookPreviewPage:
    """One page locator of a previewed PDF, in the preview port's own offset space.

    Attributes:
        page_number: One-based page number inside the document.
        start: Code-point offset of the page's first character, inclusive.
        end: Code-point offset one past its last character, exclusive.
    """

    page_number: int
    start: int
    end: int

    def __post_init__(self) -> None:
        """Refuse a locator no text can address.

        Raises:
            ValueError: If the page number is not positive, the start is negative or the end does
                not follow the start. These are programmer errors in the preview composition, not
                learner outcomes.
        """
        if type(self.page_number) is not int or self.page_number < 1:
            raise ValueError("a preview page is numbered from one")
        if type(self.start) is not int or self.start < 0:
            raise ValueError("a preview page starts at a zero or greater code-point offset")
        if type(self.end) is not int or self.end <= self.start:
            raise ValueError("a preview page ends after it starts")


@dataclass(frozen=True, slots=True)
class NotebookPreview:
    """One resolved preview a learner must confirm before it becomes a private notebook source.

    The value is not a snapshot: it has a process-local preview handle rather than a
    `source:<uuid7>` identifier, nothing about it is stored, and the ingestion service is not called
    until the confirmation arrives. It carries the exact text the learner saw, the hash that binds a
    confirmation to it and the lineage the stored snapshot will keep.

    Attributes:
        preview_id: Process-local `preview:<uuid7>` handle of this preview. It is never persisted
            and never a record identifier; a confirmation names it so the service can prove which
            preview was reviewed.
        material: Which intake path produced the text (`text`, `pdf` or `url`).
        text: The previewed text, already in the ingest offset space: LF line endings, untrimmed.
            A confirmation stores exactly this text, never a caller-supplied copy.
        content_hash: Lowercase SHA-256 of the stored UTF-8 bytes of `text`, computed by the one
            input-text rule, so it is the hash `ingest_source` recomputes for the same bytes.
        locator: Canonical locator the text came from: the fixture transport's final hop for a URL,
            a private upload locator for a PDF, or the learner's paste locator for text.
        title: Display title the snapshot will record.
        applicability: What the material applies to.
        publisher: Publisher or site name when known, otherwise `None`.
        pages: Page locators for a previewed PDF, in page order; empty for text and a fetched page.
        page_count: Pages the parser reported for a PDF, or `None` when the material has no pages.
        parser: Parser identity the PDF gate reported, or `None` when no parser ran.
        captured_at: Capture date the URL transport reported, or `None` for text and PDF material.
    """

    preview_id: str
    material: NotebookMaterial
    text: str
    content_hash: str
    locator: str
    title: str
    applicability: str
    publisher: str | None = None
    pages: tuple[NotebookPreviewPage, ...] = ()
    page_count: int | None = None
    parser: str | None = None
    captured_at: datetime | None = None

    def __post_init__(self) -> None:
        """Prove the preview is a consistent, storable, hash-matching offset space.

        The checks are the preview port's page invariant plus the input-text hash rule, applied to
        the value the application layer hands over. A preview that disagrees with itself would let a
        confirmation store text whose lineage describes something else.

        Raises:
            ValidationFailure: If the handle, locator, title or applicability is blank, if the
                publisher is present but blank, or if the text is empty, still carries a carriage
                return, is over the input ceiling or does not match `content_hash`.
            ValueError: If the material is not a `NotebookMaterial`, or a page locator is out of
                order, outside the document or does not reconstruct the text. Those are composition
                defects, not learner outcomes.
        """
        # 1. Identity and the intake path, before any content is inspected.
        if not self.preview_id.strip():
            raise _invalid_preview("preview_id")
        if type(self.material) is not NotebookMaterial:
            raise ValueError("a notebook preview names one NotebookMaterial")
        # 2. The descriptive metadata the snapshot will copy, so a blank one is refused here.
        for name, value in (
            ("locator", self.locator),
            ("title", self.title),
            ("applicability", self.applicability),
        ):
            if not value.strip():
                raise _invalid_preview(name)
        if self.publisher is not None and not self.publisher.strip():
            raise _invalid_preview("publisher")
        # 3. One normalisation, one hash: the preview must already be in the ingest offset space and
        # its recorded hash must be the one `ingest_source` will recompute for the same bytes.
        normalised = normalise_input_text(self.text)
        if normalised.text != self.text:
            raise _invalid_preview("text")
        if normalised.content_hash != self.content_hash:
            raise _invalid_preview("content_hash")
        if self.captured_at is not None and self.captured_at.utcoffset() is None:
            raise ValueError("a preview capture date is timezone-aware, or absent")
        # 4. The page and provenance fields must match the intake path that produced the text.
        self._require_material_shape()

    def _require_material_shape(self) -> None:
        """Prove the page and provenance fields agree with the intake path that produced the text.

        Raises:
            ValueError: If a PDF preview carries no page structure, a text or URL preview invents
                one, a locator is out of order or outside the text, the page slices do not
                reconstruct the text, or the capture date contradicts the material.
        """
        if self.material is NotebookMaterial.PDF:
            if self.page_count is None or self.page_count < 1:
                raise ValueError("a PDF preview reports at least one page")
            if self.parser is None or not self.parser.strip():
                raise ValueError("a PDF preview names the parser that extracted its text")
            if self.captured_at is not None:
                raise ValueError("a PDF preview has no capture date; only a fetched page has one")
            self._require_pages()
            return
        if self.pages or self.page_count is not None or self.parser is not None:
            raise ValueError(
                "only a PDF preview carries page locators, a page count and a parser identity"
            )
        if self.material is NotebookMaterial.URL and self.captured_at is None:
            raise ValueError(
                "a fetched page preview records the capture date the transport reported"
            )
        if self.material is NotebookMaterial.TEXT and self.captured_at is not None:
            raise ValueError("pasted text has no capture date; it was never fetched")

    def _require_pages(self) -> None:
        """Prove every page locator addresses the previewed text and reconstructs it exactly.

        Raises:
            ValueError: If the locators are empty, out of page order, outside the reported page
                count, outside the text, or their LF-joined slices are not the previewed text.
        """
        if not self.pages:
            raise ValueError("a PDF preview carries one locator per page that produced text")
        page_count = self.page_count
        if page_count is None:
            raise ValueError("a PDF preview reports the page count its locators address")
        previous = 0
        for page in self.pages:
            if page.page_number <= previous or page.page_number > page_count:
                raise ValueError("a page locator follows page order inside the reported page count")
            if page.end > len(self.text):
                raise ValueError("a page locator addresses text the preview does not contain")
            previous = page.page_number
        reconstructed = "\n".join(self.text[page.start : page.end] for page in self.pages)
        if reconstructed != self.text:
            raise ValueError(
                "the page locators do not reconstruct the previewed text; a stale locator would "
                "make the stored lineage claim offsets that address different characters"
            )


@dataclass(frozen=True, slots=True)
class NotebookConfirmation:
    """The learner's explicit confirmation of exactly one preview.

    The value deliberately carries no text, title or locator: the preview is the source of those
    facts, so a confirmation cannot change the content or the provenance the learner reviewed. It
    carries the preview handle, the previewed hash the client echoes and the replay key the commit
    is idempotent under.

    Attributes:
        preview_id: Process-local handle of the preview the learner confirmed.
        content_hash: The previewed SHA-256 the client echoes, in either case. It must describe the
            preview's text; a changed value is refused rather than stored.
        idempotency_key: Caller-chosen replay key for the one commit this confirmation may make.
    """

    preview_id: str
    content_hash: str
    idempotency_key: str

    def __post_init__(self) -> None:
        """Refuse a confirmation that cannot name a preview or a replayable commit.

        Raises:
            ValidationFailure: If the preview handle or the replay key is blank, or the hash is not
                a 64-character hexadecimal SHA-256 value. The field travels in `details` and no
                submitted value is echoed.
        """
        if not self.preview_id.strip():
            raise _invalid_confirmation("preview", MISSING_PREVIEW_HANDLE_MESSAGE)
        if not self.idempotency_key.strip():
            raise _invalid_confirmation(
                "idempotency_key",
                "a notebook confirmation carries a non-blank replay key so a retried confirmation "
                "reuses the committed snapshot instead of writing a second one",
            )
        if len(self.content_hash) != _TEXT_HASH_CHARS or not _is_hexadecimal(self.content_hash):
            raise _invalid_confirmation(
                "content_hash", "a notebook confirmation echoes the previewed SHA-256 hash"
            )


@dataclass(frozen=True, slots=True)
class AdmittedNotebookSource:
    """One private notebook source committed from a confirmed preview, with its index rebuild.

    Attributes:
        preview: The preview the learner confirmed. It supplies the hash, title and locator the
            receipt reports, and it is never re-read from the caller's payload.
        source: The committed or replayed captured-source record, including its exact text and the
            lineage stored beside it.
        index: The passage rebuild that ran after the commit, with its counts and digests.
        policy_version: Admission policy this result was produced under.
    """

    preview: NotebookPreview
    source: IngestedSource
    index: PassageRebuildReceipt
    policy_version: str = NOTEBOOK_ADMISSION_POLICY_VERSION

    def __post_init__(self) -> None:
        """Prove the committed snapshot is the private source this preview describes.

        Returns:
            None.

        Raises:
            ValueError: If the snapshot is not a `notebook_upload` source, not journey-private, not
                the previewed content, or carries no lineage for the preview. Each case would mean
                the commit path wrote a source this operation did not describe, so it is reported as
                an engine defect rather than as a learner outcome.
        """
        snapshot = self.source.snapshot
        if snapshot.kind != NOTEBOOK_UPLOAD_KIND:
            raise ValueError("an admitted notebook source records the notebook_upload kind")
        if snapshot.visibility is not SourceVisibility.JOURNEY_PRIVATE:
            raise ValueError("an admitted notebook source is journey-private, never shared")
        if self.source.content_hash != self.preview.content_hash:
            raise ValueError("the committed notebook source is not the previewed content")
        lineage = self.source.lineage
        if lineage is None or lineage.preview_content_hash != self.preview.content_hash:
            raise ValueError("an admitted notebook source carries the preview lineage it came from")
        if lineage.edited:
            raise ValueError("a notebook confirmation stores the previewed text, which is unedited")

    @property
    def source_id(self) -> SourceId:
        """Return the application-issued `source:<uuid7>` snapshot identifier."""
        return self.source.source_id

    @property
    def snapshot(self) -> SourceSnapshot:
        """Return the committed snapshot metadata, including its private visibility."""
        return self.source.snapshot

    @property
    def lineage(self) -> CapturedPreviewLineage:
        """Return the lineage stored beside the text, which names the confirmed preview."""
        lineage = self.source.lineage
        if lineage is None:
            raise ValueError("an admitted notebook source always stores its preview lineage")
        return lineage


def admit_notebook_source(
    scope: Scope,
    preview: NotebookPreview,
    confirmation: NotebookConfirmation,
    *,
    ingestion: SourceIngestionService,
    index: PassageIndex,
) -> AdmittedNotebookSource:
    """Commit one confirmed preview as a private notebook source, then index its passages.

    The order is the card's contract: prove the confirmation names this preview and its content,
    commit one immutable private snapshot through the I1 ingestion service, and only then rebuild
    the derived passage index. Nothing is written before the confirmation is proved, and nothing is
    indexed for material that was not stored.

    Args:
        scope: Owner and journey the source belongs to. A notebook source is journey-scoped, so an
            owner-only scope is refused rather than widened.
        preview: The resolved preview the learner was shown, with its handle, text and hash.
        confirmation: Explicit confirmation naming that preview handle and hash plus the replay key.
        ingestion: The I1 `ingest_source` service, which owns normalisation, replay and the one
            commit boundary.
        index: The derived passage index the rebuild runs against after the commit.

    Returns:
        The committed source with its lineage and the rebuild receipt. A replayed confirmation
        returns the same snapshot with `replayed=True`, and the rebuild is idempotent.

    Raises:
        ValidationFailure: If the confirmation carries no handle, names another preview handle or
            echoes a hash that does not describe the preview. Nothing is written or indexed.
        ConflictFailure: If the replay key already committed a different request, or a captured
            source identifier already has a version. Nothing is written.
        NotFoundFailure: If the scope names a journey the owner does not hold. Identical to a
            journey that does not exist.
        InvalidDocumentFailure: If a stored receipt or source row no longer decodes, or the index
            refuses a row and rolls its transaction back.
        ValueError: If the scope is owner-only, an argument is not the type it must be, or the
            committed result disagrees with the preview. Those are caller or composition defects.
    """
    if type(scope) is not Scope:
        raise ValueError("admit_notebook_source needs one Scope")
    if scope.journey_id is None:
        raise ValueError("admit_notebook_source needs a journey-scoped Scope")
    if type(preview) is not NotebookPreview:
        raise ValueError("admit_notebook_source needs one NotebookPreview")
    if type(confirmation) is not NotebookConfirmation:
        raise ValueError("admit_notebook_source needs one NotebookConfirmation")
    require_confirmed_notebook_preview(preview, confirmation)
    # The confirmation carries no text field, so the only text this operation can store is the one
    # the preview returned. The lineage is derived from that same value, never from the request.
    submission = ConfirmedSourceSubmission(
        private_input=PrivateInputText.capture(kind=NOTEBOOK_UPLOAD_KIND, raw=preview.text),
        title=preview.title,
        locator=preview.locator,
        applicability=preview.applicability,
        publisher=preview.publisher,
        lineage=CapturedPreviewLineage(
            preview_content_hash=preview.content_hash,
            edited=False,
            page_locators_retained=bool(preview.pages),
            captured_at=preview.captured_at,
        ),
    )
    committed = ingestion.ingest_source(scope, submission, confirmation.idempotency_key)
    # The index runs after the commit and reads the stored source, never the preview value, so a
    # failed or refused commit leaves no passage behind.
    receipt = index.rebuild(scope)
    return AdmittedNotebookSource(preview=preview, source=committed, index=receipt)


def require_confirmed_notebook_preview(
    preview: NotebookPreview, confirmation: NotebookConfirmation
) -> None:
    """Prove one confirmation names this preview and the content the learner reviewed.

    The check is published because the application layer applies it when it claims a stored preview
    and the engine applies it again before the commit: both must agree that a confirmation cannot
    change the content, the handle or the provenance of what was shown.

    Args:
        preview: The resolved preview the learner was shown.
        confirmation: The explicit confirmation that names it.

    Raises:
        ValidationFailure: If the confirmation names another preview handle, or echoes a hash that
            does not describe the previewed text. `field` names which value disagreed and no
            submitted value is echoed.
    """
    if confirmation.preview_id != preview.preview_id:
        raise _invalid_confirmation("preview", FOREIGN_PREVIEW_HANDLE_MESSAGE)
    if confirmation.content_hash.lower() != preview.content_hash:
        raise _invalid_confirmation("content_hash", CHANGED_PREVIEW_HASH_MESSAGE)


def _invalid_preview(field: str) -> ValidationFailure:
    """Build the typed refusal for one unusable preview field.

    Args:
        field: Contract field the refusal is about; `field` is an allowlisted detail key.

    Returns:
        The failure to raise at the call site, so each refusal reads as one statement.
    """
    return ValidationFailure(
        ErrorCode.INVALID_DOCUMENT, INVALID_PREVIEW_MESSAGE, details={"field": field}
    )


def _invalid_confirmation(field: str, message: str) -> ValidationFailure:
    """Build the typed refusal for one unusable confirmation value.

    Args:
        field: Contract field the refusal is about; `field` is an allowlisted detail key.
        message: Safe text naming the rule; it never echoes the submitted value.

    Returns:
        The failure to raise at the call site.
    """
    return ValidationFailure(ErrorCode.INVALID_DOCUMENT, message, details={"field": field})


def _is_hexadecimal(value: str) -> bool:
    """Report whether one value is a SHA-256 hash spelled in hexadecimal.

    Args:
        value: Candidate hash text, in either case.

    Returns:
        True when every character is a hexadecimal digit. The length is checked by the caller, so a
        short all-hexadecimal string is not mistaken for a hash here.
    """
    return all(character in "0123456789abcdefABCDEF" for character in value)

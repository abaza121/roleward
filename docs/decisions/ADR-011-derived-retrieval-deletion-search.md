# ADR-011 — Derived retrieval, scoped deletion and search rights

- **Status:** accepted (owner approval, 2026-12-05; plan §6.2 D-15, D-18, D-22–D-25, decision O-4/O-7)
- **Related:** ADR-002 (persistence), ADR-004 (identity and scope), ADR-007 (data inventory and
  retention), LKRES §3–§6 and §10, plan §7.6
- **Scope:** passage index, notebook retrieval, journey and account deletion, live search

## Context

The learner's sources are both uploaded material and public documentation fetched from allowlisted
providers. Two boundaries matter: what the application may index and quote, and what it must remove
when the learner deletes a journey or an account. The I1 slice proved source snapshots, exact spans
and citation-only reuse against frozen fixtures; it did not build a retrieval index, a deletion path
or a live search path. A derived index that outlives its sources, or a search path that copies full
text or leaks a private query, would break both the grounding rule and the rights rule.

## Decision

1. **Lexical retrieval is a derived, scope-filtered index (D-15).** SQLite FTS5 indexes only
   authorised passages, rebuilt and verified from authoritative source records. Every search applies
   owner/journey scope before it runs and again before context is constructed. Passage ids are stable
   (`span:` instances) and reused by a rebuild; a rebuild is compared by content hash, not by newly
   minted identifiers. Graphs and vectors stay out of the baseline.
2. **Deletion is hard and journey-scoped (D-18, D-22).** One transaction deletes journey-owned
   records, events, runs, idempotency keys, notebooks, lessons, passages and FTS rows, projections and
   exports, then writes a hashed receipt. The shared catalog and public sources are unchanged.
   Account deletion extends the same path to every owner-scoped journey, credentials, sessions and
   receipts. Deployed file/index cleanup, provider-side purge and backup expiry are recorded
   limitations, not claimed.
3. **Search is provider-neutral, free by default, and request-budgeted (D-23, D-24).** A
   `SearchProvider` seam defaults to the free allowlisted composite (Microsoft Learn, MDN, Wikipedia,
   Stack Exchange); Brave is optional and never required. At most 9 queries per run, 10 results per
   query, 5 fetched sources per topic, 2 MiB per source, 30 s per fetch, one transient retry and a
   URL-hash cache. Official documentation is primary; Wikipedia and Stack Exchange are secondary.
   Excerpts are citation-only with attribution and licence stored; full text is never redistributed.
   A 429, quota, parse failure or rights refusal becomes a `limited` pack with reasons, never a
   fabricated source and never a paid fallback.
4. **Fetching is a separate, guarded path.** Only approved HTTPS resources through the URL safety
   gate (scheme allowlist, private/loopback/link-local/metadata refusal, redirect revalidation, byte
   and time caps, content-type allowlist, no cookies, auth headers or script execution). No headless
   browser and no arbitrary open-web scraping.

## Consequences

- The index is disposable: dropping and rebuilding it must reproduce the same passages and text, and
  a deletion must leave no retrieval behind — both are testable without a model.
- Search failures are visible states, so a demo can show `limited` honestly rather than borrowing a
  source it did not earn.
- Free providers can change shape or rate-limit; each sits behind its own adapter and mocked contract
  tests, and fixtures remain the offline default.
- The rights position (citation-only, metadata preserved) constrains what the export may embed: a
  source manifest and short quotes, never a copied page.

## Alternatives rejected

- **Vector or graph retrieval in the baseline.** Rejected: no measured need, a new dependency and a
  harder deletion story; the FTS5 baseline is rebuildable from records.
- **Copying fetched pages into the corpus.** Rejected: it redistributes full text and makes rights
  and deletion ambiguous.
- **A paid search vendor as the default.** Rejected by O-7: the free allowlisted path covers the demo
  and keeps search independent of the model budget.
- **Soft-delete only.** Rejected: "deleted" must mean no retrieval and no export remains.

## Revisit trigger

Revisit if a provider's terms change, if the free composite cannot supply an exact citation for the
demo (the limited path is then the honest outcome), if a measured retrieval defect justifies a vector
index, or when deployed purge and backup expiry move from limitation to requirement (S6-03).

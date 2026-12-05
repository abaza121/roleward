# ADR-012 — Additive identity and one export projection

- **Status:** accepted (owner approval, 2026-12-05; plan §6.2 D-16, D-17)
- **Related:** ADR-004 (identity and versioning), ADR-006 (rendering), ADR-009 (planning), LKRES
  §7–§9, US-16/LK-11
- **Scope:** lessons, notebooks, projections, the roadmap view and `obsidian.md`

## Context

The milestone adds lessons, notebooks, skill/readiness projections and an Obsidian export. Two
temptations would be expensive: giving each new object a new identifier prefix (a contract-version
event that blocks every lane) and letting the web page and the export drift into two renderings of
the same plan. I1 also taught that a generated document must be reproducible from records, not
re-authored for each surface.

## Decision

1. **No new identifier prefix (D-16).** Lessons are versioned projections keyed by
   `(activity_id, version)`; notebooks are keyed by journey and plan version; skill, readiness, export
   and next-action views are derived. The frozen `InstanceId` grammar and its v1 schema stay
   byte-identical; only additive record-type registrations are needed. A new prefix would be a
   contract event with its own owner decision.
2. **One export projection (D-17).** The web roadmap and `obsidian.md` render from the same
   deterministic `PlanDocument`: the eight named sections, weekly capacities and scheduled minutes,
   uncovered objectives with reasons, prerequisite order, source manifest and the three appendices.
   Curriculum prose is adapted in our own words with provenance; book references are metadata-only
   with a verification status; the master prompt embeds the actual syllabus and source manifest
   without employer identity or personal data.
3. **Absence is stated, not invented.** A missing narrative yields an explicit "not provided"
   marker; the export may not fabricate a section to look complete. The export carries a content hash
   so a re-render is comparable.

## Consequences

- The contract surface stays at one grammar for the whole milestone, so four lanes can work in
  parallel against §7.1 without a version barrier.
- Keys are composite rather than a new identifier type, which keeps queries and deletion simple and
  keeps prior versions addressable.
- A change to the plan document changes both surfaces at once; a web-only and an export-only variant
  are the same defect.
- The master prompt is generated from the same records, so it cannot leak content the export is not
  allowed to read.

## Alternatives rejected

- **A `lesson:`, `notebook:` or `projection:` prefix.** Rejected: a contract-version event for no
  functional gain, and it would pause all lanes.
- **Two renderers (web and export) over the same records.** Rejected: they drift, and the export is
  the artifact a learner keeps.
- **Copying book text or reference prose into the export.** Rejected: rights and provenance; metadata
  and own-words adaptation only.

## Revisit trigger

Revisit if a new object genuinely cannot be keyed by an existing identifier, or if US-16 requires an
export shape the eight-section plan document cannot express; either is an owner decision with a
recorded contract change.

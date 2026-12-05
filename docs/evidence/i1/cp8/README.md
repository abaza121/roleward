# CP8 evidence — claim, extraction and seed seam

Prepared 2026-12-05 on `milestone-I1` at `9848851`. **This is input to the owner's CP8 gate, not the
gate.** Wave 4 is merged and green; wave 5 does not start until written owner GO is recorded. No real
CV, job ad or learner content is involved.

## What CP8 decides

1. The versioned claim schema is published beside a byte-stable v1 set.
2. The synthetic job and candidate outputs are reviewable and respect precedence, uncertainty and
   provenance.
3. The canonical seed has a technical review and the accepted corrections.
4. The F-03 implementation is real: `claim:<uuid7>` is a v2 event and the v1 grammar still decodes.

## Evidence

| Criterion | Evidence | Command / result |
|---|---|---|
| Versioned export, v1 retained | `schema/v2/CompetencyClaim.json` (draft 2020-12, `claim:<uuid7>` pattern, `schema_version` 2). 48 committed v1 files unchanged; their frozen digest is pinned at `8c6b2c10…`. A `claim:` value still fails the v1 patterns. Compatibility rule recorded in the drift test and ADR-004/005. | `export-schemas --check` clean; `pytest tests/contract/test_schema_drift.py` → **14 passed** |
| Synthetic requirement output | `analyse-job/v1` prompt and `backend-01` response; exact spans, must/nice/unclear from quoted wording, inferred basis never mandatory, deterministic dedup with all spans, stable logical keys, injection stays text. | `pytest tests/invariants/test_i1_job_extraction.py` → **18 passed** |
| Synthetic candidate output | `analyse-candidate/v1` prompt and `backend-01` response; attributed experience, source-backed vs self-reported, stated/partial/unknown, hypothesis-only transfer, no assessed/evidence surface, model IDs/scope/instructions rejected, stable keys. | `pytest tests/invariants/test_i1_candidate_extraction.py` → **47 passed** |
| F-03 implementation receipt | `claim:<uuid7>` is a separate v2 grammar, not a widened v1 union; `CompetencyClaim` is a private `StrictModel` at version 2; four claim edge families typed; ADR-004/005 amended at `d8496fb`. | `pytest tests/contract/test_i1_claim.py` → **86 passed** |
| Seed technical review | Read-only pre-review memo at `docs/evidence/i1/seed-pre-review.md`; five evidence-preserving corrections merged at `f91c2dd` (false reduction claim, unsupported normalisation clause, token-only CSRF definition, unsupported alias, arbitrary CUDA floors). Status stays `pending_review`. | `pytest tests/invariants/test_i1_skill_seed.py` → **20 passed** |

Full regression at this tip: **1166 passed / 1 platform skip**; ruff, mypy (72 files) and Pyright
(0 errors) clean; schema, OpenAPI, migration and `verify` gates clean. Frontend after the main merge:
typecheck, lint, **148 unit**, **16 Playwright**, build and `gen:api` sync clean.

The reviewed S1 work from `main` (F-19…F-23, workflow/client drift, owner-scoped caches) was merged at
`c224986`; two main-side follow-ups were needed and are merged: the frozen v1 digest refresh
(`6a7cfb1`, because the review intentionally changed five v1 journey/planning schemas) and a
test-only Pyright import fix (`9848851`).

## Open items for the owner's decision

- **Seed reviewer.** The plan requires a named technical reviewer for the seed at CP8. None is
  recorded. The memo and corrected seed are ready; `review_status` stays `pending_review` until that
  reviewer decides. Flipping it is data plus the three assertions at `test_i1_skill_seed.py:259`,
  `:289` and `:530`, not a one-value edit.
- **Three provenance fixes need an openable source** and were deliberately not invented: the OWASP
  cheat-sheet revision (`session-authentication`, `csrf-defence`), the *Game Feel* chapter
  (`gameplay-input-buffering`), and a resource-modelling reference (`rest-resource-modelling`).
- **I1.11 priority judgement.** The responsibility bullet "Design reliable HTTP APIs…" is marked
  `uncertain` because its quoted span has no must wording, while the gold annotation says essential.
  The card forbids priority from anything but the quoted wording; the reviewer can promote it.
- **Coverage gap.** The seed has no C#/.NET entry; `backend-01` asks for C#. `SeedEntry` only accepts
  skill/concept, so a Technology arm belongs to a later card.
- **Alias normalisation.** The loader uses NFKC → casefold → whitespace collapse, `ids.py` uses
  `.lower()`, and three comments claim ASCII lowercase. Current surfaces are ASCII, so no data is
  wrong today; I1.13 must make one rule authoritative.

## What follows GO

Wave 5 (`I1.13` resolver, `I1.14` relationship validation, `I1.15` scripted assets) is dependency-ready:
I1.01, I1.03, I1.07, I1.10, I1.11 and I1.12 are merged. No worker starts until this gate is recorded.

## Decision (owner, 2026-12-05)

The owner is the named technical reviewer for the seed and accepted the corrected seed; CP8 is
**passed** and wave 5 is authorised. The three provenance items remain recorded debt, not blockers:
the OWASP revision, the *Game Feel* chapter and the resource-modelling reference are accepted as
written until a source can be opened, and the affected alias/definition is left for that review. The
I1.11 `uncertain` priority stands as recorded; the reviewer may promote it later.

The seed's `review_status` flip is a separate small change (data plus the three assertions named
above); it is dispatched with wave 5 and does not delay the resolver.

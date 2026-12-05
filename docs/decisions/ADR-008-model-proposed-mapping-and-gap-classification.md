# ADR-008 — Model-proposed mapping and gap classification

- **Status:** accepted (owner direction, 2026-12-05)
- **Supersedes:** the “deterministic gap policy as primary classifier” reading of plan §5 for I1
- **Related:** ADR-004 (identity/authority), ADR-005 (gateway and prompts), I1.13, I1.22, I1.24

## Context

The plan made extraction model-driven and the requirement→skill mapping plus gap classification
deterministic. In practice the mapping step had no owner: job requirements carried no skill label,
the resolver maps aliases rather than sentences, and nothing persisted `Requirement`/`Claim` records,
so `analyse_gaps` had nothing to read and the 413/415-era page could not show a real gap matrix. The
candidate analyst already proposes a **skill label**; the job analyst does not. The fixture seed also
lacked the scenario’s `C#` and distributed-systems coverage.

The owner directed that the LLM propose the **canonical mapping and the gap classification directly**,
with the application reduced to validation, truthfulness checks, persistence and review.

## Decision

1. **Model proposes, application validates.**
   - The Job Analyst returns, per requirement, a proposed canonical skill **slug** plus rationale.
     The Candidate Analyst returns canonical slugs for claims and transfer endpoints. The model
     never receives or emits UUIDs; the application maps a validated slug to the catalog entry and
     mints instance IDs.
   - A Gap Analyst prompt takes the pinned requirements, claims, resolver/catalog decisions and any
     separately accepted evidence, and returns typed gap findings: basis (`documented`,
     `inferred_transfer`, `self_reported`, `unknown`), classification, depth, uncertainty,
     rationale, mapping, refs and exact spans, with coverage of every requirement.
2. **The deterministic layer is a validator and truthfulness gate, not a classifier.**
   - Every cited requirement/claim/source exists in the pinned, scoped inputs at the exact version.
   - Every skill slug is a canonical entry of the pinned catalog version; relation endpoints and
     mapping direction are valid.
   - Exact spans re-derive from the stored text; a fabricated or re-typed quote fails.
   - Basis/classification combinations hold: documented needs a source-backed claim; transfer needs
     a hypothesis and scope and may not promote to competence; self-report stays self-report;
     omission is `unknown`; no `assessed`, mastery, readiness or probability field.
   - Coverage: every requirement appears once (possibly `unknown`); no finding cites a requirement
     that is not in the input. A missing or extra finding is a validation failure, repaired once.
   - The model cannot write state; the service commits the validated proposal with run provenance.
3. **Versioning and fixtures.** New prompt/schema versions (`analyse-job/v2`, `analyse-candidate/v2`,
   `analyse-gaps/v1`) and manifest entries; v1 assets and schemas stay readable. The scripted gateway
   remains the offline implementation with exact-key responses; the live adapter stays `I5-02/E0`
   and out of scope. Budgets, one repair and redaction from ADR-005 still apply.
4. **Review still applies.** Model output is a proposal; the learner confirms/corrects/removes, and
   the reviewed version is authoritative. The correction stays self-reported and cannot rewrite the
   resolver’s mapping decision except through the review intent.
5. **Seed addendum.** `skill:csharp` and `skill:distributed-systems` (own words, aliases, provenance)
   are added to the reviewed seed so the frozen documented and transfer cases are reachable.

## Consequences

- Two or three model calls per analysis instead of one, so budgets and latency rise; the fixture
  gateway keeps tests deterministic and offline.
- Prompt injection is a first-class risk: source text is data, and the validator (not the prompt)
  enforces scope, spans, catalog membership and basis truthfulness.
- Mapping quality now depends on the model and the catalog; ambiguity is still deferred, never
  auto-merged, and the resolver remains the catalog authority.
- The deterministic policy module becomes a validator/composer; its existing basis matrix and
  no-promotion rules are reused, not discarded.
- The golden fixture (`backend-01`) needs v2 scripted responses and, where labels are asserted, a
  reviewer-confirmed expectation. No real data or live provider is involved.

## Alternatives rejected

- **Label-only mapping with a lexical resolver** — cannot map requirement sentences, and substring
  matching would attach the wrong skill.
- **Keep the deterministic policy as classifier** — leaves the pipeline unable to map requirements
  and contradicts the owner’s direction.
- **Let the model mint IDs or write records** — breaks ADR-004 authority and provenance.

## Revisit trigger

- Model mapping/classification quality on the frozen scenarios is worse than the deterministic
  matrix; then revert to validation of model-proposed **labels** with the resolver.
- A live provider cannot honour the strict schema or budget; that reopens the adapter, not the
  authority rule.
- The catalog grows beyond a prompt-sized subset; then the model proposes free labels and the
  resolver maps them, with the same validation gate.

# ADR-004 — Identity, scope, versioning and errors

- **Status:** accepted (CP1, 2026-12-04)
- **Decisions:** D-04 (identifier strategy), D-05 (auth), D-06 (error model), D-09 (retention defaults)
- **Source:** [plan §4.3, §6, §17.1–§17.3](../../tasks/plan.md), [Engine Spec §3.3–§4.1](../job-readiness-platform-intelligence-engine-spec.md), [IDD §9](../job-readiness-platform-intelligence-design.md)

## Context

Roleward stores two different kinds of identity. Shared knowledge — skills, concepts, technologies,
roles, objectives, resources, exercises and rubrics — is reviewed, diffed and cited by humans.
Private instance records — journeys, profiles, requirements, gaps, plans, activities, sessions,
attempts, evaluations, evidence, notes, packs, sources, spans, runs and events — need identifiers
that are unique, opaque and cheap. One scheme covering both conflates those jobs: it either makes
shared knowledge opaque to review, citation and export, or puts human-readable text into private
instance identifiers.

The choice is effectively permanent. Changing it later needs an alias table and a data migration,
so it is worth deciding deliberately, before B1 implements the types and C2 generates instance
records.

Scope, versioning and errors are inseparable from identity. Every record is owner-scoped and, where
relevant, journey-scoped; every authoritative record has a monotonic version; every commit is
idempotent; and every failure is a closed, typed code rather than an exception string. The API must
not leak whether a record exists outside the caller's scope, because that is the classic insecure
direct-object-reference leak.

Retention is recorded here because it bounds how long the identity-bearing records and their
payloads may live. The defaults are confirmed as **provisional** pending legal review, which is why
they are a separate later record (ADR-007 in H4) rather than an implementation detail.

## Decision

### D-04 — identifier strategy: option A, hybrid

Canonical identifiers are immutable, reviewable slugs. Instance identifiers are UUIDv7 values.
The grammars are taken verbatim from plan §17.2:

```text
^(skill|concept|technology|role|objective|resource|exercise|rubric):[a-z0-9]+(-[a-z0-9]+)*$
```

NFKC-normalised, ASCII lowercase, max 64 chars. A canonical ID is created once and never renamed; a
wrong or renamed label keeps its ID, and an alias row points to it.

```text
^(journey|profile|experience|requirement|gap|plan|activity|session|attempt|evaluation|evidence|observation|note|pack|source|span|run|event):
```

A lowercase UUIDv7 is appended after the colon. IDs are generated only by
`roleward.engine.ports.ids.IdFactory`; tests inject a deterministic sequence so fixture manifests hash
identically on every run.

- Synonyms and renames live in `canonical_aliases(alias, canonical_id, status, note)`. The table is
  **deferred to the resolver in I1-03**; it is not created in `0001_init`. The resolver returns
  `reuse | new | ambiguous | split` and never auto-merges, which is what makes the honesty
  requirement for ambiguity (T06) implementable.
- Source snapshots use a UUIDv7 plus a `content_hash` column. The ID is not derived from content,
  because normalisation and extraction versions legitimately change the hash.
- No identifier may include owner, journey, candidate, employer or user-supplied text.
- Model output may contain `temporary_id` values (`t1`, `r2`) that are call-scoped. Persisting one is a
  validation failure, not a silent mapping, and a model can never mint a canonical ID.
- B1 implements the ID types, B2 the canonical IDs, C2 the instance IDs and deterministic fixture
  generation.

### Claim identity — contract version 2 (F-03, amended 2026-12-05)

The owner approved F-03 option A at CP7. A private competency claim is an independently referable
record with its own instance identifier, `claim:<uuid7>`, added as a **contract version 2** event:

- The v1 grammar above is unchanged. `claim` is not added to the v1 instance union, so every
  committed v1 schema, stored row and client keeps decoding exactly as before.
- A v2 consumer opts in by naming `ClaimId`; the v1 `PersistedId` still refuses a claim identifier.
  There is no permissive fallback that accepts either grammar under one name.
- `CompetencyClaim` is a typed private record (`schema_version` 2) with a skill, optional objective,
  scope, asserted level, source-backed or self-reported basis and authorised source links. It is
  never stored as a `profile:` or `experience:` child, and a model never mints one.
- The four claim edges `CLAIMS_COMPETENCY`, `ABOUT_SKILL`, `SUPPORTS` and `CONTRADICTS` accept a claim
  endpoint only with correctly typed visible counterparts. The v1 relation contract still refuses a
  claim endpoint until I1.14 maps the prefix in `knowledge.py` and publishes `RelationV2`; that is a
  versioned relationship event, not a widening of the stored v1 relation type.
- Temporary, uppercase, v1-v4, lookalike and slug identifiers are refused with the existing
  `INVALID_DOCUMENT` failure, without echoing the submitted value.

The event is additive: it does not change D-04's canonical grammar, the v1 error model or the
instance-ID generation rule.

### D-05 — authentication: dev-only principal at I0

- I0 uses a development-only principal. It exists to exercise scope and isolation, not to
  authenticate a person.
- H1 (delivered 2026-12-04: `2bfb049`, merge `6558a77`) adds local Argon2id credentials, a
  server-side session with an opaque cookie, a CSRF token for unsafe requests and the
  principal-to-`Scope` dependency. See [backlog status](../backlog-status.md).
- No real personal data is accepted before H4/S6; production authentication and hosting remain open
  decisions.

### D-09 — retention defaults: provisional

- Journey content is retained 90 days after last activity; telemetry 30 days; backups 14 days.
- No provider retention is assumed.
- These values are **provisional pending legal review** and are revisited in H4, which wrote
  [ADR-007](ADR-007-data-inventory-and-retention.md) as `proposed` with the data inventory and the
  sign-off checklist. This record fixes that retention is a local obligation and that the numbers
  are not final; ADR-007 records the current categories and the enforcement gap. Neither treats the
  numbers as approved policy.

### D-06 — error model: option A

One closed wire vocabulary, typed, plus exception families, plus one central status mapping:

- `ErrorCode(StrEnum)` is the contract, exported to JSON Schema and OpenAPI. No string literals at
  call sites.
- `RolewardError(Exception)` carries `code`, a safe `message`, allowlisted `details` and `retryable`.
  Thin family subclasses — `ValidationFailure`, `NotFoundFailure`, `PermissionFailure`,
  `ConflictFailure`, `ProviderFailure`, `BudgetFailure` — let callers catch classes instead of
  comparing strings.
- The engine does not know HTTP status codes. The API maps code to status in one `CODE_TO_STATUS`
  table with an exhaustive test (F1).
- `ValueError`, `KeyError` and `AssertionError` are bugs, not domain outcomes. Adapters translate
  `sqlite3.IntegrityError`, `httpx.ConnectError` and provider errors into domain errors; no driver or
  SDK exception text reaches a client.
- The ten documented Engine Spec §4.1 codes are kept, and `NOT_FOUND` and `IDEMPOTENCY_CONFLICT` are
  added. `INTERNAL` was added by F1 for an unhandled failure and `UNAUTHENTICATED` by H1 for a
  missing, unknown or expired session, so a 401 has a typed code rather than reusing
  `ACCESS_DENIED`. Every addition is additive; removing or renaming a code is a contract version
  bump, not an edit.

`CODE_TO_STATUS`:

| Code | HTTP | Retryable |
|---|---|---|
| `INVALID_DOCUMENT`, `UNKNOWN_REFERENCE`, `AMBIGUOUS_ENTITY`, `POLICY_REJECTED` | 422 | no |
| `NOT_FOUND` (unknown **or** invisible outside scope) | 404 | no |
| `ACCESS_DENIED` (authenticated, action not permitted, or a failed CSRF check) | 403 | no |
| `UNAUTHENTICATED` (no valid session) | 401, with `WWW-Authenticate: Session` | no |
| `STALE_VERSION`, `IDEMPOTENCY_CONFLICT` | 409 | conditional |
| `BUDGET_EXCEEDED` (rate limiting itself arrives in S4-04) | 429 | no |
| `INVALID_MODEL_OUTPUT` | 502 | no (repair already attempted) |
| `PROVIDER_UNAVAILABLE`, `SOURCE_UNAVAILABLE` | 503 | yes |
| `INTERNAL` | 500 | no |

**No existence oracle.** Every record lookup is scope-filtered in SQL, so "not yours" and "does not
exist" are indistinguishable: both raise `NOT_FOUND`, and the API returns an identical 404 body with
near-identical timing. `ACCESS_DENIED` (403) is reserved for authenticated-but-not-permitted actions
that do not depend on a record existing — a closed journey, a disabled feature. Returning 403 for a
foreign ID is the classic IDOR leak and gets an explicit regression test in C5 (T22).

**Allowlisted error details.** Only these keys may appear in `details`:

```text
field, record_id, operation, expected_version, actual_version,
limit, retry_after_seconds, usage
```

Never payload text, prompts, source excerpts, tokens or another actor's identifiers. Server logs
carry `code`, `run_id`, `request_id`, method, path, status and latency; `INTERNAL` logs the traceback
server-side and returns a generic message; error handlers never log request bodies by default.

`application/problem+json` (RFC 9457) is not adopted as a second wire format: the Engine Spec already
defines the envelope and the UI wants one success/error shape. The envelope can add `type`/`title`
later without breaking clients.

### Versioning, idempotency and isolation

- `commit(scope, change_set, expected_versions, idempotency_key)`:
  1. compute `request_hash` over the normalised change set and expected versions;
  2. an existing key with the same hash returns the stored `CommitReceipt` without a second event;
  3. an existing key with a different hash raises `IDEMPOTENCY_CONFLICT`;
  4. any expected-version mismatch raises `STALE_VERSION` and writes nothing;
  5. otherwise it writes and returns a receipt with `run_id`, committed record versions and event IDs.
- The unique key is `(owner_id, operation, key)`; a retried attempt submission is the same attempt
  ID, and a genuinely new answer is a new ID (Engine Spec §3.4).
- Journey writes return the immutable revision named by the receipt. That revision supplies the
  constraints, declared hours and commit time. The verified request supplies its display title and
  status. A journey GET reads the version named by the owner-scoped projection.
- Scope is applied inside every lookup, including lists, events, runs and idempotency rows, before
  results reach a model or a client.
- Every private row carries `owner_id` and, where scoped, `journey_id`, with `ON DELETE CASCADE` from
  `journeys`. A cascade delete is built in S6-03. Immutability is append-only **within** retention
  policy, not an exception to deletion.

### Journey capacity at the S1-03 boundary

The API caps either horizon at 104 study weeks, matching the duration limit in the form. Full weeks
use the declared hours converted to minutes. A deadline inside a week requires explicit final-week
minutes between zero and the full-week budget. This implements Engine Spec §5.2 without assuming how
the learner distributes their time across days.

The immutable journey record stores the declared full-week hours when a partial-week budget is
explicit, including when the journey spans less than one week. The field is omitted from legacy
records and their receipt hash input. Existing partial-week records keep their saved allocation and
the form asks the learner to confirm capacity on their next edit. The SQLite tables retain their
existing shape, and the version 1 JSON Schema and OpenAPI exports describe the additive fields and
the explicit zero-minute capacity.

## Alternatives considered

### Identifier strategies (plan §17.2)

| Option | Shared knowledge | Instances | Assessment |
|---|---|---|---|
| **A — hybrid (chosen)** | `skill:api-idempotency` | `journey:019a…` UUIDv7 | Readable graph, export and review; matches the spec's own examples; standard time-ordered IDs with no dependency. Cost: two grammars and slug governance (alias table, collision review). |
| B — UUIDs everywhere | `skill:019a…` | `journey:019a…` | One grammar, rename-proof, unguessable; but graph diffs, fixture review, Obsidian export and debugging become opaque, and human aliases are still needed for resolution. |
| C — ULIDs everywhere | `skill:01J…` | `journey:01J…` | 26 characters and lexicographic order, but needs a dependency or a hand-rolled implementation when `uuid.uuid7` already gives the ordering benefit on 3.14. |
| D — sequential integers | `skill:42` | `journey:7` | Compact and fast, but leaks volume, is awkward across environments and backups, merges poorly, and still needs the type vocabulary. |

### Error model shapes (plan §17.3)

| Option | Shape | Assessment |
|---|---|---|
| **A — enum + exception families + central mapping (chosen)** | one `ErrorCode`, six family exceptions, one `CODE_TO_STATUS` table | Typed, testable, small; the exhaustive mapping test prevents drift. |
| B — one exception class per code | roughly 15 classes | More ceremony, no extra safety; catching is rarely per-code. |
| C — string codes only | `raise RolewardError("STALE_VERSION")` | No type safety, no OpenAPI closure, drifts silently. |

- **RFC 9457 `application/problem+json` as the wire format.** Rejected: two formats for one UI, and
  the Engine Spec envelope already carries status, warnings, refs and usage. The envelope can grow
  `type`/`title` compatibly.
- **Production authentication at I0.** Rejected: accounts, sessions and deployment are H1 work, and
  no real personal data is accepted before H4/S6. The dev-only principal is enough to prove scope and
  isolation now.
- **Rely on provider-side retention and keep local data indefinitely.** Rejected by D-09: no provider
  retention is assumed, retention is a local obligation, and deletion must remain possible. The
  provisional numbers keep the obligation explicit until legal review.
- **Use 403 for foreign records to avoid a lookup-shaped 404.** Rejected: it confirms existence and
  is the IDOR leak this ADR forbids. `ACCESS_DENIED` stays limited to policy denials that do not
  depend on a record existing.

## Consequences

- B1 implements `ErrorCode` and the exception families; F1 implements the exhaustive mapping, and H1
  adds the additive `UNAUTHENTICATED` row. A new code without a mapping row fails the build.
- B1 implements the ID types and grammar validation, B2 the canonical IDs, C2 the instance IDs and
  deterministic generation. Temp-ID rejection and ID immutability are tests, not review checks.
- `NOT_FOUND` is the only response for an invisible record. Any endpoint that needs different 403
  semantics must be justified in a new decision rather than added quietly.
- The alias table and resolver arrive in I1-03, so canonical IDs are immutable from B2 but renaming
  support is deferred; the grammar and the never-rename rule land now.
- Retention values are provisional, so UI copy, analytics and documentation must not claim they are
  final or compliant. H4 writes ADR-007 and the inventory.
- The error envelope and its allowlisted details are part of the exported contract, so a field
  addition is visible in JSON Schema and the drift test.
- Two-actor isolation and the no-oracle rule are proven by tests in C5 rather than by convention.

## Status

`accepted` at CP1 on 2026-12-04 — the human review of layout, pinned versions and the green CI run. See [backlog status](../backlog-status.md).

Originally recorded from the confirmed decisions in plan §17.1–§17.3. It is approved at CP1 and
binds B1, B2, C2, C4, C5 and F1. ADR-007 (retention) is not created here; H4 owns it.

Amended 2026-12-05: the owner approved F-03 option A at CP7, so the claim identity above is a
contract version 2 event. The v1 grammar, patterns and committed schemas are unchanged.

## Revisit trigger

- Any change to the identifier scheme needs an alias table and a data migration, so it is a new ADR
  with a migration plan, not an edit to the grammars.
- `uuid.uuid7` is unavailable (for example after the ADR-003 fallback to 3.13.5); the instance-ID
  implementation must be re-decided before C2.
- A new error code is added: enum, export, mapping row and exhaustive test change together. Removing
  or renaming a code is a contract version bump.
- H1 decides authentication mechanics and H4 completes legal review; D-05's dev principal and D-09's
  provisional retention are both superseded by those records rather than edited silently.
- A feature needs to signal that a record exists outside the caller's scope; that would reopen the
  no-existence-oracle rule and requires an explicit decision.
- The source library (L1-02) or the export milestone needs identity behaviour this record does not
  cover; the gap is recorded as a new ADR.

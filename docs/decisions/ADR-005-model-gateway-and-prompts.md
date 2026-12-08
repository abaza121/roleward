# ADR-005 — Model gateway and prompts

- **Status:** accepted (CP1, 2026-12-04)
- **Decisions:** gateway and prompt baseline confirmed in plan §7; no `D-xx` identifier
- **Source:** [plan §5, §7 and §17.1](../../tasks/plan.md), [Technical Design §5](../roleward-technical-design.md), [Engine Spec §2.2 and §4.2](../job-readiness-platform-intelligence-engine-spec.md)

## Context

The model provider is an interchangeable OpenAI-compatible Chat Completions endpoint with a
configurable base URL, a selected model identifier and a server-side credential. The key never
reaches the browser. The engine must produce typed, validated proposals rather than free text that
authoritative state accepts, and every test and CI run must work offline with no API key and no
spend.

That offline requirement is the hardest constraint. Model output is also untrusted input: malformed
JSON, unknown fields, invented references and call-scoped temporary IDs all have to be rejected
deterministically, not interpreted generously. Results have to record which prompt, policy and
rubric versions produced them, and usage has to be recorded honestly even when the provider omits it.

The design pack already fixes the shape: a `ModelGateway` protocol in the engine, a scripted adapter
for tests, one live adapter deferred to I5-02/E0, prompt assets under version control, and one
bounded repair call. This record captures that baseline so B4 implements it once rather than
rediscovering it.

## Decision

### Gateway protocol

| Member | I0 behaviour |
|---|---|
| `generate(task, context, output_schema, limits) -> ModelResult` | implemented by `ScriptedGateway` |
| `stream(task, context, limits) -> TutorStream` | declared, not used until S4-02 |
| `capabilities() -> Capabilities` | static record; live probing arrives with I5-02/E0 |
| `usage` on every result | `{input_tokens, output_tokens, cost, unknown: bool}`; missing usage → `unknown=True`, `cost=None` |

- `ScriptedGateway` is the default in tests and whenever `ROLEWARD_LLM_MODE=fixture`.
- The scripted adapter resolves a response by `(task, prompt_version, output_schema, call_index)`,
  never by fuzzy matching, and fails loudly on a missing fixture. A missing fixture is a test defect,
  not a reason to return an empty or generic result.
- The live OpenAI-compatible adapter file may be created in I5-02/E0 only. No HTTP call is made in
  this plan; live mode refuses to start without a base URL and a model.
- Provider and search calls happen outside any write transaction; the guard in C4 fails the build if a
  gateway call observes an open write transaction.

### Prompts and versioning

- Prompt assets and response fixtures live in `backend/roleward/prompts/manifest.json` and
  `backend/roleward/prompts/tasks/<task>/v<n>/…`.
- `CONTRACT_SCHEMA_VERSION = 1` is one version for the wire contract. `prompt_version`,
  `policy_version` and `rubric_version` are independent strings and are recorded on every operation
  run, together with the resolved model. A prompt change is a new version directory and a manifest
  entry; it is never an in-place edit that leaves old runs unattributed.
- The operation-run record stores the resolved model, prompt version, policy version, usage and
  outcome, so a result can be traced back to the exact inputs that produced it.

### Contract and asset versions after the claim event

- `CONTRACT_SCHEMA_VERSION` stays 1 for the v1 document set. The competency claim is the first record
  that declares its own `schema_version` 2; the v2 addition is published beside the byte-stable v1
  schemas and never rewrites them (I1.10).
- A change to a prompt, output schema or analysis policy is a new version plus a manifest entry with
  its reason, v1/v2 compatibility statement and regression evidence. Prior assets and the run
  provenance that names them stay reproducible.
- The scripted gateway resolves a fixture by task, prompt version, output schema and call index. A
  missing response fails explicitly rather than falling back to another version.

### Validation and repair

- Validation path: parse JSON, validate against the strict Pydantic output model, then apply business
  rules. Unknown fields are rejected.
- On failure, exactly **one** bounded repair call is made and recorded. If that also fails, the
  operation fails as `INVALID_MODEL_OUTPUT`, the operation run is `failed`, and nothing is committed.
- Model proposals never write authoritative state directly. A validated proposal enters the normal
  change-set and commit path (ADR-002), and `temporary_id` values are call-scoped; persisting one is a
  validation failure (ADR-004).

### Configuration and secrets

Settings are read from the environment with validation and explicit defaults, in
`roleward/api/settings.py`, and shared with the developer CLI:

```text
ROLEWARD_ENV, ROLEWARD_LLM_MODE, ROLEWARD_LLM_BASE_URL, ROLEWARD_LLM_API_KEY,
ROLEWARD_LLM_MODEL, ROLEWARD_LLM_TIMEOUT_SECONDS, ROLEWARD_LLM_MAX_RETRIES,
ROLEWARD_DB_PATH, ROLEWARD_STORAGE_PATH
```

- The API key is read once and held in a `SecretStr`; it is never rendered in `repr`, never logged,
  never included in error details and never sent to the browser.
- `.env.example` contains placeholders only. No real `.env` file, key or token is committed.
- A `BUDGET_EXCEEDED` code exists in the contract; rate limiting itself arrives in S4-04. No live spend
  happens in this plan.

## Alternatives considered

- **Use a provider-specific API surface** (a Responses API, provider file or search endpoints).
  Rejected: the product requires an interchangeable OpenAI-compatible endpoint with a configurable
  base URL and model. Provider-specific features would couple the engine to one vendor and break the
  replaceable-adapter boundary.
- **Make the live provider the default in tests or CI.** Rejected: CI must run offline with no
  credentials, and live spend is explicitly out of scope. Live provider tests remain explicit opt-in
  with a bounded budget after I5-02/E0.
- **Resolve fixtures by task name or fuzzy match.** Rejected: it hides a missing fixture behind a
  plausible response and makes a failure depend on ordering. Resolution is the exact tuple and a
  missing fixture fails loudly.
- **Retry malformed model output until it validates.** Rejected: one bounded repair, then
  `INVALID_MODEL_OUTPUT`. Unbounded retries cost money and turn a contract failure into latency.
- **Record missing usage as zero.** Rejected: it understates cost and hides provider behaviour. The
  result carries `unknown=True` and a null cost (T30).
- **Inline prompt strings in code instead of versioned assets.** Rejected: `prompt_version` must
  identify the exact text used, fixtures resolve by version, and an operation run has to name the
  prompt that produced it.

## Consequences

- B4 can implement and test the whole engine path with no key and no network, including repair,
  unknown usage and missing-fixture failure.
- A prompt edit is a versioned asset change with a manifest entry; old results keep pointing at the
  prompt they used, and the schema drift test covers the contract side.
- The single-repair policy is measurable: operation runs record repair attempts, so the live spike can
  report a repair rate instead of guessing.
- Streaming is contracted but unused until S4-02, so the UI has no half-built streaming path to
  harden early.
- The live adapter cannot land before I5-02/E0. Any request to call a provider earlier is a scope
  change, not an implementation detail.
- Secrets stay server-side by construction; the built bundle cannot contain the key because it is
  never sent to the client.

## Status

`accepted` at CP1 on 2026-12-04 — the human review of layout, pinned versions and the green CI run. See [backlog status](../backlog-status.md).

Originally recorded from the confirmed gateway and prompt baseline in plan §7 and §17.1. It is
approved at CP1 and binds B4, F1 and the fixtures in D1–D3. The live adapter remains out of scope.

Amended 2026-12-05: the F-03 claim event adds a v2 record beside the byte-stable v1 schema set; the
versioning rule above states how prompt and schema assets move without attributing old runs to new
code.

## Revisit trigger

- I5-02/E0 adds the live OpenAI-compatible adapter and live capability probing; model routing,
  timeouts, retries and budget enforcement are reviewed there against measured behaviour.
- S4-02 brings streaming into use; the `stream` contract, provisional rendering and announcement
  strategy are decided with the UI work.
- S4-04 introduces rate limiting and budget enforcement; `BUDGET_EXCEEDED` behaviour and the
  `retry_after_seconds` detail are finalized there.
- A provider cannot honour the OpenAI-compatible request or response shape, or cannot return output
  strict enough for the validation path; that reopens the adapter contract, not the untrusted-output
  rule.
- The live spike shows the one-repair policy is too strict or too expensive; changing it is a new
  decision with evidence, not a silent retry increase.
- A prompt or output-schema change requires a contract version bump; the versioning scheme is
  reviewed with that bump.

## Amendment 2026-12-05 — fixture repins for engine-minted identifiers

The golden journey exposed a limit the original rule did not anticipate. The engine mints an activity id
and a pack id per run (`activity:<uuid7>`, `pack:<uuid7>`), tells the model which ones it pinned, and
then refuses a proposal that names a different one. A **committed** scripted response cannot carry those
ids, because it is keyed by `(task, prompt_version, output_schema, call_index)` and never sees the
request, so the lesson route could not succeed in fixture mode at all.

The resolution keeps the exact-tuple rule and the untrusted-output rule intact:

- A scripted response may declare a **repin placeholder** for an engine-owned field, naming the request
  field it echoes (for example `{"$pin": "activity_id"}`). The adapter resolves it from the request it
  was given, in fixture mode only.
- The engine still compares the resolved value exactly. A placeholder only reproduces what the prompt
  already told the model, so the check keeps catching a response meant for a different activity or pack.
- No wire contract changes and no live path changes: live responses are untrusted output as before, and
  a live model that names the wrong id is still refused.

Evidence: the observation that the committed `lesson-materialiser/v1` asset returns 201 when its own ids
are seeded and 502 `INVALID_MODEL_OUTPUT` on `activity_id` and on `pack.pack_id` for runtime-minted ids
(`F-GOLDEN-04`). The alternative — dropping the id pin from the proposal — was rejected because it would
remove the check that catches a model writing for the wrong record.

**Amendment 2026-12-05 — request-selected scripted families.** The exact-tuple key gained one
addition: a task may name a family in code and let the adapter select the registered case from a
**request** fact the context states (the assessor selects by `attempt_number`). The manifest entries,
keys and order are unchanged, an unregistered ordinal is a `MissingFixtureError` rather than a borrowed
response, and selection reads only the first rendered occurrence of the field, so learner answer text
cannot steer which case is used. The assessor proposal carries no engine-minted id, so it needs no
`$pin` placeholder. Evidence: `3a8fdc5`; a mounted walk returned `not_met`, `partially_met` and `met`
for attempts 1–3 with the same evaluation id on a fourth request.

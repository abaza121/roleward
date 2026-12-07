# Analysis operation contract fixtures

This page is the fixture summary the additive analysis-operation routes publish for client work: the
request and response documents those routes actually answer with, so a generated client can be bound
to the real shapes rather than to a paraphrase of them. It is a contract fixture, not a schema
source: [`backend/openapi.json`](../../backend/openapi.json) stays authoritative and the generated
client is regenerated from it (INF-B05).

Every document below was captured from the served application the operation tests in
[`tests/api/test_infer_operations.py`](../../backend/tests/api/test_infer_operations.py) drive, over
the frozen synthetic `backend-01` scenario and a migrated SQLite file, with no provider call. The
identifiers, versions and instants are that fixture's synthetic values; the test named for each
example asserts the part of it that is the contract. Nothing here carries source text, a prompt, a
model answer, a provider payload or learner data, and nothing here may: the status document is
closed metadata by construction, so a copy of it is safe to publish, log and review.

## The four additive operations

| Method | Template | Success | Notes |
| --- | --- | --- | --- |
| `POST` | `/api/v1/journeys/{journey_id}/analysis-operations` | `202` | Session, `X-CSRF-Token` and `Idempotency-Key` required. Answers the summary and a `Location` header. |
| `GET` | `/api/v1/journeys/{journey_id}/analysis-operations/{run_id}` | `200` | Reads one operation's summary. |
| `GET` | `/api/v1/journeys/{journey_id}/analysis-operations?kind=job\|review` | `200` | Reads the newest operation of one kind. Answers the ordinary `404` failure envelope when the journey holds none. |
| `POST` | `/api/v1/journeys/{journey_id}/analysis-operations/{run_id}/retry` | `202` | Session, `X-CSRF-Token` and a fresh `Idempotency-Key` required. Answers the attempt it queued (or the attempt it adopted) and a `Location` header. |

All four success responses are `Cache-Control: no-store`, and the two unsafe operations answer the
shared `403 ACCESS_DENIED` failure envelope when the session's CSRF token is missing. A refused
request, an unknown or foreign identifier and a journey with nothing to reattach to all answer the
same failure envelope the rest of the API publishes:

```json
{
  "schema_version": 1,
  "status": "failed",
  "result": {
    "schema_version": 1,
    "code": "NOT_FOUND",
    "message": "The requested record is not available.",
    "details": {},
    "retryable": false
  }
}
```

## Start a job operation

```http
POST /api/v1/journeys/journey:0190f3a0-0000-7000-8000-000000000001/analysis-operations
Content-Type: application/json
Idempotency-Key: infer-operations-job-0001
X-CSRF-Token: <the session's token>
```

with this body:

<!-- contract-example: start-job-request -->
```json
{
  "schema_version": 1,
  "kind": "job",
  "source_id": "source:01a24276-7600-71e9-a083-f934c1b2d4e5"
}
```

The `202` answer carries `Location:
/api/v1/journeys/journey:0190f3a0-0000-7000-8000-000000000001/analysis-operations/run:0190f3a0-2000-7000-8000-000000000001`
and `Cache-Control: no-store`:

<!-- contract-example: start-job-response -->
```json
{
  "schema_version": 1,
  "status": "complete",
  "result": {
    "schema_version": 1,
    "run_id": "run:0190f3a0-2000-7000-8000-000000000001",
    "kind": "job",
    "state": "queued",
    "revision": 1,
    "updated_at": "2026-12-12T09:00:01Z",
    "inputs": [
      {
        "schema_version": 1,
        "source_id": "source:01a24276-7600-71e9-a083-f934c1b2d4e5",
        "version": 1
      }
    ],
    "steps": {
      "job": {
        "schema_version": 1,
        "state": "queued",
        "phase": "queued",
        "run_id": "run:0190f3a0-2000-7000-8000-000000000001"
      }
    },
    "retryable": false,
    "error_code": null,
    "result_run_id": null
  }
}
```

A job operation is one stage, so its summary carries one `job` entry. Until a worker publishes a
child row for that stage, the entry is rendered from the operation's own queue row, which is why its
`run_id` is the run the start reserved.

## Start a review operation

A review is composed from two saved inputs and names both, never `source_id`:

```http
POST /api/v1/journeys/journey:0190f3a0-0000-7000-8000-000000000001/analysis-operations
Content-Type: application/json
Idempotency-Key: infer-operations-review-0001
X-CSRF-Token: <the session's token>
```

with this body:

<!-- contract-example: start-review-request -->
```json
{
  "schema_version": 1,
  "kind": "review",
  "job_source_id": "source:01a24276-7600-71e9-a083-f934c1b2d4e5",
  "candidate_source_id": "source:0190f3a0-0000-7000-8000-000000000101"
}
```

<!-- contract-example: start-review-response -->
```json
{
  "schema_version": 1,
  "status": "complete",
  "result": {
    "schema_version": 1,
    "run_id": "run:0190f3a0-2000-7000-8000-000000000002",
    "kind": "review",
    "state": "queued",
    "revision": 1,
    "updated_at": "2026-12-12T09:00:02Z",
    "inputs": [
      {
        "schema_version": 1,
        "source_id": "source:01a24276-7600-71e9-a083-f934c1b2d4e5",
        "version": 1
      },
      {
        "schema_version": 1,
        "source_id": "source:0190f3a0-0000-7000-8000-000000000101",
        "version": 1
      }
    ],
    "steps": {},
    "retryable": false,
    "error_code": null,
    "result_run_id": null
  }
}
```

`steps` is `{}` here on purpose. A start names the stages a review *will* run; a step appears only
once the workflow has created the child row that runs it, so a review start reports no step at all
and a client must render "pending" from the parent's own `state` until the first step arrives.

## Status with three steps

Once a review's workflow has recorded its three child rows, the status read publishes them in
workflow order — `job`, `candidate`, `gaps` — each with the state and phase it recorded and the run
it commits through. A step with no attempt yet carries `null` for both.

<!-- contract-example: status-three-steps -->
```json
{
  "schema_version": 1,
  "status": "complete",
  "result": {
    "schema_version": 1,
    "run_id": "run:0190f3a0-2000-7000-8000-000000000002",
    "kind": "review",
    "state": "running",
    "revision": 2,
    "updated_at": "2026-12-12T09:00:02Z",
    "inputs": [
      {
        "schema_version": 1,
        "source_id": "source:01a24276-7600-71e9-a083-f934c1b2d4e5",
        "version": 1
      },
      {
        "schema_version": 1,
        "source_id": "source:0190f3a0-0000-7000-8000-000000000101",
        "version": 1
      }
    ],
    "steps": {
      "job": {
        "schema_version": 1,
        "state": "complete",
        "phase": "ready",
        "run_id": "run:0190f3a0-3000-7000-8000-000000000001"
      },
      "candidate": {
        "schema_version": 1,
        "state": "running",
        "phase": "requesting_model",
        "run_id": "run:0190f3a0-3000-7000-8000-000000000002"
      },
      "gaps": {
        "schema_version": 1,
        "state": "pending",
        "phase": null,
        "run_id": null
      }
    },
    "retryable": false,
    "error_code": null,
    "result_run_id": null
  }
}
```

`result_run_id` is `null` because the gap stage has published no result. It names a run only once
the kind's result stage is `complete` or `partial`, so a client never reads a result that does not
exist.

## Latest by kind, with nothing to reattach to

The collection read requires `kind`. When the journey holds no operation of that kind, the answer is
the ordinary scoped failure envelope — the same body an unknown or foreign journey answers:

<!-- contract-example: latest-not-found -->
```json
{
  "schema_version": 1,
  "status": "failed",
  "result": {
    "schema_version": 1,
    "code": "NOT_FOUND",
    "message": "The requested record is not available.",
    "details": {},
    "retryable": false
  }
}
```

A client treats this as "reattach to nothing": it starts a new operation rather than inventing an
empty success document, and it must not present the `404` as an error state of a journey that does
have one.

## Retry a failed or interrupted operation

The retry states nothing in a body — the prior operation's pinned versions are the request — and
takes a fresh `Idempotency-Key` once per explicit action:

```http
POST /api/v1/journeys/journey:0190f3a0-0000-7000-8000-000000000001/analysis-operations/run:0190f3a0-2000-7000-8000-000000000001/retry
Idempotency-Key: infer-operations-retry-0001
X-CSRF-Token: <the session's token>
```

<!-- contract-example: retry-response -->
```json
{
  "schema_version": 1,
  "status": "complete",
  "result": {
    "schema_version": 1,
    "run_id": "run:0190f3a0-2000-7000-8000-000000000003",
    "kind": "job",
    "state": "queued",
    "revision": 1,
    "updated_at": "2026-12-12T09:00:03Z",
    "inputs": [
      {
        "schema_version": 1,
        "source_id": "source:01a24276-7600-71e9-a083-f934c1b2d4e5",
        "version": 1
      }
    ],
    "steps": {
      "job": {
        "schema_version": 1,
        "state": "queued",
        "phase": "queued",
        "run_id": "run:0190f3a0-2000-7000-8000-000000000003"
      }
    },
    "retryable": false,
    "error_code": null,
    "result_run_id": null
  }
}
```

The `202` answer carries `Location` for the attempt's own status route and `Cache-Control:
no-store`. Pressing the same key again answers the attempt it already admitted; a retry that finds a
compatible committed result answers with that run instead, so a client must read `run_id` from the
answer rather than assume it differs from the failed one.

## What a client may rely on

- **States** are `queued`, `running`, `complete`, `partial`, `needs_input`, `failed` and
  `interrupted`. A **step** additionally reports `pending` and `skipped`.
- **Phases** are `queued`, `loading_inputs`, `requesting_model`, `validating`, `committing` and
  `ready`, or `null` before the stage recorded one. A client announces a phase only when it is
  present and must tolerate phases being skipped between two polls.
- **`revision`** is the only ordering authority: ignore an answer whose revision is not greater than
  the one already held for that run. `updated_at` is display text, not an ordering key.
- **`inputs`** are `{schema_version, source_id, version}` pairs in the order the start stated them.
  A client checks that they match the visible selection before attaching to an operation.
- **`steps`** is keyed by stage and only publishes stages that exist, in the order `job`,
  `candidate`, `gaps`. An empty object is a valid, meaningful answer.
- **`retryable`** is the server's statement that a new attempt may continue the work; only `failed`
  and `interrupted` rows report `true`. It never promises that a retry will be accepted.
- **Every non-2xx answer** is the failure envelope above, whatever the status code. A foreign or
  unknown identifier and an identifier belonging to another journey are answered identically, so a
  client has no reachable oracle for another account's operations.

## Where each example is proved

| Example | Test |
| --- | --- |
| Job start request and `202` summary | `tests/api/test_infer_operations.py::test_the_status_route_answers_the_documented_summary_with_a_location_header` |
| Review start with no steps, and the three-step status | `tests/api/test_infer_operations.py::test_the_review_status_publishes_the_three_stages_it_recorded` |
| No source text in a review status | `tests/api/test_infer_operations.py::test_the_status_document_carries_no_source_prompt_or_model_text` |
| Latest-by-kind `404` | `tests/api/test_infer_operations.py::test_latest_by_kind_answers_the_documented_404_when_none_exists` |
| Retry `202` with `Location` and `no-store` | `tests/api/test_infer_operations.py::test_the_retry_route_answers_202_with_location_and_no_store` |
| Every success is `no-store`, the unsafe pair is CSRF-fenced | `tests/api/test_infer_operations.py::test_every_response_is_no_store_and_the_start_requires_csrf`, `tests/api/test_openapi.py::test_every_additive_success_answer_is_uncacheable` |
| These shapes against the committed document | `tests/api/test_openapi.py::test_the_published_fixture_summary_matches_the_published_contract` |
| The legacy `/analyses` contract is unchanged | `tests/api/test_openapi.py::test_the_legacy_analysis_contract_is_byte_identical_to_the_baseline` |

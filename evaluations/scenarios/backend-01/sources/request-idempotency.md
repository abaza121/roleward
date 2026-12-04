# Synthetic operations note: request keys and duplicate writes

Synthetic fixture - invented documentation written for roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes how one synthetic service handles a client that retries a write request. It is
written for training and evaluation only.

## 2. The request key

A client that may retry a write sends a request key in the `Idempotency-Key` header. The key is
chosen by the client and identifies one intent, not one attempt: every retry of the same intent
reuses the same key, and a new intent uses a new key.

The service requires a key on every request that creates or changes a resource. A request without a
key is rejected before the handler runs, so no write happens and no key is recorded.

## 3. Recording the outcome

The service writes a record of the request key together with the outcome of the handler: the status
code and the response body it produced. The record and the effect of the handler are written in one
transaction, so a stored outcome never describes a write that did not happen.

When a request arrives with a key that already has a stored outcome, the service replays the stored
status code and body and does not run the handler again.

## 4. Retention and expiry

A stored request key is kept for a fixed retention window. After the window the key may be reused,
because a retry that arrives later than the window is a new intent as far as the service is
concerned. The window is a product decision; this note does not fix a duration.

## 5. What this note does not cover

It does not describe how two service instances that receive the same request key at the same moment
agree on which one runs the handler. That coordination question belongs to the storage layer and is
out of scope here.

## 6. Superseded revision, kept for the conflict case

Synthetic fixture appendix. An earlier revision of this note, since withdrawn, fixed the retention
window at a flat 24 hours — a stored key older than that was discarded, and a request that arrived
after it was handled as a new intent. That revision was withdrawn because a client that backs off for
longer than a day loses its original outcome without ever receiving a replay. Sections 3 and 4 above
state the current rule instead, so the two statements cannot both be applied. This appendix keeps the
older wording visible for the conflict case; it is not the selected guidance.

# Synthetic idempotency note IDM-02: storing and replaying the outcome

Synthetic fixture - invented documentation written for Roleward evaluation. It is not a real
specification, vendor page or standard, and no external text is quoted.

## 1. Scope

This note describes what one synthetic service stores beside a request key and what a duplicate
request receives. It applies independently of any product version.

## 2. Guidance

The service stores the request key with the status code and body the handler produced, and writes
that record in the same transaction as the effect itself. A later request that presents an existing
key receives the stored status code and body, and the handler does not run again. Because the record
and the effect commit together, a stored outcome never describes a write that did not happen, and a
crash before the commit leaves neither.

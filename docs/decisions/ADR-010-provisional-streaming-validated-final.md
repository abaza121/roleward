# ADR-010 — Provisional streaming, validated final turn

- **Status:** accepted (owner approval, 2026-12-05; plan §6.2 D-14, decision O-5)
- **Related:** ADR-005 (gateway, prompts, redaction), ADR-006 (rendering safety), plan §7.3
- **Scope:** tutor turns and any streamed model surface in I3–I4

## Context

ADR-006 deferred the streaming decision to S4-02 and left the web shell able to render Markdown but
not to announce partial model output. The tutor is the first surface where waiting for a complete
answer costs the learner real time, and it is also the first where a half-written answer could be
mistaken for a committed one. The owner asked for streaming to be implemented fully (O-5), and the
existing contracts already distinguish a proposal from a validated record.

## Decision

1. **Provisional text is streamed; the final validated turn is authoritative.** `tutor_turn` emits
   `text_delta` events over SSE and has a polling fallback that reads the same operation. Only the
   final turn — validated citations, assistance state and manifest — is persisted, and it is what a
   reload, an export or an evidence projection may read.
2. **A disconnect never finalises.** The session record keeps an interrupted draft with a status
   that says so. Resuming continues from that draft; it does not mint a second final answer and does
   not present partial text as committed.
3. **One idempotent turn key.** A retry after a lost connection either replays the committed turn or
   resumes the draft; it cannot duplicate a turn or bill a second model call for the same key.
4. **The client announces only the final answer.** Assistive technology hears the validated turn, not
   each delta. The provisional text is inert until validated, rendered through the same sanitised
   Markdown and citation pipeline (ADR-006) with raw HTML disabled.

## Consequences

- The SSE route is a transport over the operation, not a second implementation: it consumes the same
  service and commits only that service's validated result.
- A citation that fails validation is repaired once, then qualified or omitted; the streamed text may
  therefore differ from the final answer, and the UI must tolerate that without presenting the
  difference as an error in the learner's input.
- Interrupted drafts become real records with a recoverable state, so the session table needs a
  status and a draft pointer (X.04) rather than an implicit "latest message" rule.
- Polling stays a first-class fallback; a client without SSE is not degraded beyond latency.

## Alternatives rejected

- **Polling only.** Rejected by the owner's O-5: it is safe but gives up the latency the tutor needs.
- **Commit each delta.** Rejected: it would persist unvalidated model text and make a disconnect
  authoritative.
- **Stream and let the client assemble the final answer.** Rejected: the client cannot validate
  citations or mint the turn, and the server would lose the audit trail.

## Revisit trigger

Revisit if a provider cannot stream reliably enough to justify the SSE path, or if a second streamed
surface (for example live prompt optimization) needs a different event contract; both are contract
events with their own record, not silent changes to this one.

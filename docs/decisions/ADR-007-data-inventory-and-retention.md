# ADR-007 — Data inventory and retention defaults

- **Status:** accepted (owner decision, 2026-12-05; D-1 confirmed, D-2…D-7 still open in the
  [sign-off checklist](../privacy/sign-off-checklist.md))
- **Decisions:** D-09 (retention defaults, completed; not re-decided here)
- **Source:** [plan §12 H4](../../tasks/plan.md), [ADR-004](ADR-004-identity-scope-versioning-errors.md), [backlog S1-04](../backlog-status.md), [data inventory](../privacy/data-inventory.md), [sign-off checklist](../privacy/sign-off-checklist.md)

## Context

H4 must make the data story inspectable and honest before any real personal data is accepted.
ADR-004 recorded D-09 as a provisional retention position and explicitly left the inventory and the
final record to H4. Four facts about this build make that record necessary now.

1. The build stores accounts (email, Argon2id password hash, owner id, creation time), sessions
   (SHA-256 session-token hash, CSRF token, issue and expiry instants, owner id) and, since H2,
   journeys (title, mode, dates, weekly hours/capacity, status, plus the authoritative journey record
   and the operation-run and replay-key rows its commit writes) in a local SQLite file. The event
   journal holds only synthetic rows written by a developer verification command; no analysis, plan,
   lesson, source, assessment or evidence content is collected. The request log records only request
   id, method, path, status and latency. Local telemetry is off by default; when enabled it writes
   only the closed allowlisted record (event, time, request id, method, route template, status,
   duration, typed error code) to a JSONL file under the storage path, with no content or identifier
   from a request.
2. D-09 fixed 90 days for journey content after last activity, 30 days for telemetry and 14 days for
   backups, with no provider retention assumed, but no record states what those numbers apply to,
   that nothing enforces them, or which categories they do not cover.
3. No purge job exists, and export and deletion controls do not exist; the deletion workflow arrives
   in S6-03 and the controls in S6/I4. Data therefore stays until an operator removes it by hand.
4. Fixture mode is the default and the only mode with a transport; the settings accept a live mode,
   but this build cannot call a provider. Legal review of the retention values and the provider
   terms has not happened.

## Decision

Adopt `docs/privacy/data-inventory.md` as the authoritative inventory of what this build stores, and
keep the following retention defaults as **provisional obligations pending legal review**:

1. Journey content: 90 days after the last activity.
2. Telemetry: 30 days, applied by a callable `purge_expired` helper; no scheduler calls it yet.
3. Backups: 14 days.
4. No provider retention is assumed.
5. Every value is provisional pending legal review. None is approved policy; only the telemetry
   helper applies its value, and no purge nor deletion job runs on a schedule, so the rest describe
   work to implement rather than behaviour to rely on.
6. The operational request log and account rows have no confirmed value. D-09 names neither; they are
   recorded as open owner decisions rather than filled with invented numbers.
7. No provider call happens in this build. If a live transport is added and configured, the job
   advert, CV and prompt content would be sent to the configured OpenAI-compatible provider; that is
   a future condition, not a current capability. Telemetry never leaves the machine: the only sink is
   the local JSONL file described above, with no remote transport.

The `/settings/data` page states points 1–7 in plain language, and no real personal data may enter
the system until `docs/privacy/sign-off-checklist.md` is complete and deletion and export are
verified. Neither this record nor the page claims legal status, certification or a protection the
build does not provide.

## Alternatives considered

- **Leave retention only in ADR-004 and skip a separate record.** Rejected: D-09 explicitly reserves
  ADR-007 for the inventory and the completed decision, and the owner gate needs one reviewable
  record.
- **Treat 90/30/14 as approved policy now.** Rejected: legal review has not happened, and both the
  page and the documentation would then state something untrue.
- **Invent retention values for accounts, the request log and backups-as-behaviour.** Rejected: D-09
  gives no basis, and a made-up number hides the gap instead of recording it.
- **Choose different numbers now (shorter or longer).** Rejected: no evidence or review supports a
  change; the values stay as recorded until the review answers.
- **Implement the purge job in H4 so the numbers become true.** Rejected: H4 is inventory and
  disclosure, deletion execution belongs to S6, and enforcing unreviewed values would prejudge the
  legal decision.
- **Withhold the learner page until the controls exist.** Rejected: PRD US-17 asks for the
  disclosure, and the honest page is what prevents a false expectation while the controls are
  missing.
- **Describe the build as compliant or protected.** Rejected: no basis for the claim; the copy and
  both test layers enforce its absence.

## Consequences

- D-09 is completed, not superseded: its numbers are unchanged, and this record adds the inventory,
  the enforcement gap and the categories it does not cover.
- The retention values remain provisional, so UI copy, analytics and documentation must not present
  them as final or approved. The page test and the browser test fail if that vocabulary returns.
- Until a purge job exists, expiry is a manual operator action; an expired session row is deleted
  when presented again or signed out, and otherwise stays in the file. Telemetry has a 30-day helper
  but no scheduler, so an operator removes old files as well.
- The inventory is maintained with the code: a new table, route, log field or processor changes it in
  the same commit. H2's journey routes and H5's local telemetry are already reflected; S2 (uploads)
  will add rows.
- H5 added the allowlisted local telemetry sink and its review item; S6 adds deletion and export,
  which turns the retention obligations into behaviour and updates this ADR.
- The owner sign-off checklist gates real CVs and learner data; a green test run is not a sign-off.
- F-11 (no sign-in throttle) and F-12 (session cookie prefix) remain recorded as backlog findings;
  this ADR does not resolve them.

## Revisit trigger

- Legal review returns approved retention values that differ from 90/30/14, or rejects the no
  provider-retention assumption.
- A purge job, deletion workflow or export control ships (S6/I4, S6-03), changing obligations into
  behaviour.
- A new data category, table, log field or processor appears: H2 journey routes and H5 local
  telemetry are already recorded, and S2 uploads or a live provider transport will add rows.
- The configured provider or its terms change, or live mode gains a transport.
- The sign-off checklist is completed, replaced or a decision is rejected.
- Account and request-log retention are decided; this ADR and the inventory are updated then.

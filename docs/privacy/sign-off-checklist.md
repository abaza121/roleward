# Privacy sign-off checklist

Purpose: collect the owner decisions that must be answered before this system may hold real personal
data. It is a list of questions, not a placeholder for a review. D-1 and D-2 are recorded below with
their evidence; the remaining rows stay `open`, and the sign-off block is filled only for the
decisions actually answered.

Read it with the [data inventory](data-inventory.md), which states what this build stores, which
controls exist and which do not.

## How to use it

1. Answer every decision below. Attach the evidence named in the row; an answer without evidence is
   not a sign-off.
2. When a row is answered, record who answered it, the date and the commit or document that carries
   the evidence in the sign-off block.
3. Until every row is answered, apply the rule in the next section: no real data enters the system.

## Owner decisions

| # | Decision to take | Evidence to attach | Status |
|---|---|---|---|
| D-1 | Legal review of the provisional retention values: journey content 90 days after last activity, telemetry 30 days, backups 14 days. Confirm, replace or reject each value, and record it as approved policy rather than a provisional default | Written review or the reviewed replacement values, referenced from ADR-007 | **answered 2026-12-05** — all three values confirmed by the owner and promoted from provisional defaults to approved policy in ADR-007 |
| D-2 | Review the terms of the configured OpenAI-compatible provider: what the provider does with submitted content, where it processes it and under which terms | The provider's terms or data-processing document and the reviewed position | **answered 2026-12-05** — owner reviewed the terms. The live adapter is now implemented (LIVE.01) and was used for synthetic cases under the owner's ledger (LIVE.04/LIVE.05); fixture mode remains the default. The provider document is external to this repository and must be attached to this record before any real learner content is sent |
| D-3 | Confirm that no provider retention is assumed. The build must not depend on a provider deleting what it receives | A statement of the assumption and the provider evidence behind it | open |
| D-4 | Verify deletion controls: account, journey and content deletion, the cascade from a journey to its scoped rows, and the documented backup expiry and purge (S6/I4, S6-03) | A recorded verification run against a real database, not only a design note | **open** — local journey and account deletion exist and are verified (I4.07/I4.09; 10 and 18 recorded tests), but deployed purge, backup expiry and the operator arrangement for backup copies are still missing |
| D-5 | Verify export controls: a learner can obtain their own data, and the export excludes secrets and unauthorised content (S6/I4) | A recorded verification run and one reviewed export | **open** — the export exists and the browser journey downloads it (I4.06/G.03), but no human has reviewed one export and the deployed controls remain unbuilt |
| D-6 | Review the telemetry allowlist: event names and properties, with no document, answer, prompt or token content (H5) | The reviewed allowlist and the redaction test result | open |
| D-7 | Set a retention value for the operational request log and for account rows. Neither is named in D-09, and the inventory records both as gaps rather than inventing a number. The M5 skill profile is a new account-scoped row and falls under the same question | The chosen values, or an explicit decision that each stays until manual removal | open |

The values and the schema the decisions refer to are in the [data inventory](data-inventory.md). The
numbers originated as provisional defaults in
[ADR-004](../decisions/ADR-004-identity-scope-versioning-errors.md) (D-09); [ADR-007](../decisions/ADR-007-data-inventory-and-retention.md)
now records them as approved policy after D-1 was answered.

## The rule until sign-off

**No real CVs or learner data until every line is checked.** D-1 and D-2 are answered; D-3 to D-7 are
not. D-4 (deletion) and D-5 (export) cannot be answered in full yet: local deletion and export exist
and are tested, but the deployed purge, backup expiry and a human-reviewed export do not. While any
row above is `open`, this build may hold only synthetic fixtures and the data a developer or reviewer
creates for a test. A real CV, a real job advert, real assessment answers or any other personal data
about a real person must not be uploaded, pasted or registered.

## Sign-off record

Two decisions have been taken; the record below covers exactly those decisions and claims nothing
more.

| Field | Value |
|---|---|
| Signed off by | Owner (abaza121) |
| Date | 2026-12-05 (D-1 and D-2) |
| Commit or tag the sign-off applies to | The commit that adds this record on `milestone-I0` |
| Decisions accepted, replaced or still open | **D-1 accepted** — journey content 90 days after last activity, telemetry 30 days, backups 14 days confirmed as approved policy. **D-2 answered** — provider terms reviewed; the live adapter now exists and synthetic live cases ran under the owner's ledger, so the reviewed position governs any real learner content. **D-3 to D-7 deferred by the owner on 2026-12-05**: they remain `open`, not answered, and the no-real-data rule below stays in force. D-4 and D-5 additionally depend on deployed purge, backup expiry and a reviewed export that do not exist yet |
| Evidence location | ADR-007 (status `accepted`) and this row; the no-real-data rule below stays in force |

A completed record here is the only thing that may be cited as a sign-off in
[backlog status](../backlog-status.md) or in ADR-007. A design note, a green test run or this
checklist itself is not a sign-off.

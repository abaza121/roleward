# Retention schedule and purge

Status: **the numbers are settled and the enforcement mostly is not.** Two of the three values have a
callable helper behind them at best, and none has a scheduler. This document states each value, where it
is stated, what exists today, and what a purge will and will not remove when B5.01 lands.

Read it with [the data inventory](../../../privacy/data-inventory.md), which names every stored
category, who can read it and what the deletion path does today. This document does not restate the
inventory and does not create a new retention value.

## 1. The schedule as it stands

| Family | Value | Where the value is stated | What enforces it today |
|---|---|---|---|
| Journey content | **90 days after the last activity** | ADR-007; the `/settings/data` page; the data inventory | **Nothing.** No purge job exists. |
| Telemetry files | **30 days** | ADR-007; the `/settings/data` page; the data inventory; `TELEMETRY_RETENTION_DAYS` in `backend/roleward/api/telemetry.py` | `LocalJsonlSink.purge_expired` deletes event files older than 30 days, but **no scheduler, startup action or command calls it**. |
| Backup files | **14 days** | ADR-007; the `/settings/data` page; the data inventory | **Nothing.** No schedule, no expiry and no `backup` command (B5.03). |

### 1.1 No environment setting carries these numbers

The three values are **not** `ROLEWARD_*` settings. `backend/roleward/api/settings.py` has no journey
content, telemetry retention or backup retention field: the 30-day value is a module constant in
`telemetry.py`, and the other two live in ADR-007 and in the learner-facing `/settings/data` page copy.
`tasks/todo.md` scopes the retention *settings* to **X5.07**, which is not in this tree, and the purge
that would apply them to **B5.01**. "The settings state it" therefore means the **`/settings/data`
page**, not a configuration variable an operator can change. Both wiring steps are pending B5.01
(X5.07 is not merged either).

### 1.2 Two sources disagree about the status of the numbers

This is recorded rather than resolved, because both statements exist in this tree and this pack may not
overwrite either:

| Source | What it says about the three values |
|---|---|
| [Data inventory](../../../privacy/data-inventory.md) | "Every retention number below is **provisional pending legal review**", and "none is an approved retention policy". |
| `/settings/data` page copy, and its tests | The three defaults "are provisional pending legal review and are not approved policy". |
| [Sign-off checklist](../../../privacy/sign-off-checklist.md) row D-1 | **Answered 2026-12-05**: the owner confirmed all three values and "promoted from provisional defaults to approved policy in ADR-007". |
| [ADR-007](../../../decisions/ADR-007-data-inventory-and-retention.md) status line, and the [decision index](../../../decisions/index.md) | Accepted; "confirms 90/30/14-day retention as approved policy". |
| ADR-007 decision item 5 | "Every value is provisional pending legal review. None is approved policy." |

**The numbers agree everywhere: 90, 30 and 14 days.** Only their *status* disagrees, and the ADR is
inconsistent with itself — its status line and the decision index say approved, its decision item 5 says
provisional. This pack therefore states the numbers as settled and says nothing about their legal status
either way. Reconciling the status label (and, if the values are approved, the page copy and the
inventory sentence that says otherwise) is an owner item at CP15; it is listed in
[limitations.md](limitations.md).

The pack's own position is narrower than either side: **the numbers are obligations and only one of
them is even partly implemented**, so a tester must not be told that data is deleted on a timer.

### 1.3 Three qualifications the table cannot carry

- **Approval does not create a job.** Whichever label applies, nothing in this tree deletes data on a
  timer, and the learner-facing page says so.
- **A value is a bound, not a guarantee.** "90 days after the last activity" means content older than
  the value *may* be purged; it does not mean the content is gone on day 91 in a build with no purge.
- **A file dated exactly at the boundary survives.** The telemetry helper keeps a file dated exactly 30
  days ago and deletes only anything older; the current tests assert that inclusive side.

## 2. Journey content: 90 days after the last activity

**What the value covers.** The journey-scoped families the deletion inventory already lists: the
authoritative `journey` record and its read-model row, records and their versions, journal events,
operation runs and checkpoints, replay keys, plan documents, notebooks, lessons, passages and their
FTS rows, projections, the spend ledger rows scoped to the journey, and — once the M5 goal layer is
merged — the journey's goal, target revisions and path/progress projections. "Last activity" is the
journey's own update time, which every committed operation bumps.

**What it does not cover.** The owner-scoped skill profile (it outlives one goal), the account and its
sessions, deletion receipts, owner-scoped public or catalogue sources with `journey_id` NULL, the
operational log stream, local telemetry files, and every backup copy.

**What exists today:** nothing. There is no purge job, no scheduled task and no `purge-retention`
command. `python -m roleward.dev --help` lists eleven commands and none of them deletes anything.

**What an operator does today:** deletes a journey through the product (journey or account deletion,
§5), or removes the whole file. There is no partial, age-based deletion by hand that is safer than
using the product's own deletion path.

## 3. Telemetry: 30 days

**What the value covers.** The files `events-YYYY-MM-DD.jsonl` under
`<ROLEWARD_STORAGE_PATH>/telemetry`, one per UTC day. The sink is off by default and creates no
directory until its first record, so a default deployment has nothing to expire.

**What exists.** `LocalJsonlSink.purge_expired(now)` deletes the files whose UTC day is **older than**
30 days, returns the deleted paths in name order, leaves a file dated exactly 30 days ago (the boundary
is inside the window), and ignores any file name this module did not write. It raises on a naive
instant rather than guessing a timezone.

```bash
# the helper exists; this is what a future command will call
cd backend
uv run python - <<'PY'
"""Apply the 30-day telemetry value by hand until B5.01 schedules it."""
from datetime import UTC, datetime
from pathlib import Path
import os
from roleward.api.telemetry import LocalJsonlSink

directory = Path(os.environ["ROLEWARD_STORAGE_PATH"]) / "telemetry"
removed = LocalJsonlSink(directory).purge_expired(datetime.now(UTC))
print("removed", len(removed), "file(s)")
PY
```

**What does not exist:** a scheduler, a startup action, a per-request trigger or a command. Nothing
calls `purge_expired`, so event files stay until an operator runs something like the block above or
deletes them.

**Run here:** the block above was executed against a temporary storage directory holding two synthetic
files dated 45 and 2 days old. It removed the 45-day file, kept the 2-day file, and printed the counts;
no real telemetry was touched. The exactly-30-days-ago boundary is asserted by
`backend/tests/security/test_telemetry.py`, not by that run.

**Boundary rule to keep when this is scheduled:** a file dated exactly `now - 30 days` stays. Moving the
boundary to `>=` would delete one day too many, and the current tests assert the inclusive side.

## 4. Backups: 14 days

**What the value covers.** Each `VACUUM INTO` copy an operator takes.

**What exists:** the manual command ([backup-drill.md](backup-drill.md)) and this value as policy.
There is no expiry, no schedule, no naming scheme enforced by code and no `backup` command —
**pending B5.03**.

**What an operator does today:** names each copy with its date, deletes copies older than 14 days by
hand, and records that the deletion happened. The manual step is the obligation; a copy that sits in a
folder for a month is a breach the build does not detect.

**Known trap:** a copy is not encrypted and holds the whole database, so an old backup can outlive a
deleted account. Account deletion does not reach a copy taken before the deletion. That is why
"restore, then delete again" is the only way to honour a deletion request against a backup, and why
copies should be short-lived and few.

## 5. What a purge does and does not remove

This section describes the purge's **intended** behaviour as B5.01 is scoped. It is a specification for
a job that is not merged; nothing in this section is behaviour today.

### It will remove

- Journey content past the value: the same families a journey deletion removes, in one per-journey
  transaction, in the order `JOURNEY_DELETION_TABLES` fixes.
- Telemetry event files older than the value.
- Backup files older than the value, once B5.03 gives them a location the command knows.

### It will not remove

| Left behind | Why | Consequence |
|---|---|---|
| **Provider-side copies** | The provider received a request body in live mode. Nothing in this build can delete it. | Owner-gated; D-3 stays open. |
| **Backup copies taken before a deletion** | A copy is a byte image; the purge has no way to rewrite it. | Expiry (14 days) is the only bound, and it is not implemented. |
| The **account**, its sessions and the **owner-scoped skill profile** | Account-scoped, not journey-scoped | Removed only by account deletion or a later account-level decision (D-7 open). |
| **Deletion receipts** | They prove a deletion happened and are retained past the content | Removed by a later account deletion. |
| Owner-scoped or public **sources with `journey_id` NULL** | Shared catalogue, not one learner's content | Stay byte-identical by design. |
| The **operational log stream** | A log sink outside the database; D-9 sets no value | Untouched. D-7 open. |
| The **input audit log** | Same reason | Untouched. |
| **Telemetry written after the purge ran** | It is new data | Expires on the next run. |
| Any file whose **name the module did not write** | Refused rather than guessed at or deleted | An operator must look at it by hand. |

### The rule the purge must obey

Per-journey transaction, idempotent, dry-run first, no private payload in the log, and a failed purge
writes nothing for that journey. A purge that reports success has removed rows, not queued a deletion.

## 6. The two gaps that stay owner-gated

**Provider-side purge is not implemented.** In live mode the configured provider receives the request
body: the job advert, the CV text, the learner's turn or answer. No code in this build calls a provider
deletion interface, and no provider retention is assumed. Whether that is acceptable — and under which
terms — is the owner's decision (D-3, [sign-off checklist](../../../privacy/sign-off-checklist.md)),
and it is not something this pack can close. Until it is answered, only synthetic content is sent to a
live provider, and fixture mode (the default) sends nothing.

**Backup expiry is not implemented.** B5.03 adds the backup command; the 14-day expiry that closes the
loop is recorded there and stays owner-gated until it exists. A deleted account can therefore survive
in a backup copy taken before the deletion, and the only current control is the operator's manual
deletion.

## 7. The pre-beta position, stated plainly

1. The three values are 90 / 30 / 14 days, and the tree's sources disagree only about whether they are
   labelled provisional or approved (§1.2).
2. One of them (30 days) has a helper and no caller. The other two have nothing.
3. Nothing in this build deletes data on a timer.
4. A learner's deletion request is honoured by the product for the live database and by the operator,
   manually, for backups and telemetry files.
5. Provider-side deletion is not implemented and is owner-gated.

A tester must be told points 2–5 in those words. Anything shorter is a claim the build cannot support.

## 8. Status table

| Item | Status | Card or evidence |
|---|---|---|
| Journey content 90 days, stated | pass | ADR-007; data inventory; `/settings/data` |
| Journey content purge job | **pending B5.01** | No command exists |
| Telemetry 30 days, helper | partial | `LocalJsonlSink.purge_expired`; no caller |
| Telemetry purge scheduling | **pending B5.01** | Nothing schedules it |
| Backup 14 days, stated | pass | ADR-007; data inventory; `/settings/data` |
| Backup expiry, implemented | **pending B5.03** | No schedule, no command |
| The three values in validated settings | **pending B5.01** (with the settings block in X5.07) | No `ROLEWARD_*` setting carries them |
| Provider-side purge | **pending B5.01** (owner-gated) | Not implemented; D-3 open |
| Retention status label reconciled across ADR-007, the inventory and the page | **pending CP15 (owner)** | §1.2; [limitations.md](limitations.md) |
| Deletion path for journey and account | pass | I4.07 / I4.09, recorded in the inventory |
| Disclosed to the learner | pass | `/settings/data`, with tests that fail if the "no purge job" sentence disappears |

# CP15 — Beta operations pack

Status: written from the current tree on branch `i5-e`, at the merged B5.08 head. This is an
operations pack, not evidence that an operation was performed. Every command recorded here is marked
with what was actually run and what was not; the sections that depend on retention and backup mark
each item `pending B5.01` or `pending B5.03` instead of waiting for them.

## What this pack covers

The pack is the operation and disclosure set a private beta needs before a tester is invited (B5.09;
plan §2; D-35):

| Section | Answers |
|---|---|
| [operations.md](operations.md) | How to start, check, migrate, back up, restore and stop the local production shape; how to roll back an application or schema change; who owns each incident step and what is logged; how a tester's feedback travels and how it is recorded; the analytics stance |
| [retention.md](retention.md) | The 90/30/14-day schedule as the tree states it (the learner disclosure page and ADR-007, not a `ROLEWARD_*` setting), what a purge does and does not remove, and the provider-side and backup-expiry gaps |
| [backup-drill.md](backup-drill.md) | How a backup is taken today, how a restore is proved, the integrity check, the migration check and the row count |
| [limitations.md](limitations.md) | Every open limitation with its consequence, so nobody reads this pack as a promise of a hosted, certified or general-purpose service |

The data categories, retention statements and deletion path are in
[the data inventory](../../../privacy/data-inventory.md) and are not restated as policy here.

## Status table

`pass` means the step exists in this tree and was exercised in this milestone or a recorded earlier
one. `partial` means part of it exists and a named gap remains. `pending` names the card that must
land first.

| Item | Status | Evidence or card |
|---|---|---|
| Start, health check, migrate and stop the local shape | pass | Process shape run here; `deploy/README.md`; [operations.md](operations.md) |
| Container shape (compose resolves, both images build, api and web healthy) | pass | [operations.md](operations.md) §1c; container run recorded in [the CP14 deploy receipt](../cp14/deploy-image.md) |
| Manual backup (`VACUUM INTO`) | partial | Command and checks exercised on an empty schema; no schedule and no expiry; [backup-drill.md](backup-drill.md) |
| Backup command as a product surface | pending B5.03 | Not merged; no `backup` command exists |
| Restore proved on a copy | partial | Manual path only (`alembic upgrade head`, `PRAGMA integrity_check`); [backup-drill.md](backup-drill.md) |
| Retention purge job (90-day journey content) | pending B5.01 | No purge job exists; [retention.md](retention.md) |
| Telemetry 30-day helper | partial | `purge_expired` exists, no scheduler calls it; [retention.md](retention.md) |
| Backup expiry (14 days) | pending B5.03 | Nothing enforces it |
| The three retention values in validated settings | pass | X5.07 merged: `retention_journey_days`, `retention_telemetry_days`, `retention_backup_days`; the purge job itself is B5.01 |
| Application rollback | pass | Documented procedure; [operations.md](operations.md) §7a |
| Schema rollback | partial | Forward-only rule with restore as the recovery; one `downgrade -1` exercised on a scratch database |
| Incident response ownership | partial | Single-operator roles, no on-call rotation; [operations.md](operations.md) §8 |
| Tester feedback loop | partial | Operator-recorded in their own tracker, no ticket system or in-product control; [operations.md](operations.md) §9 |
| Analytics plan (local sink, allowlisted fields) | pass | `backend/roleward/api/telemetry.py`; [operations.md](operations.md) §10 |
| M5 domain telemetry events | pending X5.07 | Not in this tree |
| Provider-side purge | pending B5.01 (owner-gated) | Not implemented; [retention.md](retention.md) §6 |
| Retention status label reconciled across ADR-007, the inventory and the page | pending CP15 (owner) | [retention.md](retention.md) §1.2 |
| Cloud hosting, TLS, domain | pending CP15 (owner) | [limitations.md](limitations.md) L1 |
| Managed database, multi-worker | pending CP15 (owner) | [limitations.md](limitations.md) L2–L3 |
| Live journey completing end to end | partial | Stopped at candidate analysis with `INVALID_MODEL_OUTPUT`; [limitations.md](limitations.md) L23 |

## Reading order for a reviewer

1. [operations.md](operations.md) — follow it top to bottom; it needs no other document.
2. [retention.md](retention.md) — what expires, what does not and what is owner-gated.
3. [backup-drill.md](backup-drill.md) — the drill as it can be run today.
4. [limitations.md](limitations.md) — the consequences before any tester is invited.

## What this pack does not claim

- It does not claim a cloud deployment, a TLS certificate, a domain, a managed database or more than
  one worker process exists. The tree is a local production shape.
- It does not claim a purge job, a backup schedule, backup expiry or provider-side deletion exists.
- It does not claim a container served a request **in this pack**: B5.09 built none. The orchestrator's
  later container check (both images built, `migrate` exited 0, `api` and `web` healthy, `/healthz`,
  the served shell and the same-origin `/api/` forward) is recorded in
  [the CP14 deploy receipt](../cp14/deploy-image.md); read that for the container evidence, not this
  pack.
- It does not claim a live journey completes. The last live run stopped at the candidate analysis with
  `INVALID_MODEL_OUTPUT` ([the CP14 live journey](../cp14/live-journey.md)).
- It does not claim certification, assessment validity outside the frozen rubric, or any hiring
  probability.
- It records no secret, key, token, real person, employer or URL.

## Format

The checkpoint-pack format follows [CP13](../../i2/cp13/README.md): an index that states status
honestly, one document per concern, explicit links, and a limitations section that a reader cannot
mistake for moderation.

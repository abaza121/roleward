# Backup and restore drill

Status: **manual path only.** A `backup` command with a restore drill, an integrity check, a migration
check and a row count is **pending B5.03** and does not exist in this tree. What does exist is the one
documented backup — a `VACUUM INTO` copy — and a manual procedure that proves the copy with three
checks. This document records that manual drill and what this card actually ran.

Read it with [operations.md](operations.md) §4–§7 for the surrounding runbook and
[retention.md](retention.md) §4 for the 14-day value that is not enforced.

## 1. Taking a backup

The database is one SQLite file, so a backup is one copy. `VACUUM INTO` writes a consistent, compacted
snapshot of the source file into a new file; it does not modify the source and it fails rather than
writing a partial file if the target exists.

**Quiesce first.** Stop the API process ([operations.md](operations.md) §6) so no writer is
mid-transaction. `VACUUM INTO` produces a consistent snapshot, but a copy taken while an operator is
unclear about writes in flight is a copy of an unknown moment.

From `<backend>`, with `ROLEWARD_DB_PATH` set as the operator configured it:

```bash
cd backend
uv run python - <<'PY'
"""Take the one documented backup: VACUUM INTO a dated copy of the configured database."""
import os, pathlib, sqlite3
from datetime import UTC, datetime

source = pathlib.Path(os.environ["ROLEWARD_DB_PATH"])
stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
target = source.with_name(f"{source.stem}-backup-{stamp}.sqlite3")
if target.exists():
    raise SystemExit(f"{target.name} already exists; refusing to overwrite a backup")

connection = sqlite3.connect(source)
connection.execute("VACUUM INTO ?", (str(target),))
connection.close()
print("wrote", target.name, target.stat().st_size, "bytes")
PY
```

The date stamp in the name is what makes the 14-day value checkable by hand. Nothing enforces it.

Container shape: the file lives on the `roleward-data` volume at `/app/data`, so take the copy inside
the container and then copy it out, for example
`docker compose -f deploy/compose.yaml exec -T api python -c "<the block above>"` followed by
`docker compose -f deploy/compose.yaml cp api:/app/data/<name> <destination>`. `docker compose cp` is
not exercised by this card.

## 2. The restore drill

A backup is not proved by its size. The drill takes a copy, restores it into a **separate path**, and
checks four things: integrity, migration head, table count and row counts. The live file is never the
target of the drill.

| # | Check | Command | Passing result |
|---|---|---|---|
| 1 | Integrity | `PRAGMA integrity_check` on the copy | the single row `ok` |
| 2 | Foreign keys | `PRAGMA foreign_key_check` on the copy | zero rows |
| 3 | Migration head | `alembic upgrade head` against the copy, then read `alembic_version` | exit 0; head equals the tree's head |
| 4 | Row count | `SELECT count(*)` per table, reported side by side with the source | equal counts |

```bash
cd backend
uv run python - <<'PY'
"""Prove a copy: integrity, foreign keys, migration head, table count and per-table rows."""
import os, pathlib, sqlite3

source = pathlib.Path(os.environ["ROLEWARD_DB_PATH"])
copy = pathlib.Path(os.environ["DRILL_COPY"])

def snapshot(path: pathlib.Path) -> tuple[str, int, dict[str, int]]:
    """Read one database's integrity result, head and per-table row counts."""
    connection = sqlite3.connect(path)
    integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
    head = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    tables = [
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    counts = {name: connection.execute(f"SELECT count(*) FROM {name}").fetchone()[0] for name in tables}
    connection.close()
    return integrity, len(tables), counts

left_integrity, left_tables, left_counts = snapshot(source)
right_integrity, right_tables, right_counts = snapshot(copy)
print("source integrity:", left_integrity, "| tables:", left_tables)
print("copy   integrity:", right_integrity, "| tables:", right_tables)
print("integrity matches:", left_integrity == right_integrity)
print("table counts match:", left_tables == right_tables)
print("row counts match:", left_counts == right_counts)
print("nonzero rows:", {name: count for name, count in right_counts.items() if count})
PY
```

Then bring the copy to head, which is the migration check:

```bash
ROLEWARD_DB_PATH="$DRILL_COPY" uv run alembic upgrade head
```

A copy at the tree's head applies no revision and exits 0. A copy older than the head applies the
missing revisions; that is the point of the check — a backup that cannot be migrated forward is a
backup you cannot rely on. After the upgrade, `PRAGMA integrity_check` must still return `ok`.

**Do not point the application at the drill copy.** Prove it, record the result, then delete it or keep
it as a backup. A trial restore that becomes a second live server is how two diverging databases appear.

## 3. What this card actually ran

Everything below ran on this machine against **freshly migrated, empty** temporary databases. No
learner data, no copy of the shared database and no live restore were involved, and none is claimed.

| Step | Command | Result |
|---|---|---|
| Migrate a scratch database | `alembic upgrade head` | exit 0; revisions `0001`–`0005` applied |
| Take the copy | `VACUUM INTO` into a sibling file | copy written, 286,720 bytes |
| Integrity | `PRAGMA integrity_check` on the copy | `ok` |
| Foreign keys | `PRAGMA foreign_key_check` on the copy | 0 rows |
| Migration head | `SELECT version_num FROM alembic_version` | `0005` |
| Table count | `sqlite_master` minus SQLite's own tables | 25 application tables |
| Row counts | `count(*)` per table | only `alembic_version` (1) and the two FTS shadow tables carried rows; every learner-facing table was empty, as expected for a fresh schema |
| Source-versus-copy comparison | the §2 block, run over the source and the copy | integrity, head, table count (25) and every per-table row count were equal |
| Migration check on the copy | `alembic upgrade head` against the copy | exit 0, no revision applied, head still `0005` |
| Integrity after the migration check | `PRAGMA integrity_check` on the copy | `ok` |
| Schema rollback of one revision | `alembic downgrade -1` from `0005` on a **different** scratch database | exit 0; head became `0004`; integrity `ok` |
| Backup command | — | **does not exist (pending B5.03)**; nothing was invoked |

So: the copy mechanics, the four checks and a one-revision downgrade were exercised. What was **not**
exercised: a restore over a populated database, a restore under load, an automated schedule, or a
rehearsal of the whole runbook from a cold machine.

## 4. What a good copy looks like

| Fact | Expected on this build | Why it matters |
|---|---|---|
| `integrity_check` | `ok` | Any other value means the copy is unusable; do not attempt a repair on the only copy |
| `foreign_key_check` | no rows | Confirms no orphaned derived rows survived the copy |
| Head | `0005` (the tree's head) | A copy behind the head must be migrated before use; a copy ahead of it came from a different build |
| Application tables | 25 | A materially different count means a different schema, not a copy of this database |
| Row counts | equal to the source at the moment of the copy | A backup with fewer rows than the source is a copy of a moment you did not intend |

## 5. Known limits of this drill

- **No command.** `uv run python -m roleward.dev --help` lists eleven commands and none is a backup, a
  restore or a drill. Every step above is a hand-written block an operator pastes. **Pending B5.03.**
- **No schedule and no expiry.** Nothing takes a copy on a timer and nothing deletes one after 14 days.
  See [retention.md](retention.md) §4.
- **The copy is unencrypted and complete.** It holds accounts, sessions, journeys, private uploads and
  the spend ledger. A backup file is exactly as sensitive as the live database, and a copy taken before
  an account deletion outlives that deletion.
- **WAL companions are not "in" the copy.** `VACUUM INTO` reads a consistent view of the database,
  including committed WAL content, so the copy needs no `-wal`/`-shm` file. When restoring by file
  copy rather than by `VACUUM INTO`, move any stale companions aside first
  ([operations.md](operations.md) §5).
- **A copy proves the file, not the application.** Nothing in this drill starts the application against
  the copy. `/healthz` proves a process, not data. If you want that extra assurance, start the
  application against the copy on a free port and read one route, then stop it — and say so, because
  this card did not.
- **The empty-database drill is weaker than a populated one.** The four checks above were proved on an
  empty schema. A drill on a database holding a journey proves every family's counts, and that has not
  been run.

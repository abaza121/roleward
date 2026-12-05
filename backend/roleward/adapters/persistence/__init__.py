"""Storage adapters behind the engine's store port.

`sqlite/` holds the SQLAlchemy 2.1 Core engine with its connection pragmas, the table metadata
Alembic diffs against and the Alembic baseline, so the schema exists as revision `0001_init`. It
also holds the scope-filtered record store: `sqlite/store.py` implements the engine's `RecordStore`
port, encodes payloads canonically, hashes them and owns the one `BEGIN IMMEDIATE` write
transaction. The event journal (C3) and the idempotent commit (C4) extend the same adapter rather
than opening a second write path.
"""

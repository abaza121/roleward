"""SQLite storage adapter package.

The package holds the engine factory with its connection pragmas (`engine.py`), the Core table
metadata Alembic diffs against (`metadata.py`) and the scope-filtered record store with its single
write transaction (`store.py`). Importing any of them opens no connection, creates no file and
applies no migration: a migration is a developer command, never an application import.
"""

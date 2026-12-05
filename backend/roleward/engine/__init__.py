"""Transport-free intelligence engine.

Code here may import the standard library, pydantic and other engine modules only; it must never
import FastAPI, SQLite drivers, HTTP clients or `roleward.adapters`/`roleward.api`. The import
boundary is machine-enforced from B5 onwards. No engine behaviour exists yet.
"""

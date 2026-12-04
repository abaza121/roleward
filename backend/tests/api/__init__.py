"""API-layer tests live in a package so their module names stay unambiguous.

`tests/api/test_envelope.py` and `tests/contract/test_envelope.py` describe different things. Under
pytest's default `prepend` import mode, two same-named test modules outside a package collide
(`import file mismatch`) before collection finishes, so this marker — and nothing else — keeps the
API modules importable as `api.test_*`. It contains no fixtures and no test code.
"""

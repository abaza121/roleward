"""FastAPI transport.

The API is the composition root: it may import application services and adapters, and it must not
be imported by the engine. F1 adds the application, settings, middleware, error mapping and routes.
No HTTP route exists yet.
"""

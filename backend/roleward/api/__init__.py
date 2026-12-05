"""FastAPI transport.

The API is the composition root: it may import application services and adapters, and it must
not be imported by the engine. `create_app` builds the application from validated `Settings`;
the settings, middleware and error mapping live in their own modules so a test can address one
rule at a time. No database connection is opened by this package at import time.
"""

from roleward.api.app import create_app
from roleward.api.settings import LlmMode, Settings, SettingsError, load_settings

__all__ = [
    "LlmMode",
    "Settings",
    "SettingsError",
    "create_app",
    "load_settings",
]

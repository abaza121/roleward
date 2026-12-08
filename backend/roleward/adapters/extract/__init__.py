"""Safe public-content extraction adapters.

`roleward.adapters.extract.html.SafeHtmlExtractor` is the bounded `httpx` and BeautifulSoup
implementation of the `ContentExtractor` port. The package holds adapters only; the policy those
adapters apply lives in `roleward.engine.ports.extract`.
"""

from __future__ import annotations

from .html import (
    DEFAULT_HOST_RIGHTS,
    PROFILE_SELECTORS,
    AddressResolver,
    HostRights,
    SafeHtmlExtractor,
    SelectorProfile,
)

__all__ = [
    "DEFAULT_HOST_RIGHTS",
    "PROFILE_SELECTORS",
    "AddressResolver",
    "HostRights",
    "SafeHtmlExtractor",
    "SelectorProfile",
]

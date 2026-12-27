import os
import re

API_URL_ENV_VAR = "PERTURVIA_API_URL"
DEFAULT_API_URL = "http://localhost:8000"
API_KEY_ENV_VAR = "PERTURVIA_API_KEY"

_API_KEY = re.compile(r"pvk_[A-Za-z0-9_-]+")


def resolve_api_url(api_url: str | None = None) -> str:
    """Return the API URL from the argument, then the environment, then the default."""
    url = api_url or os.getenv(API_URL_ENV_VAR, "").strip() or DEFAULT_API_URL
    return url.rstrip("/")


def resolve_api_key(api_key: str | None = None) -> str | None:
    """Return the API key from the argument, then the environment, or None.

    A malformed key counts as no key: httpx can repeat a header it rejects in its
    error message, which would put the key in the logs.
    """
    key = (api_key or os.getenv(API_KEY_ENV_VAR, "")).strip()
    return key if _API_KEY.fullmatch(key) else None

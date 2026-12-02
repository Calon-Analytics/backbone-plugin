"""Which Backbone addresses the sign-in commands talk to.

The API base is https, or plain http only to this machine (local development). The
stored token is keyed by the API's origin, so a dev and a production sign-in never
collide and a token is only ever sent back to the origin it was issued by.
"""
import os
import urllib.parse
from typing import Optional

DEFAULT_URL = "https://backbone-backend-508a.onrender.com"
#: The only hosts plain http may name (local development).
DEV_HTTP_HOSTS = ("127.0.0.1", "localhost")
#: The production web app. It is the default only for the production API (DEFAULT_URL): its
#: build calls that API, so a code it issues can only be exchanged there.
DEFAULT_WEB_URL = "https://app.databackbone.io"
WEB_URL_ENV = "BACKBONE_WEB_URL"
API_URL_ENV = "BACKBONE_URL"
#: Claude Code gives a headersHelper the URL of the MCP server the header is for.
MCP_SERVER_URL_ENV = "CLAUDE_CODE_MCP_SERVER_URL"


def _checked_parts(url: str) -> Optional[urllib.parse.SplitResult]:
    """The URL's parts when it is https (or http to this machine) with no user info."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
        host = (parts.hostname or "").lower()
        parts.port  # noqa: B018 - raises on a malformed port
    except ValueError:
        return None
    if not host or "@" in parts.netloc or parts.query or parts.fragment:
        return None
    if parts.scheme == "https" or (parts.scheme == "http" and host in DEV_HTTP_HOSTS):
        return parts
    return None


def origin(url: str) -> Optional[str]:
    """``scheme://host[:port]``, lower-cased, or None when the URL is refused."""
    parts = _checked_parts(url)
    if parts is None:
        return None
    host = (parts.hostname or "").lower()
    port = f":{parts.port}" if parts.port is not None else ""
    return f"{parts.scheme}://{host}{port}"


def web_base(url: str) -> Optional[str]:
    """The web app's address (an origin plus an optional path prefix), or None."""
    parts = _checked_parts(url)
    if parts is None:
        return None
    return f"{origin(url)}{parts.path.rstrip('/')}"


def api_url(flag: Optional[str]) -> str:
    """The API address the user chose: ``--url``, then BACKBONE_URL, then the default."""
    return flag or os.environ.get(API_URL_ENV) or DEFAULT_URL


def web_url(flag: Optional[str], api_origin: Optional[str]) -> Optional[str]:
    """``--web-url``, then BACKBONE_WEB_URL, then the production web app when the API is
    the production default; None for any other API (dev, local), which must name its own."""
    chosen = flag or os.environ.get(WEB_URL_ENV)
    if chosen:
        return chosen
    return DEFAULT_WEB_URL if api_origin == origin(DEFAULT_URL) else None

"""`backbone login`, `backbone logout` and `backbone auth header` (BB-1391 E).

`auth header` is the plugin's MCP ``headersHelper``: it prints one JSON object with the
Authorization header and nothing else, makes no network call, and with no token exits 1
with a message on stderr only.
"""
import argparse
import json
import os
import sys
from typing import Optional

from backbone_cli import credstore, login, urls

NOT_SIGNED_IN = "Not signed in: run backbone login"
BAD_API_URL = ("error: the Backbone URL must use https (plain http only for 127.0.0.1 or "
               "localhost) and carry no user name or password")
NO_WEB_URL = ("error: this Backbone URL is not the production one, so set BACKBONE_WEB_URL "
              "(or --web-url) to the web app that calls it")
BAD_WEB_URL = ("error: the web app URL must use https (plain http only for 127.0.0.1 or "
               "localhost) and carry no user name, password or query")


def _api_origin(flag: Optional[str]) -> Optional[str]:
    return urls.origin(urls.api_url(flag))


def run_login_command(ns: argparse.Namespace) -> int:
    api_origin = _api_origin(ns.url)
    if api_origin is None:
        print(BAD_API_URL, file=sys.stderr)
        return 2
    raw_web = urls.web_url(ns.web_url, api_origin)
    if raw_web is None:
        print(NO_WEB_URL, file=sys.stderr)
        return 2
    web = urls.web_base(raw_web)
    if web is None:
        print(BAD_WEB_URL, file=sys.stderr)
        return 2
    return login.run_login(api_origin, web)


def run_logout_command(ns: argparse.Namespace) -> int:
    api_origin = _api_origin(ns.url)
    if api_origin is None:
        print(BAD_API_URL, file=sys.stderr)
        return 2
    if credstore.delete_token(api_origin):
        print(f"Signed out of {api_origin}: the stored token is removed from this machine.")
    else:
        print(f"Not signed in to {api_origin}: nothing to remove.")
    if credstore.env_token():
        print("BACKBONE_TOKEN is still set in this shell and is used instead.")
    return 0


def _header_origin(flag: Optional[str]) -> Optional[str]:
    """The origin of the server the header goes to.

    Claude Code names it in CLAUDE_CODE_MCP_SERVER_URL; that wins, so a token stored for
    one Backbone is never sent to another. Otherwise ``--url`` / BACKBONE_URL / default.
    """
    server = os.environ.get(urls.MCP_SERVER_URL_ENV)
    return urls.origin(server) if server else _api_origin(flag)


NO_SERVER_URL = (
    "Claude Code did not name the Backbone server; no sign-in is sent. "
    "Update Claude Code, then reconnect with /mcp."
)


def run_auth_header_command(ns: argparse.Namespace) -> int:
    # As the plugin's headersHelper (--mcp) the header goes only to the server Claude
    # Code names: with no CLAUDE_CODE_MCP_SERVER_URL there is no fallback to --url,
    # BACKBONE_URL or the default, so a mis-pointed plugin is never sent the stored
    # production sign-in (BB-1391 F security check, CWE-522).
    if getattr(ns, "mcp", False) and not os.environ.get(urls.MCP_SERVER_URL_ENV):
        print(NO_SERVER_URL, file=sys.stderr)
        return 1
    # The server is checked before any token is chosen: a server URL that is not an
    # https (or loopback) origin gets no header at all, BACKBONE_TOKEN included
    # (BB-1391 E security check).
    api_origin = _header_origin(ns.url)
    if api_origin is None:
        print(BAD_API_URL, file=sys.stderr)
        return 1
    token = credstore.env_token()
    if token is None:
        token = credstore.get_token(api_origin)
    if not token:
        print(NOT_SIGNED_IN, file=sys.stderr)
        return 1
    if not login.TOKEN_RE.fullmatch(token):  # one printable line, or no header at all
        print(f"The token is not usable. {NOT_SIGNED_IN}", file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps({"Authorization": f"Bearer {token}"}) + "\n")
    return 0

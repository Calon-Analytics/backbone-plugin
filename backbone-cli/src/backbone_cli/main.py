"""The `backbone` command line.

`connect` posts a Snowflake key to Backbone without showing it to an agent: it prints
only `connected` or the error. `login`, `logout` and `auth header` sign the command line
in through the browser and keep the token in the OS credential store (account.py).
Nothing here prints a key, passphrase, login code or token.
"""
import argparse
import getpass
import os
import re
import sys
import urllib.parse
from typing import Optional

from backbone_cli import account, credstore, transport, urls
from backbone_cli.keyfile import KeyFileError, is_encrypted, read_key_file
from backbone_cli.safetext import clean as _clean
from backbone_cli.safetext import scrub as _scrub

DEFAULT_URL = urls.DEFAULT_URL
TIMEOUT_SECONDS = 30
MAX_REPLY_BYTES = 1024 * 1024
LOOPBACK = transport.LOOPBACK
BUILTIN_HOST = urllib.parse.urlsplit(DEFAULT_URL).hostname
NO_TOKEN = ("error: not signed in: run backbone login (or set BACKBONE_TOKEN to a "
            "Backbone token)")
TENANT_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{2,49}")


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # argparse messages can echo values
        sys.stderr.write("error: invalid arguments (see `backbone --help`)\n")
        raise SystemExit(2)


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="backbone")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    c = sub.add_parser("connect", help="connect a Snowflake service user")
    for flag in ("tenant", "key", "account", "user", "warehouse", "role",
                 "database", "dev-database"):
        c.add_argument(f"--{flag}", required=True)
    c.add_argument("--url", default=None)
    c.add_argument("--allow-host", default=None)
    li = sub.add_parser("login", help="sign the command line in through the browser")
    li.add_argument("--url", default=None, help="Backbone API address")
    li.add_argument("--web-url", default=None, help="Backbone web app address")
    lo = sub.add_parser("logout", help="remove the stored sign-in from this machine")
    lo.add_argument("--url", default=None)
    au = sub.add_parser("auth", help="credentials for other tools")
    au_sub = au.add_subparsers(dest="auth_command", required=True, parser_class=_Parser)
    hd = au_sub.add_parser("header", help="print the Authorization header as JSON")
    hd.add_argument("--url", default=None)
    hd.add_argument(
        "--mcp",
        action="store_true",
        help="as Claude Code's headersHelper: use only the server Claude Code names",
    )
    return parser


def post_connect(url: str, token: str, tenant: str, body: dict) -> tuple:
    """POST the connect request. Returns (status, parsed JSON dict). No redirects."""
    endpoint = f"{url.rstrip('/')}/api/config/{urllib.parse.quote(tenant, safe='')}"
    endpoint += "/snowflake/connect"
    return transport.post_json(endpoint, body, TIMEOUT_SECONDS, MAX_REPLY_BYTES, token)


def _say(stream, secrets: list, *parts: object) -> None:
    """The only place server-supplied text is printed."""
    print(" ".join(_clean(p, secrets) for p in parts if p != ""), file=stream)


def _destination(url: str, allow_host: Optional[str]) -> Optional[str]:
    """Return a host to announce, "" if no announcement is needed, None if refused."""
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or "").lower()
        parts.port  # noqa: B018 - raises on a malformed port
    except ValueError:
        return None
    if "@" in parts.netloc or not host:
        return None
    if parts.scheme == "http" and host in LOOPBACK:
        return ""
    if parts.scheme != "https":
        return None
    if host == BUILTIN_HOST:
        return ""
    return host if allow_host and host == allow_host.lower() else None


def _passphrase(pem: str) -> Optional[str]:
    if not is_encrypted(pem):
        return None
    phrase = os.environ.get("BACKBONE_KEY_PASSPHRASE")
    if phrase:
        return phrase
    if not sys.stdin.isatty():
        raise KeyFileError(
            "this key is encrypted: run the command in your own terminal to be "
            "asked for the passphrase, or set BACKBONE_KEY_PASSPHRASE"
        )
    return getpass.getpass("Key passphrase: ") or None


def _detail_text(detail: object) -> list:
    if isinstance(detail, str):
        return [detail]
    if isinstance(detail, dict):
        codes = detail.get("codes")
        joined = ", ".join(str(c) for c in codes[:20]) if isinstance(codes, list) else ""
        message = detail.get("message")
        return [message if isinstance(message, str) else "", joined]
    return []


def _loc_names(detail: list) -> str:
    fields = []
    for item in detail[:20]:
        loc = item.get("loc", []) if isinstance(item, dict) else []
        fields.append(".".join(str(p) for p in loc[:6]))
    return ", ".join(fields)


def _report(status: int, reply: dict, secrets: list) -> int:
    if status == 200 and reply.get("status") == "connected":
        print("connected")
        if reply.get("warning_message"):
            _say(sys.stdout, secrets, "server warning:", reply["warning_message"])
        return 0
    detail = reply.get("detail")
    if isinstance(detail, list):
        _say(sys.stderr, secrets, "invalid request, check:", _loc_names(detail))
    elif status == 200:
        _say(sys.stderr, secrets, f"{_clean(reply.get('status', 'failed'), secrets)}:",
             reply.get("message", ""))
    else:
        _say(sys.stderr, secrets, f"error: HTTP {status}", *_detail_text(detail))
    return 1


def _connect(ns: argparse.Namespace) -> int:
    if not TENANT_RE.fullmatch(ns.tenant):
        print("error: --tenant is not a valid tenant id", file=sys.stderr)
        return 2
    url = urls.api_url(ns.url)
    announce = _destination(url, ns.allow_host)
    if announce is None:
        print("error: the URL must be the Backbone host over https (or localhost); "
              "another host needs --allow-host HOST and no user:password in the URL",
              file=sys.stderr)
        return 2
    token = _connect_token(url)
    if not token:
        print(NO_TOKEN, file=sys.stderr)
        return 2
    try:
        pem = read_key_file(ns.key)
        phrase = _passphrase(pem)
    except KeyFileError as exc:
        print(_scrub(f"error: {exc}", [token], labels=False), file=sys.stderr)
        return 2
    body = {
        "account_url": ns.account, "database": ns.database, "warehouse": ns.warehouse,
        "role": ns.role, "private_key_pem": pem, "private_key_passphrase": phrase,
        "service_user_name": ns.user, "dev_database": ns.dev_database,
        "dev_role": ns.role,
    }
    if announce:
        print(f"sending to {announce}")
    status, reply = post_connect(url, token, ns.tenant, body)
    return _report(status, reply, [token, phrase, pem, *pem.strip().split("\n")])


def _connect_token(url: str) -> Optional[str]:
    """BACKBONE_TOKEN, else the sign-in stored for this URL's origin."""
    token = credstore.env_token()
    if token:
        return token
    api_origin = urls.origin(url)
    return credstore.get_token(api_origin) if api_origin else None


_COMMANDS = {
    "connect": _connect,
    "login": account.run_login_command,
    "logout": account.run_logout_command,
    "auth": account.run_auth_header_command,
}


def main(argv: Optional[list] = None) -> int:
    ns = _build_parser().parse_args(argv)
    try:
        return _COMMANDS[ns.command](ns)
    except credstore.CredentialStoreUnavailable as exc:  # fixed text, never store output
        print(str(exc), file=sys.stderr)
        return 1
    except (Exception, KeyboardInterrupt) as exc:  # never a traceback: it could carry data
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

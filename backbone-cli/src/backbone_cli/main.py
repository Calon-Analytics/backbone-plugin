"""The `backbone` command line.

`connect` posts a Snowflake key to Backbone without showing it to an agent: it prints
only `connected` or the error. It first asks whether Backbone takes a key for the tenant,
and sends none unless the answer is yes (BB-1805: a tenant whose dbt runs in its own
repository keeps its key on its own side). `connect --local` keeps a read-only login on this
computer instead and calls Backbone for nothing (local_connect.py, BB-1804). `login`,
`logout` and `auth header` sign the command line in through the browser and keep the token
in the OS credential store (account.py).
`check` reaches /health with no token, to test HTTPS against the OS trust store (BB-1832).
Nothing here prints a key, passphrase, login code or token.
"""
import argparse
import getpass
import os
import sys
import urllib.error
import urllib.parse
from typing import Callable, Optional

from backbone_cli import account, credstore, transport, urls
from backbone_cli.keyfile import KeyFileError, is_encrypted, read_key_file
from backbone_cli.safetext import clean as _clean
from backbone_cli.safetext import scrub as _scrub
from backbone_cli.warehouse import origin
from backbone_cli.warehouse.names import TENANT_RE

DEFAULT_URL = urls.DEFAULT_URL
TIMEOUT_SECONDS = 30
MAX_REPLY_BYTES = 1024 * 1024
LOOPBACK = transport.LOOPBACK
BUILTIN_HOST = urllib.parse.urlsplit(DEFAULT_URL).hostname
NO_TOKEN = ("error: not signed in: run backbone login (or set BACKBONE_TOKEN to a "
            "Backbone token)")
UNREACHABLE = "error: could not reach Backbone; check your connection, then try again."
CERTIFICATE = f"error: {transport.CERTIFICATE_FAILED}"
HEALTH_PATH = "/health"
#: What `connect` needs when it sends a key to Backbone.
HOSTED_FLAGS = ("tenant", "key", "account", "user", "warehouse", "role", "database",
                "dev-database")
BAD_ARGUMENTS = "error: invalid arguments (see `backbone --help`)"


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # argparse messages can echo values
        sys.stderr.write(f"{BAD_ARGUMENTS}\n")
        raise SystemExit(2)


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="backbone")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    c = sub.add_parser("connect", help="connect a Snowflake service user")
    for flag in HOSTED_FLAGS:  # required without --local: _missing_hosted_flag
        c.add_argument(f"--{flag}", default=None)
    c.add_argument("--url", default=None)
    c.add_argument("--allow-host", default=None)
    c.add_argument("--local", metavar="TENANT", default=None,
                   help="keep a read-only Snowflake login on this computer instead; "
                        "nothing is sent to Backbone")
    c.add_argument("--sso", action="store_true",
                   help="with --local: sign in to Snowflake through the browser")
    c.add_argument("--source-schema", action="append", metavar="DATABASE.SCHEMA",
                   help="with --local: a source schema that may be scanned (repeatable)")
    c.add_argument("--remove", action="store_true",
                   help="with --local: delete the login from this computer")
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
    ck = sub.add_parser("check", help="check that this computer reaches Backbone over "
                        "verified HTTPS (no sign-in needed)")
    ck.add_argument("--url", default=None, help="Backbone API address")
    sub.add_parser("warehouse-mcp", help="the local warehouse server; the Backbone plugin "
                   "starts it, you never need to")
    return parser


def post_connect(url: str, token: str, tenant: str, body: dict) -> tuple:
    """POST the connect request. Returns (status, parsed JSON dict). No redirects."""
    endpoint = f"{url.rstrip('/')}/api/config/{urllib.parse.quote(tenant, safe='')}"
    endpoint += "/snowflake/connect"
    return transport.post_json(endpoint, body, TIMEOUT_SECONDS, MAX_REPLY_BYTES, token)


def key_accepted(url: str, token: str, tenant: str) -> tuple:
    """Ask whether Backbone takes a key for ``tenant`` (BB-1805): (status, reply dict)."""
    endpoint = f"{url.rstrip('/')}/api/config/{urllib.parse.quote(tenant, safe='')}"
    endpoint += "/snowflake/key-accepted"
    return transport.get_json(endpoint, TIMEOUT_SECONDS, MAX_REPLY_BYTES, token)


def _answer(call: Callable[[], tuple]) -> Optional[tuple]:
    """(status, reply), or None after printing why no HTTP answer came back (BB-1832).

    A certificate the trust store refuses gets its own fixed message; nothing from the
    request (token, key) is printed.
    """
    try:
        return call()
    except transport.CertificateVerifyFailed:
        print(CERTIFICATE, file=sys.stderr)
    except (urllib.error.URLError, OSError):
        print(UNREACHABLE, file=sys.stderr)
    return None


def _refuse_unless_key_accepted(url: str, token: str, tenant: str) -> Optional[int]:
    """None when the service says it takes a key for ``tenant``, else the exit code.

    BB-1805: a tenant whose dbt runs in its own repository keeps its key on its own side,
    and the service says so. Anything but an explicit yes (a refusal, an error, an older
    service without the question) sends no key: fail closed.
    """
    answer = _answer(lambda: key_accepted(url, token, tenant))
    if answer is None:
        return 1
    status, reply = answer
    if status == 200 and reply.get("accepts_key") is True:
        return None
    if status == 200 and reply.get("accepts_key") is False:
        _say(sys.stderr, [token], "refused: no key was sent.", reply.get("message", ""))
        return 1
    _say(sys.stderr, [token], f"error: HTTP {status}: could not confirm that Backbone "
         "takes a Snowflake key for this tenant; no key was sent.")
    return 1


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


def _missing_hosted_flag(ns: argparse.Namespace) -> bool:
    """A flag the hosted connect needs is absent, or one only --local takes is given."""
    absent = any(getattr(ns, flag.replace("-", "_")) is None for flag in HOSTED_FLAGS)
    return absent or ns.sso or ns.remove or ns.source_schema is not None


def _connect_local(ns: argparse.Namespace) -> int:
    if not TENANT_RE.fullmatch(ns.local):
        print("error: --local is not a valid tenant id", file=sys.stderr)
        return 2
    if not origin.runner_is_ours():
        print(origin.NOT_OURS, file=sys.stderr)
        return 1
    from backbone_cli import local_connect  # imports the runner, so only after the check

    return local_connect.run(ns, ns.local, _passphrase)


def _connect(ns: argparse.Namespace) -> int:
    if ns.local is not None:
        return _connect_local(ns)
    if _missing_hosted_flag(ns):
        print(BAD_ARGUMENTS, file=sys.stderr)
        return 2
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
    refused = _refuse_unless_key_accepted(url, token, ns.tenant)  # before the key is read
    if refused is not None:
        return refused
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
    answer = _answer(lambda: post_connect(url, token, ns.tenant, body))
    if answer is None:
        return 1
    status, reply = answer
    return _report(status, reply, [token, phrase, pem, *pem.strip().split("\n")])


def _connect_token(url: str) -> Optional[str]:
    """BACKBONE_TOKEN, else the sign-in stored for this URL's origin."""
    token = credstore.env_token()
    if token:
        return token
    api_origin = urls.origin(url)
    return credstore.get_token(api_origin) if api_origin else None


def _check(ns: argparse.Namespace) -> int:
    """GET /health over the same TLS setup as every other call; no token is sent."""
    api_origin = urls.origin(urls.api_url(ns.url))
    if api_origin is None:
        print(account.BAD_API_URL, file=sys.stderr)
        return 2
    answer = _answer(lambda: transport.get_json(f"{api_origin}{HEALTH_PATH}",
                                                TIMEOUT_SECONDS, MAX_REPLY_BYTES))
    if answer is None:
        return 1
    how = "verified HTTPS" if api_origin.startswith("https://") else "plain http"
    print(f"Reached {api_origin} over {how} (HTTP {int(answer[0])}).")
    return 0


def _warehouse_mcp(_ns: argparse.Namespace) -> int:
    if not origin.runner_is_ours():
        print(origin.NOT_OURS, file=sys.stderr)
        return 1
    from backbone_cli.warehouse import server  # loads mcp: no other command needs it

    server.run()
    return 0


_COMMANDS = {
    "connect": _connect,
    "warehouse-mcp": _warehouse_mcp,
    "login": account.run_login_command,
    "logout": account.run_logout_command,
    "auth": account.run_auth_header_command,
    "check": _check,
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

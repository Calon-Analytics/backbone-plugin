"""`backbone login`: sign the command line in through the browser (BB-1391 E).

1. Make a random ``state`` and a PKCE verifier (RFC 7636); the verifier stays in memory.
2. Listen on 127.0.0.1 only, on a port the OS picks (never below 1024).
3. Open the web app at ``/cli-login?port&state&challenge``; the signed-in page sends the
   browser to ``http://127.0.0.1:<port>/callback?code=…&state=…``.
4. Accept exactly one ``GET /callback`` whose state matches (constant time) and whose
   code has the login-code shape, then close the listener. Five minutes at most.
5. Exchange the code and verifier at ``POST /api/cli-login/exchange`` over https and keep
   the token in the OS credential store.

The code, the verifier and the token are never printed or logged.
"""
import base64
import hashlib
import hmac
import logging
import re
import secrets
import socket
import socketserver
import sys
import threading
import time
import urllib.error
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Callable, Optional

from backbone_cli import credstore, transport, urls
from backbone_cli.safetext import clean

LISTEN_HOST = "127.0.0.1"
MIN_PORT = 1024
#: Re-binds allowed when the OS hands out a port below MIN_PORT.
MAX_BIND_ATTEMPTS = 5
LOGIN_TIMEOUT_SECONDS = 300
#: Browser requests the listener answers (favicon, a wrong state, …) before giving up.
MAX_CALLBACK_REQUESTS = 100
#: A connected client that sends nothing is dropped after this.
REQUEST_READ_TIMEOUT_SECONDS = 10
EXCHANGE_PATH = "/api/cli-login/exchange"
EXCHANGE_TIMEOUT_SECONDS = 30
MAX_EXCHANGE_REPLY = 16 * 1024
MAX_QUERY_FIELDS = 10

#: The server's own patterns for the code, verifier and token (BB-1391 D1).
CODE_RE = re.compile(r"[A-Za-z0-9_-]{43}")
VERIFIER_RE = re.compile(r"[A-Za-z0-9._~-]{43,128}")
TOKEN_RE = re.compile(r"[\x21-\x7e]{16,512}")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

DONE_TEXT = "Backbone command line is signed in. You can close this tab."
ERROR_TEXT = "Sign-in did not finish. Return to the terminal."
NOT_FOUND_TEXT = "Not found."
#: Every failure names its step (BB-1832): the browser sign-in, or the code exchange
#: that swaps the browser's one-time code for a token.
BROWSER_STEP = "Sign-in failed at the browser sign-in: "
EXCHANGE_STEP = "Sign-in failed at the code exchange: "
EXPIRED = EXCHANGE_STEP + "the sign-in expired or was refused; run backbone login again."
UNAVAILABLE = EXCHANGE_STEP + "Backbone is unavailable; try again shortly."
UNREACHABLE = (EXCHANGE_STEP + "Could not reach Backbone; check your connection, then run "
               "backbone login again.")
CERTIFICATE = EXCHANGE_STEP + transport.CERTIFICATE_FAILED
TIMED_OUT = BROWSER_STEP + "it did not finish within 5 minutes; run backbone login again."
BAD_REPLY = (EXCHANGE_STEP + "Backbone sent an unexpected reply; run backbone login "
             "again.")
TOKEN_LIMIT = (EXCHANGE_STEP + "you have 10 active command-line sign-ins; revoke one at "
               "{web}/tokens, then run backbone login again.")
#: exchange_code's status when no HTTP answer came back.
UNREACHABLE_STATUS = 0
CERTIFICATE_STATUS = -1

#: No subresources, no referrer, never cached.
PAGE_HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "Cache-Control": "no-store",
    "Pragma": "no-cache",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": ("default-src 'none'; base-uri 'none'; form-action 'none'; "
                                "frame-ancestors 'none'"),
    "X-Content-Type-Options": "nosniff",
    "Connection": "close",
}

logger = logging.getLogger(__name__)


def new_state() -> str:
    return secrets.token_urlsafe(32)


def new_verifier() -> str:
    """64 url-safe characters: inside RFC 7636's 43–128 unreserved characters."""
    return secrets.token_urlsafe(48)


def challenge_for(verifier: str) -> str:
    """S256: BASE64URL(SHA256(verifier)) with no padding (43 characters)."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _page(text: str) -> bytes:
    return ("<!doctype html><html><head><meta charset=\"utf-8\"><title>Backbone</title>"
            f"</head><body><p>{text}</p></body></html>").encode("utf-8")


def _single(params: dict, name: str) -> Optional[str]:
    values = params.get(name, [])
    return values[0] if len(values) == 1 else None


class _CallbackHandler(BaseHTTPRequestHandler):
    timeout = REQUEST_READ_TIMEOUT_SECONDS
    server_version = "backbone"
    sys_version = ""

    def log_message(self, format, *args):  # noqa: A002 - the default prints the code
        return

    def send_error(self, code, message=None, explain=None):
        """Malformed requests: a fixed page, never the request line echoed back."""
        self._reply(code, NOT_FOUND_TEXT if code == 404 else ERROR_TEXT)

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        if self.command != "GET":
            self._reply(404, NOT_FOUND_TEXT)
            return False
        return True

    def do_GET(self) -> None:
        parts = urllib.parse.urlsplit(self.path)
        if parts.path != "/callback":
            self._reply(404, NOT_FOUND_TEXT)
            return
        accepted = self.server.accept(parts.query)
        self._reply(200 if accepted else 400, DONE_TEXT if accepted else ERROR_TEXT)

    def _reply(self, status: int, text: str) -> None:
        body = _page(text)
        self.close_connection = True
        self.send_response_only(status)
        for name, value in PAGE_HEADERS.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


class CallbackServer(HTTPServer):
    """One-shot loopback listener. ``code`` is set by the first valid callback."""

    allow_reuse_address = False
    #: Explicit: some CPython releases default HTTPServer to SO_REUSEPORT, which on BSD
    #: and macOS would let another process bind beside this listener and take the code.
    allow_reuse_port = False

    def __init__(self, expected_state: str):
        self.expected_state = expected_state.encode("ascii")
        self.code: Optional[str] = None
        super().__init__((LISTEN_HOST, 0), _CallbackHandler)

    def server_bind(self) -> None:
        # Windows: no other process may bind the same port while this one listens.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        socketserver.TCPServer.server_bind(self)  # skips HTTPServer's DNS name lookup
        self.server_name = LISTEN_HOST
        self.server_port = self.socket.getsockname()[1]

    def accept(self, query: str) -> bool:
        """True and ``code`` kept when this is the first callback with our state."""
        if self.code is not None:
            return False
        try:
            params = urllib.parse.parse_qs(query, keep_blank_values=True,
                                           max_num_fields=MAX_QUERY_FIELDS)
        except ValueError:
            return False
        state, code = _single(params, "state"), _single(params, "code")
        if state is None or not hmac.compare_digest(state.encode("utf-8"),
                                                    self.expected_state):
            return False
        if code is None or not CODE_RE.fullmatch(code):
            return False
        self.code = code
        return True

    def process_request(self, request, client_address) -> None:
        """Serve one connection, cut off after a total time limit.

        The handler's socket timeout bounds each read, not the request: a client that
        trickles one byte at a time would hold this one-request-at-a-time listener (and
        the sign-in) open forever. Every connection is closed after
        REQUEST_READ_TIMEOUT_SECONDS in all, and never past the sign-in deadline.
        """
        limit = float(self.RequestHandlerClass.timeout)
        if self.timeout is not None:
            limit = min(limit, max(float(self.timeout), 0.0))
        cutoff = threading.Timer(limit, _cut_off, args=(request,))
        cutoff.daemon = True
        cutoff.start()
        try:
            super().process_request(request, client_address)
        finally:
            cutoff.cancel()

    def handle_error(self, request, client_address) -> None:
        # The default prints a traceback to stderr; a broken browser connection is not
        # a sign-in failure, so keep waiting and say nothing that could carry the query.
        logger.debug("callback request dropped: %s", type(sys.exc_info()[1]).__name__)


def _cut_off(request: socket.socket) -> None:
    try:
        request.shutdown(socket.SHUT_RDWR)
    except OSError as exc:  # already closed: the request finished in time
        logger.debug("cut-off on a closed connection: %s", type(exc).__name__)


def bind_listener(state: str) -> CallbackServer:
    """A listener on 127.0.0.1 at an OS-chosen port of at least MIN_PORT."""
    for _ in range(MAX_BIND_ATTEMPTS):
        server = CallbackServer(state)
        if server.server_port >= MIN_PORT:
            return server
        server.server_close()
    raise OSError("no loopback port of 1024 or above was available")


def await_code(server: CallbackServer, timeout: float,
               clock: Callable[[], float] = time.monotonic) -> Optional[str]:
    """Serve requests until the one valid callback, the deadline or the request cap."""
    deadline = clock() + timeout
    for _ in range(MAX_CALLBACK_REQUESTS):
        remaining = deadline - clock()
        if remaining <= 0:
            return None
        server.timeout = remaining
        server.handle_request()
        if server.code is not None:
            return server.code
    return None


def sign_in_url(web: str, port: int, state: str, challenge: str) -> str:
    query = urllib.parse.urlencode({"port": port, "state": state, "challenge": challenge})
    return f"{web}/cli-login?{query}"


def exchange_code(api_origin: str, code: str, verifier: str) -> tuple:
    """POST the code and verifier.

    (CERTIFICATE_STATUS, {}) when the trust store refuses Backbone's certificate, and
    (UNREACHABLE_STATUS, {}) when Backbone cannot be reached at all.
    """
    try:
        return transport.post_json(f"{api_origin}{EXCHANGE_PATH}",
                                   {"code": code, "code_verifier": verifier},
                                   EXCHANGE_TIMEOUT_SECONDS, MAX_EXCHANGE_REPLY)
    except transport.CertificateVerifyFailed:
        logger.debug("exchange failed: certificate verification")
        return CERTIFICATE_STATUS, {}
    except (urllib.error.URLError, OSError) as exc:  # URLError text can name the host only
        logger.debug("exchange failed: %s", type(exc).__name__)
        return UNREACHABLE_STATUS, {}


def _signed_in_line(reply: dict, secrets_: list) -> str:
    email = clean(reply.get("email") or "your Backbone account", secrets_)
    line = f"Signed in as {email}."
    hint = reply.get("hint")
    expires = str(reply.get("expires_at") or "")[:10]
    details = []
    if isinstance(hint, str) and hint:
        details.append(f"Token ends …{clean(hint, secrets_)}")
    if DATE_RE.fullmatch(expires):
        details.append(f"expires {expires}")
    return f"{line} {', '.join(details)}." if details else line


def finish(status: int, reply: dict, api_origin: str, web: str, secrets_: list,
           out, err) -> int:
    """Store the token on success; otherwise print the fixed message for the status."""
    if status != 200:
        messages = {400: EXPIRED, 409: TOKEN_LIMIT.format(web=web), 503: UNAVAILABLE,
                    UNREACHABLE_STATUS: UNREACHABLE, CERTIFICATE_STATUS: CERTIFICATE}
        default = f"{EXCHANGE_STEP}HTTP {int(status)}; run backbone login again."
        print(messages.get(status, default), file=err)
        return 1
    token = reply.get("token")
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
        print(BAD_REPLY, file=err)
        return 1
    credstore.set_token(api_origin, token)
    print(_signed_in_line(reply, secrets_ + [token]), file=out)
    return 0


def run_login(api_origin: str, web: str, *, open_browser: Optional[Callable] = None,
              exchange: Optional[Callable] = None, timeout: float = LOGIN_TIMEOUT_SECONDS,
              out=None, err=None) -> int:
    """The whole sign-in. ``open_browser`` and ``exchange`` are seams for tests."""
    out, err = out or sys.stdout, err or sys.stderr
    open_browser = open_browser or webbrowser.open
    exchange = exchange or exchange_code
    if urls.origin(api_origin) != api_origin:  # https, or http to this machine only
        raise ValueError("refused API origin")
    credstore.ensure_available()  # refuse before a browser round trip
    state, verifier = new_state(), new_verifier()
    server = bind_listener(state)
    try:
        url = sign_in_url(web, server.server_port, state, challenge_for(verifier))
        print("Opening your browser to sign in to Backbone. If it does not open, "
              f"paste this address into it:\n  {url}", file=out, flush=True)
        _open(open_browser, url)
        code = await_code(server, timeout)
    finally:
        server.server_close()
    if code is None:
        print(TIMED_OUT, file=err)
        return 1
    status, reply = exchange(api_origin, code, verifier)
    return finish(status, reply, api_origin, web, [code, verifier], out, err)


def _open(open_browser: Callable, url: str) -> None:
    try:
        open_browser(url)
    except webbrowser.Error as exc:  # the URL is printed above for pasting
        logger.debug("browser did not open: %s", type(exc).__name__)

"""One JSON request to Backbone: no redirects, a timeout and a capped reply.

Every HTTPS call the command line makes goes through :func:`_request`, and every one
verifies the server against the operating system's trust store (BB-1832): the macOS
Keychain, the Windows certificate store, or the system bundle on Linux, through
``truststore``. A Python with no CA bundle of its own (python.org or uv's on macOS) then
works with no SSL_CERT_FILE, and so does a network whose proxy root the IT team installed
in the system store. Verification is never switched off.
"""
import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

LOOPBACK = ("127.0.0.1", "localhost", "::1")

#: Fixed text for a certificate the system trust store does not accept. It names the
#: cause and the fix and holds nothing from the request (no token, code or key).
CERTIFICATE_FAILED = (
    "certificate verification failed: this computer's trust store did not accept "
    "Backbone's HTTPS certificate, so nothing was sent. Check that the computer's date "
    "and time are right. Otherwise something on your network (a company proxy or "
    "security software) is usually replacing the certificate: ask your IT team to "
    "install its root certificate in the system trust store, then try again. Never "
    "turn certificate checks off."
)


class CertificateVerifyFailed(Exception):
    """The server's certificate was not accepted by the system trust store."""


def tls_context() -> ssl.SSLContext:
    """A client context that verifies against the OS trust store and checks host names.

    truststore is imported here, at the first HTTPS call, so importing the command line
    (as the backend's export tests do) needs only the standard library. With it missing
    the call fails; it never falls back to another context.
    """
    import truststore

    ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def post_json(endpoint: str, body: dict, timeout: float, max_reply: int,
              token: Optional[str] = None) -> tuple:
    """POST ``body``; return (status, parsed JSON dict). A redirect is answered as-is.

    A certificate the trust store refuses raises :class:`CertificateVerifyFailed`; other
    network failures raise ``urllib.error.URLError`` / ``OSError``. Callers decide what
    to print. The reply is read up to ``max_reply`` bytes.
    """
    return _request("POST", endpoint, json.dumps(body).encode("utf-8"), timeout,
                    max_reply, token)


def get_json(endpoint: str, timeout: float, max_reply: int,
             token: Optional[str] = None) -> tuple:
    """GET ``endpoint``; return (status, parsed JSON dict), as :func:`post_json`."""
    return _request("GET", endpoint, None, timeout, max_reply, token)


def is_certificate_error(exc: BaseException) -> bool:
    """True for a verification failure, bare or wrapped in ``URLError``."""
    if isinstance(exc, urllib.error.URLError) and not isinstance(exc, urllib.error.HTTPError):
        exc = exc.reason if isinstance(exc.reason, BaseException) else exc
    return isinstance(exc, ssl.SSLCertVerificationError)


def _opener(host: str) -> urllib.request.OpenerDirector:
    handlers = [urllib.request.HTTPSHandler(context=tls_context()), _NoRedirect]
    if host in LOOPBACK:
        handlers.insert(0, urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def _request(method: str, endpoint: str, data: Optional[bytes], timeout: float,
             max_reply: int, token: Optional[str]) -> tuple:
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(endpoint, data=data, method=method, headers=headers)
    host = (urllib.parse.urlsplit(endpoint).hostname or "").lower()
    try:
        status, raw = _send(_opener(host), req, timeout, max_reply)
    except (urllib.error.URLError, OSError) as exc:
        if is_certificate_error(exc):
            raise CertificateVerifyFailed() from None  # the cause text can name the host
        raise
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = {}
    return status, parsed if isinstance(parsed, dict) else {}


def _send(opener: urllib.request.OpenerDirector, req: urllib.request.Request,
          timeout: float, max_reply: int) -> tuple:
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read(max_reply)
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.read(max_reply)

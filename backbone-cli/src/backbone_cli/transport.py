"""One JSON POST to Backbone: no redirects, a timeout and a capped reply."""
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

LOOPBACK = ("127.0.0.1", "localhost", "::1")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def post_json(endpoint: str, body: dict, timeout: float, max_reply: int,
              token: Optional[str] = None) -> tuple:
    """POST ``body``; return (status, parsed JSON dict). A redirect is answered as-is.

    Network failures raise ``urllib.error.URLError`` / ``OSError``; callers decide what
    to print. The reply is read up to ``max_reply`` bytes.
    """
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(endpoint, data=json.dumps(body).encode("utf-8"),
                                 method="POST", headers=headers)
    host = (urllib.parse.urlsplit(endpoint).hostname or "").lower()
    handlers = [_NoRedirect]
    if host in LOOPBACK:
        handlers.insert(0, urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read(max_reply)
    except urllib.error.HTTPError as exc:
        with exc:
            status, raw = exc.code, exc.read(max_reply)
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = {}
    return status, parsed if isinstance(parsed, dict) else {}

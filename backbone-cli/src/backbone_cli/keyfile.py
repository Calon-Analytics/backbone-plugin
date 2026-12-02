"""Read a PEM private key file from disk. Never echoes file content."""
import os
import re

MAX_KEY_BYTES = 64 * 1024


class KeyFileError(Exception):
    """The key file cannot be used. The message never contains file content."""


def _decode(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    return raw.decode("utf-8")


def is_encrypted(pem: str) -> bool:
    return "BEGIN ENCRYPTED PRIVATE KEY" in pem or "Proc-Type: 4,ENCRYPTED" in pem


ALLOWED_LABELS = ("PRIVATE KEY", "ENCRYPTED PRIVATE KEY", "RSA PRIVATE KEY")
MAX_NAME = 80
_BLOCK = re.compile(
    r"-----BEGIN (?P<label>[A-Z ]+)-----\n(?P<body>[A-Za-z0-9+/=:, \-\n]*?)"
    r"-----END (?P=label)-----\n"
)


def safe_name(path: str) -> str:
    """The basename of an existing --key file, else "" (never echo an arbitrary value)."""
    if "\n" in path or "\r" in path or "-----BEGIN" in path:
        return ""
    try:
        if not os.path.exists(os.path.expanduser(path)):
            return ""
    except (OSError, ValueError):
        return ""
    base = re.split(r"[\\/]", path)[-1]
    return "".join(c for c in base if c.isprintable())[:MAX_NAME]


def _parse_block(text: str) -> str:
    """Return the single allowed PEM block; raise if anything else is present."""
    if text.startswith("Bag Attributes"):
        cut = text.find("-----BEGIN")
        text = text[cut:] if cut >= 0 else text
    text = text.strip() + "\n"
    match = _BLOCK.fullmatch(text)
    if not match or match.group("label") not in ALLOWED_LABELS:
        raise ValueError
    if "-----" in match.group("body"):
        raise ValueError
    return text


def read_key_file(path: str) -> str:
    """Return the PEM text, LF-normalised and stripped of any BOM."""
    name = safe_name(path) or "the --key value"
    try:
        with open(os.path.expanduser(path), "rb") as handle:
            raw = handle.read(MAX_KEY_BYTES + 1)
    except (OSError, ValueError) as exc:
        raise KeyFileError(f"cannot read key file {name}: {type(exc).__name__}") from None
    if len(raw) > MAX_KEY_BYTES:
        raise KeyFileError(f"{name} is too large to be a private key")
    try:
        text = _decode(raw).replace("\r\n", "\n").replace("\r", "\n")
        return _parse_block(text)
    except (UnicodeError, ValueError):
        raise KeyFileError(
            f"{name} is not a single PEM private key "
            "(PRIVATE KEY, ENCRYPTED PRIVATE KEY or RSA PRIVATE KEY)"
        ) from None

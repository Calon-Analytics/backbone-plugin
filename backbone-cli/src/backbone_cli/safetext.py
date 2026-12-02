"""Server-supplied text, made safe to print: secrets scrubbed, one printable line."""
import unicodedata

MAX_SERVER_TEXT = 500


def scrub(text: str, secrets: list, labels: bool = True) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    return text.replace("PRIVATE KEY", "[redacted]") if labels else text


def strip_format(text: str) -> str:
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def clean(value: object, secrets: list) -> str:
    """Server text -> one printable line, scrubbed before and after normalising."""
    plain = [strip_format(x) for x in secrets if x]
    text = scrub(str(value), secrets)
    text = scrub(strip_format(text), secrets + plain)
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c
                   for c in text)
    return scrub(" ".join(text.split())[:MAX_SERVER_TEXT], secrets + plain)

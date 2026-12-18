"""The signed-in token, kept only in the operating system's credential store.

macOS Keychain, Windows Credential Manager or the Secret Service on Linux, through
``keyring``. The service name is ``backbone`` and the user name is the API origin, so
a dev and a production sign-in are separate entries.

There is no file fallback: when no secure backend is available every call raises
:class:`CredentialStoreUnavailable` and the user is told to set BACKBONE_TOKEN.
"""
import logging
import os
from typing import Optional

SERVICE = "backbone"
TOKEN_ENV = "BACKBONE_TOKEN"
NO_STORE = "No credential store is available; set BACKBONE_TOKEN instead"
STORE_FAILED = "The credential store refused the request; set BACKBONE_TOKEN instead"
#: Backends that keep secrets in a file Backbone would not trust (keyrings.alt).
_FILE_BACKEND_PREFIX = "keyrings.alt"
#: keyring's own "no backend" and "null" backends sit below this priority.
_MIN_PRIORITY = 1

logger = logging.getLogger(__name__)


class CredentialStoreUnavailable(Exception):
    """No secure credential store, or it refused. The message is fixed text."""


def _is_secure(backend: object) -> bool:
    module = type(backend).__module__ or ""
    if module.startswith(_FILE_BACKEND_PREFIX):
        return False
    try:
        return float(getattr(backend, "priority", 0)) >= _MIN_PRIORITY
    except (TypeError, ValueError):
        return False


def _usable(backend: object) -> bool:
    chained = getattr(backend, "backends", None)
    if isinstance(chained, (list, tuple)):  # keyring's ChainerBackend
        return bool(chained) and all(_is_secure(b) for b in chained)
    return _is_secure(backend)


def _backend():
    """The active keyring backend, refused unless it is a secure OS store."""
    try:
        import keyring
        backend = keyring.get_keyring()
    except Exception as exc:  # an import or backend-discovery failure is "no store"
        logger.debug("keyring unavailable: %s", type(exc).__name__)
        raise CredentialStoreUnavailable(NO_STORE) from None
    if not _usable(backend):
        raise CredentialStoreUnavailable(NO_STORE)
    return backend


def ensure_available() -> None:
    _backend()


def get_token(api_origin: str) -> Optional[str]:
    backend = _backend()
    try:
        return backend.get_password(SERVICE, api_origin) or None
    except Exception as exc:  # a locked or denied store; never echo its message
        logger.debug("credential store read failed: %s", type(exc).__name__)
        raise CredentialStoreUnavailable(STORE_FAILED) from None


def set_token(api_origin: str, token: str) -> None:
    backend = _backend()
    try:
        backend.set_password(SERVICE, api_origin, token)
    except Exception as exc:
        logger.debug("credential store write failed: %s", type(exc).__name__)
        raise CredentialStoreUnavailable(STORE_FAILED) from None


def delete_token(api_origin: str) -> bool:
    """Remove the entry. True if one was removed, False if there was none."""
    backend = _backend()
    if get_token(api_origin) is None:
        return False
    try:
        backend.delete_password(SERVICE, api_origin)
    except Exception as exc:
        logger.debug("credential store delete failed: %s", type(exc).__name__)
        raise CredentialStoreUnavailable(STORE_FAILED) from None
    return True


# --- other entries: the local Snowflake login (BB-1804) ---------------------------------

LOCAL_NO_STORE = ("No secure credential store is available on this computer, so a Snowflake "
                  "login cannot be kept here")
LOCAL_STORE_FAILED = "The credential store refused the request; nothing was changed"


def _local_backend():
    """The same secure-backend check as the sign-in's, with a message that fits."""
    try:
        return _backend()
    except CredentialStoreUnavailable:
        raise CredentialStoreUnavailable(LOCAL_NO_STORE) from None


def ensure_local_available() -> None:
    _local_backend()


def _local_failure(action: str, exc: Exception) -> CredentialStoreUnavailable:
    logger.debug("credential store %s failed: %s", action, type(exc).__name__)
    return CredentialStoreUnavailable(LOCAL_STORE_FAILED)


def read_entry(service: str, name: str) -> Optional[str]:
    backend = _local_backend()
    try:
        return backend.get_password(service, name) or None
    except Exception as exc:  # a locked or denied store; never echo its message
        raise _local_failure("read", exc) from None


def write_entry(service: str, name: str, value: str) -> None:
    backend = _local_backend()
    try:
        backend.set_password(service, name, value)
    except Exception as exc:
        raise _local_failure("write", exc) from None


def delete_entry(service: str, name: str) -> bool:
    """Remove the entry. True if one was removed, False if there was none."""
    if read_entry(service, name) is None:
        return False
    try:
        _local_backend().delete_password(service, name)
    except Exception as exc:
        raise _local_failure("delete", exc) from None
    return True


def env_token() -> Optional[str]:
    return os.environ.get(TOKEN_ENV) or None


def resolve_token(api_origin: str) -> Optional[str]:
    """BACKBONE_TOKEN when set (machines), otherwise the stored sign-in."""
    return env_token() or get_token(api_origin)

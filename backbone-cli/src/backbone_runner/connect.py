"""Key-pair connection to Snowflake. The only module that touches the driver or a key."""
import logging
from pathlib import Path
from typing import Any

from backbone_runner.errors import KEY_INVALID, KEY_TOO_LARGE, KEY_UNREADABLE, ConfigError
from backbone_runner.settings import Settings

#: A PEM private key is well under this; a larger file is not a key.
MAX_KEY_BYTES = 64 * 1024
LOGIN_TIMEOUT_SECONDS = 60
APPLICATION = "backbone-runner"
DRIVER_LOGGER = "snowflake.connector"


def _read_key_file(path: str) -> bytes:
    """Up to ``MAX_KEY_BYTES + 1`` bytes of the key file. The refusal is raised outside the
    ``except`` block: an ``OSError`` names the path, and ``from None`` would still keep it
    reachable as ``__context__``."""
    try:
        with Path(path).expanduser().open("rb") as handle:
            return handle.read(MAX_KEY_BYTES + 1)
    except (OSError, ValueError):
        failure = ConfigError(KEY_UNREADABLE)
    raise failure


def _key_bytes(settings: Settings) -> bytes:
    """The PEM bytes, from the key file or from the text in the environment."""
    if settings.private_key_path is not None:
        data = _read_key_file(settings.private_key_path)
        if len(data) > MAX_KEY_BYTES:
            raise ConfigError(KEY_TOO_LARGE)
        return data
    text = settings.private_key or ""
    if "\n" not in text:  # a secret store that keeps the text on one line writes \n for newline
        text = text.replace("\\n", "\n")
    return text.encode("utf-8")


def private_key_der(settings: Settings) -> bytes:
    """The private key as unencrypted DER (PKCS8), which is what the driver takes.

    Raises :class:`ConfigError` with fixed text: it never names the file, the passphrase or
    anything from the key, and the library's own error is dropped.
    """
    from cryptography.exceptions import UnsupportedAlgorithm
    from cryptography.hazmat.primitives import serialization

    password = settings.passphrase.encode("utf-8") if settings.passphrase else None
    failure = None
    try:
        key = serialization.load_pem_private_key(_key_bytes(settings), password=password)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        # Raised below, outside this block, so the library's error is not chained.
        failure = ConfigError(KEY_INVALID)
    del password  # the refusal's traceback frame must not hold the passphrase
    if failure is not None:
        raise failure
    return key.private_bytes(
        serialization.Encoding.DER,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def quiet_driver_logs() -> None:
    """Keep the driver's logger at WARNING or above: its INFO and DEBUG lines can carry
    statement text or the account host. A stricter level already set is left alone."""
    driver = logging.getLogger(DRIVER_LOGGER)
    driver.setLevel(max(driver.getEffectiveLevel(), logging.WARNING))


def connect_snowflake(settings: Settings) -> Any:
    """Open a key-pair connection. Errors from the driver are left to the caller to map:
    their text can name the account and the SQL, so they must never be shown."""
    import snowflake.connector

    quiet_driver_logs()
    try:
        return snowflake.connector.connect(
            account=settings.account,
            user=settings.user,
            role=settings.role,
            warehouse=settings.warehouse,
            private_key=private_key_der(settings),
            login_timeout=LOGIN_TIMEOUT_SECONDS,
            application=APPLICATION,
        )
    finally:
        # The driver's own log configuration (its client config file) can lower the level
        # while connecting; the statements run after this point must not be logged.
        quiet_driver_logs()

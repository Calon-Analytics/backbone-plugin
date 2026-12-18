"""Where the runner finds its connection: environment variable NAMES, never values in code.

The account, user, role, warehouse and private key are the client's own; the names below are
the contract (README). A client may rename any of them with ``names=`` and keep the values
in its own secret store.
"""
import os
from dataclasses import dataclass, field
from typing import Mapping, Optional

from backbone_runner.errors import ConfigError

#: field -> environment variable name.
ENV_NAMES = {
    "account": "BACKBONE_RUNNER_ACCOUNT",
    "user": "BACKBONE_RUNNER_USER",
    "role": "BACKBONE_RUNNER_ROLE",
    "warehouse": "BACKBONE_RUNNER_WAREHOUSE",
    "private_key_path": "BACKBONE_RUNNER_PRIVATE_KEY_PATH",
    "private_key": "BACKBONE_RUNNER_PRIVATE_KEY",
    "passphrase": "BACKBONE_RUNNER_PRIVATE_KEY_PASSPHRASE",
}
_REQUIRED = ("account", "user", "role", "warehouse")


@dataclass(frozen=True)
class Settings:
    """One connection's settings. No field shows in ``repr`` or ``str``."""

    account: str = field(repr=False)
    user: str = field(repr=False)
    role: str = field(repr=False)
    warehouse: str = field(repr=False)
    #: A PEM private key file (PKCS8, encrypted or not): give this or ``private_key``.
    private_key_path: Optional[str] = field(default=None, repr=False)
    #: The PEM text itself (for a secret store that hands out text).
    private_key: Optional[str] = field(default=None, repr=False)
    passphrase: Optional[str] = field(default=None, repr=False)

    @classmethod
    def from_env(cls, environ: Optional[Mapping[str, str]] = None,
                 names: Optional[Mapping[str, str]] = None) -> "Settings":
        """Read the settings from ``environ`` (default ``os.environ``).

        ``names`` renames any field's variable. Raises :class:`ConfigError` naming the
        variables that are missing or in conflict, by name only, never a value.
        """
        environ = os.environ if environ is None else environ
        if not set(names or {}) <= set(ENV_NAMES):
            raise ConfigError("names holds a field that is not a setting.")
        variables = {**ENV_NAMES, **(names or {})}
        values = {key: _value(environ, variables[key]) for key in variables}
        missing = [variables[key] for key in _REQUIRED if values[key] is None]
        if values["private_key_path"] is None and values["private_key"] is None:
            missing.append(f"{variables['private_key_path']} (or {variables['private_key']})")
        if missing:
            raise ConfigError("Set these environment variables: " + ", ".join(missing) + ".")
        if values["private_key_path"] is not None and values["private_key"] is not None:
            raise ConfigError(
                f"Set only one of {variables['private_key_path']} and {variables['private_key']}.")
        return cls(**values)


def _value(environ: Mapping[str, str], name: str) -> Optional[str]:
    """The variable's value, or None when it is unset or blank."""
    value = environ.get(name)
    return value if value is not None and value.strip() else None

"""Every error the runner raises carries fixed text, chosen here, never built from input.

The text never holds SQL, a key, a passphrase, a path or an account name: the driver's own
error is dropped (the fixed-text error is raised after its ``except`` block, so it chains
nothing) because a real driver's text names the SQL and the account. A caller who needs the cause reads the one-line log (the exception class name).
"""
from typing import Optional

# Argument messages.
BAD_ARGUMENT = "An argument is not valid."
BAD_DATABASE = "The database name is not valid."
BAD_SCHEMA = "The schema name is not valid."
BAD_ROW_CAP = "max_rows must be a whole number from 1 to 10000."
BAD_BYTE_CAP = "max_bytes must be a whole number from 1 to 1000000."
BAD_TIMEOUT = "timeout_seconds must be a whole number from 1 to 300."
# Statement messages.
REFUSED = "The statement was refused: only one read-only statement is allowed."
# Configuration messages.
KEY_UNREADABLE = "The private key file could not be read."
KEY_TOO_LARGE = "The private key file is too large."
KEY_INVALID = "The private key could not be loaded: check the key and its passphrase."
# Driver messages.
CONNECTION_FAILED = "Could not connect to Snowflake."
QUERY_FAILED = "The query failed."
SESSION_FAILED = "The session could not be set up (timeout, database or schema)."
DUPLICATE_COLUMNS = "The result has column names that are the same once upper-cased."
TRUNCATED = "The result was truncated by the row or byte cap; narrow the query."


class RunnerError(Exception):
    """Base class: ``str(error)`` is :attr:`message`, one of the fixed texts above."""

    default = "The runner failed."
    exit_code = 1

    def __init__(self, message: Optional[str] = None):
        self.message = message or self.default
        super().__init__(self.message)


class InvalidArgument(RunnerError):
    default = BAD_ARGUMENT
    exit_code = 2


class RefusedStatement(RunnerError):
    """The SQL is not one read-only statement. Nothing was sent to Snowflake."""

    default = REFUSED
    exit_code = 2


class ConfigError(RunnerError):
    """A required environment variable is missing, or the key cannot be loaded."""

    default = "The runner is not configured."
    exit_code = 2


class ConnectionFailed(RunnerError):
    default = CONNECTION_FAILED


class QueryFailed(RunnerError):
    default = QUERY_FAILED


class ResultTruncated(RunnerError):
    default = TRUNCATED
    exit_code = 3

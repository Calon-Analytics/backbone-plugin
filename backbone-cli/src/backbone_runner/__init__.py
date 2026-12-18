"""backbone-runner: run one read-only SQL against Snowflake with the client's own key.

Standalone: the Snowflake connector, ``cryptography`` and the standard library only, so the
package can be copied alone into a client repo. See README.md.
"""
__version__ = "0.2.1"

from backbone_runner.errors import (  # noqa: E402 - the version must be bound first
    ConfigError,
    ConnectionFailed,
    InvalidArgument,
    QueryFailed,
    RefusedStatement,
    ResultTruncated,
    RunnerError,
)
from backbone_runner.runner import QueryResult, execute, run_query  # noqa: E402
from backbone_runner.settings import Settings  # noqa: E402

__all__ = [
    "ConfigError",
    "ConnectionFailed",
    "InvalidArgument",
    "QueryFailed",
    "QueryResult",
    "RefusedStatement",
    "ResultTruncated",
    "RunnerError",
    "Settings",
    "__version__",
    "execute",
    "run_query",
]

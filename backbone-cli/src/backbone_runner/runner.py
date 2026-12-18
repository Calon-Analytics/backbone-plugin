"""Run one read-only SQL against Snowflake with the client's own key.

The guards are the Backbone backend route's (``POST .../snowflake/query``), kept or tightened,
never loosened: a read-only statement allow-list, a row cap, a response byte cap, a statement
timeout of at most 300 seconds. The guard is a convenience: the privilege boundary is the
read-only Snowflake role the client gives the runner (README).
"""
import json
import logging
import math
import re
import time
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional

from backbone_runner import errors
from backbone_runner.connect import connect_snowflake
from backbone_runner.errors import (
    ConnectionFailed,
    InvalidArgument,
    QueryFailed,
    RefusedStatement,
    ResultTruncated,
    RunnerError,
)
from backbone_runner.readonly import FIXED_MESSAGES, validate_sql_readonly
from backbone_runner.rowlimit import row_limited_sql
from backbone_runner.settings import Settings

logger = logging.getLogger("backbone_runner")

#: The route's caps. A caller may lower them, never raise them.
MAX_ROWS = 10_000
MAX_BYTES = 1_000_000
MAX_TIMEOUT_SECONDS = 300
DEFAULT_ROWS = 1_000
DEFAULT_TIMEOUT_SECONDS = 30

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_QUOTED = re.compile(r'^"(?:[A-Za-z0-9_$ -]|"")+"$')
_MAX_NAME_CHARS = 255

Connect = Callable[[Settings], Any]


@dataclass(frozen=True)
class QueryResult:
    columns: List[str]
    rows: List[Dict[str, Any]]
    row_count: int
    truncated: bool
    truncated_reason: Optional[str]
    execution_time_ms: int


def _whole_number(value: Any, low: int, high: int, message: str) -> int:
    """``value`` if it is an int (not a bool) from ``low`` to ``high``, else refuse."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise InvalidArgument(message)
    return value


def _identifier_sql(value: Any, message: str) -> str:
    """The name quoted for ``USE``. An unquoted name folds to upper case; a name already in
    double quotes keeps its case. Anything that is not a plain name is refused."""
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > _MAX_NAME_CHARS:
        raise InvalidArgument(message)
    if _QUOTED.fullmatch(text):
        return text
    if _NAME.fullmatch(text):
        return f'"{text.upper()}"'
    raise InvalidArgument(message)


def _statement(sql: Any, max_rows: int) -> str:
    """The statement to send: ``sql`` checked to be one read-only statement, and bounded
    to ``max_rows + 1`` rows (one past the cap says the result was cut).

    The refusal is raised outside the ``except`` block, so it carries no ``__context__``.
    """
    if not isinstance(sql, str):
        raise RefusedStatement()
    try:
        validate_sql_readonly(sql)
        return row_limited_sql(sql, max_rows + 1)
    except ValueError as exc:
        text = str(exc)
        refusal = RefusedStatement(text if text in FIXED_MESSAGES else None)
    raise refusal


def _coerce(value: Any) -> Any:
    """Snowflake types as JSON-safe Python types."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _rows(columns: List[str], fetched: List[Any]) -> List[Dict[str, Any]]:
    return [{name: _coerce(value) for name, value in zip(columns, row)} for row in fetched]


def _row_bytes(row: Dict[str, Any]) -> int:
    """The row's JSON size in UTF-8 bytes, plus the ``", "`` that separates it from the next."""
    return len(json.dumps(row, default=str, ensure_ascii=False).encode("utf-8")) + 2


def _within_byte_cap(rows: List[Dict[str, Any]], max_bytes: int) -> List[Dict[str, Any]]:
    kept: List[Dict[str, Any]] = []
    used = 0
    for row in rows:
        used += _row_bytes(row)
        if used > max_bytes:
            break
        kept.append(row)
    return kept


def _fail(stage: str, exc: BaseException, error: RunnerError) -> RunnerError:
    """Log the stage and the exception CLASS (never its text, which names the SQL or the
    account) on one line, and give back the fixed-text error.

    Callers raise it AFTER leaving their ``except`` block. ``raise ... from None`` only hides
    the driver error: ``__context__`` would still hold it, with its text and its traceback
    frames (the driver's ``connect`` frame holds the DER key). Raised outside the block, the
    error has no ``__context__`` at all.
    """
    logger.warning("query failed stage=%s cause=%s", stage, type(exc).__name__)
    return error


def _open(settings: Settings, connect: Connect) -> Any:
    try:
        return connect(settings)
    except RunnerError as exc:
        failure = _bare(exc)
    except Exception as exc:  # noqa: BLE001 - the driver's text is dropped by design
        failure = _fail("connect", exc, ConnectionFailed())
    raise failure


def _bare(error: RunnerError) -> RunnerError:
    """A copy of ``error`` with the same class and fixed text, and no chained exception."""
    return type(error)(error.message)


def _close_quietly(resource: Any, stage: str) -> None:
    """Close a cursor or connection. A driver error while closing is logged by class name
    only and dropped: its text must not replace the result or the fixed-text error."""
    try:
        resource.close()
    except Exception as exc:  # noqa: BLE001 - the driver's text is dropped by design
        _fail(stage, exc, QueryFailed())


def _cursor(connection: Any) -> Any:
    try:
        return connection.cursor()
    except Exception as exc:  # noqa: BLE001 - the driver's text is dropped by design
        failure = _fail("cursor", exc, QueryFailed(errors.SESSION_FAILED))
    raise failure


def _prepare_session(cursor: Any, timeout_seconds: int, database_sql: str,
                     schema_sql: str) -> None:
    try:
        cursor.execute(f"ALTER SESSION SET STATEMENT_TIMEOUT_IN_SECONDS = {timeout_seconds}")
        cursor.execute(f"USE DATABASE {database_sql}")
        cursor.execute(f"USE SCHEMA {schema_sql}")
        return
    except Exception as exc:  # noqa: BLE001 - the driver's text is dropped by design
        failure = _fail("session", exc, QueryFailed(errors.SESSION_FAILED))
    raise failure


def _fetch(cursor: Any, statement: str, max_rows: int) -> QueryResult:
    started = time.monotonic()
    failure: Optional[RunnerError] = None
    try:
        cursor.execute(statement)
        # One row past the cap tells us the result was cut, without loading the rest.
        fetched = cursor.fetchmany(max_rows + 1)
        columns = [str(description[0]).upper() for description in cursor.description]
    except Exception as exc:  # noqa: BLE001 - the driver's text is dropped by design
        failure = _fail("execute", exc, QueryFailed())
    if failure is not None:
        raise failure
    if len(set(columns)) != len(columns):
        raise QueryFailed(errors.DUPLICATE_COLUMNS)
    truncated = len(fetched) > max_rows
    rows = _rows(columns, fetched[:max_rows])
    return QueryResult(columns, rows, len(rows), truncated, "max_rows" if truncated else None,
                       int((time.monotonic() - started) * 1000))


def execute(
    sql: str,
    *,
    database: str,
    schema: str,
    max_rows: int = DEFAULT_ROWS,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = MAX_BYTES,
    settings: Optional[Settings] = None,
    connect: Optional[Connect] = None,
) -> QueryResult:
    """Run ``sql`` and return the rows with the truncation flags.

    Every argument is checked, and the SQL is checked to be one read-only statement, before
    any connection is opened. Rows are dicts with UPPER-CASE column names. Raises a
    :class:`~backbone_runner.errors.RunnerError` with fixed text.
    """
    max_rows = _whole_number(max_rows, 1, MAX_ROWS, errors.BAD_ROW_CAP)
    max_bytes = _whole_number(max_bytes, 1, MAX_BYTES, errors.BAD_BYTE_CAP)
    timeout_seconds = _whole_number(timeout_seconds, 1, MAX_TIMEOUT_SECONDS,
                                    errors.BAD_TIMEOUT)
    database_sql = _identifier_sql(database, errors.BAD_DATABASE)
    schema_sql = _identifier_sql(schema, errors.BAD_SCHEMA)
    try:
        statement = _statement(sql, max_rows)
    except RefusedStatement:
        logger.info("query refused")
        raise
    settings = settings if settings is not None else Settings.from_env()
    connection = _open(settings, connect or connect_snowflake)
    try:
        cursor = _cursor(connection)
        try:
            _prepare_session(cursor, timeout_seconds, database_sql, schema_sql)
            result = _fetch(cursor, statement, max_rows)
        finally:
            _close_quietly(cursor, "close_cursor")
    finally:
        _close_quietly(connection, "close_connection")
    result = _cut_to_bytes(result, max_bytes)
    logger.info("query ok rows=%d truncated=%s ms=%d", result.row_count,
                result.truncated, result.execution_time_ms)
    return result


def _cut_to_bytes(result: QueryResult, max_bytes: int) -> QueryResult:
    kept = _within_byte_cap(result.rows, max_bytes)
    if len(kept) == len(result.rows):
        return result
    return QueryResult(result.columns, kept, len(kept), True, "byte_cap",
                       result.execution_time_ms)


def run_query(
    sql: str,
    *,
    database: str,
    schema: str,
    max_rows: int = DEFAULT_ROWS,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = MAX_BYTES,
    allow_truncated: bool = False,
    settings: Optional[Settings] = None,
    connect: Optional[Connect] = None,
) -> List[Dict[str, Any]]:
    """Run ``sql`` and return its rows as dicts with UPPER-CASE column names.

    A result cut by the row or byte cap raises :class:`ResultTruncated` unless
    ``allow_truncated``: a pack that reads half a table would report wrong numbers.
    """
    result = execute(sql, database=database, schema=schema, max_rows=max_rows,
                     timeout_seconds=timeout_seconds, max_bytes=max_bytes,
                     settings=settings, connect=connect)
    if result.truncated and not allow_truncated:
        raise ResultTruncated()
    return result.rows

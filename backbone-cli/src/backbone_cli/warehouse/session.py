"""One guarded Snowflake session, on backbone-runner's ``execute``.

The runner checks each statement before it connects, and drops every driver message. This
module gives it a connection that stays open between statements (a single sign-on login
opens a browser, so one per statement is no use), and keeps the driver's error NUMBER, which
names no SQL, account or value.
"""
import contextlib
import io
import sys
from typing import Any, Optional

from backbone_cli.warehouse import names
from backbone_cli.warehouse.store import SSO, LocalConnection
from backbone_runner import (  # noqa: F401 - the errors are re-exported for callers
    ConnectionFailed,
    QueryFailed,
    QueryResult,
    RefusedStatement,
    RunnerError,
    Settings,
    execute,
)
from backbone_runner.connect import connect_snowflake, quiet_driver_logs

#: A person has to finish in the browser.
SIGN_ON_TIMEOUT_SECONDS = 120
APPLICATION = "backbone-warehouse"
ONE_ROLE_SQL = "USE SECONDARY ROLES NONE"
DEFAULT_ROWS = 500
DEFAULT_TIMEOUT_SECONDS = 30
#: The rows of one answer, as JSON: they go into an agent's context.
MAX_BYTES = 200_000
#: Driver error numbers that mean the session or the login is gone, not the statement.
_LOST_SESSION = (range(250_000, 260_000), range(390_000, 400_000))


def connect_single_sign_on(settings: Settings) -> Any:
    """Sign in through the browser. No token is cached: it would outlive this process."""
    import snowflake.connector

    quiet_driver_logs()
    try:
        return snowflake.connector.connect(
            account=settings.account, user=settings.user, role=settings.role,
            warehouse=settings.warehouse, authenticator="externalbrowser",
            client_store_temporary_credential=False,
            login_timeout=SIGN_ON_TIMEOUT_SECONDS, application=APPLICATION,
        )
    finally:
        quiet_driver_logs()


@contextlib.contextmanager
def _no_stdin():
    """An empty stdin while signing in: ``input()`` ends at once instead of taking the
    client's next MCP message. The MCP reader holds its own handle and is not affected."""
    stdin, sys.stdin = sys.stdin, io.StringIO()
    try:
        yield
    finally:
        sys.stdin = stdin


def _only_the_named_role(connection: Any) -> Any:
    """``connection`` with its secondary roles off, or closed and the error raised.

    A Snowflake user can have every role they hold switched on at login, ACCOUNTADMIN too,
    whatever role was asked for. This runs first on every connection, so the named role is
    all a statement gets. It is our own fixed text, so it does not pass the runner's guard.
    """
    try:
        cursor = connection.cursor()
        cursor.execute(ONE_ROLE_SQL)
        cursor.close()
    except BaseException:
        with contextlib.suppress(Exception):  # the first error is the one to report
            connection.close()
        raise
    return connection


class _Cursor:
    """The driver's cursor, telling the session about each error before the runner drops it."""

    def __init__(self, session: "Session", cursor: Any) -> None:
        self._session, self._cursor = session, cursor

    @property
    def description(self) -> Any:
        return self._cursor.description

    def execute(self, sql: str) -> Any:
        with self._session.noting_errors():
            return self._cursor.execute(sql)

    def fetchmany(self, size: int) -> Any:
        with self._session.noting_errors():
            return self._cursor.fetchmany(size)

    def close(self) -> None:
        self._cursor.close()


class _Borrowed:
    """The session's connection as the runner sees it: closing it keeps it open."""

    def __init__(self, session: "Session", connection: Any) -> None:
        self._session, self._connection = session, connection

    def cursor(self) -> _Cursor:
        with self._session.noting_errors():
            return _Cursor(self._session, self._connection.cursor())

    def close(self) -> None:
        """The session owns the connection and closes it."""


class Session:
    """Runs one read-only statement at a time for one tenant."""

    def __init__(self, record: LocalConnection) -> None:
        self._record = record
        self._connection: Any = None
        self._lost = False
        #: The driver's number for the last statement's error, else None.
        self.error_number: Optional[int] = None

    def execute(self, sql: str, database: str, schema: str, *, max_rows: int = DEFAULT_ROWS,
                timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
                max_bytes: int = MAX_BYTES) -> QueryResult:
        """Run ``sql`` with ``database`` and ``schema`` (parsed names) as its context.

        Raises a ``RunnerError`` with fixed text; :attr:`error_number` then says more.
        """
        self.error_number, self._lost = None, False
        try:
            return execute(
                sql, database=names.quoted(database), schema=names.quoted(schema),
                max_rows=max_rows, timeout_seconds=timeout_seconds, max_bytes=max_bytes,
                settings=self._settings(), connect=self._borrow)
        finally:
            if self._lost:
                self.close()  # the next statement signs in again

    def close(self) -> None:
        connection, self._connection = self._connection, None
        if connection is None:
            return
        # A driver error while closing says nothing useful, and its text must not be shown.
        with contextlib.suppress(Exception):
            connection.close()

    @contextlib.contextmanager
    def noting_errors(self):
        try:
            yield
        except Exception as exc:
            number = getattr(exc, "errno", None)
            known = isinstance(number, int) and number > 0
            self.error_number = number if known else None
            # The driver raises ProgrammingError for a statement it rejects, and the session
            # lives on. Matched by name: importing the driver's class would load the driver.
            self._lost = type(exc).__name__ != "ProgrammingError" or (
                known and any(number in lost for lost in _LOST_SESSION))
            raise

    def _settings(self) -> Settings:
        record = self._record
        return Settings(account=record.account, user=record.user, role=record.role,
                        warehouse=record.warehouse, private_key=record.private_key,
                        passphrase=record.passphrase)

    def _borrow(self, settings: Settings) -> _Borrowed:
        if self._connection is None:
            opener = connect_single_sign_on if self._record.auth == SSO else connect_snowflake
            # The driver prints to stdout while signing in, and with no browser it reads a
            # pasted URL from stdin: both are the MCP channel. It gets stderr and no input.
            with self.noting_errors(), contextlib.redirect_stdout(sys.stderr), _no_stdin():
                self._connection = _only_the_named_role(opener(settings))
        return _Borrowed(self, self._connection)

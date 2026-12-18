"""Trying a Snowflake login before it is stored, and saying what its role can reach.

A problem stops the command. A role that can do more than read is only a warning: whoever
runs the command may hold no better role, and the runner's guard still refuses writes. The
boundary is a role that can only read, so the warning says what this one has beyond that.
"""
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple

from backbone_cli.warehouse import names
from backbone_cli.warehouse.session import ConnectionFailed, RunnerError, Session
from backbone_cli.warehouse.store import LocalConnection

ADMIN_ROLES = frozenset({"ACCOUNTADMIN", "SYSADMIN", "SECURITYADMIN", "ORGADMIN",
                         "USERADMIN"})
READ_PRIVILEGES = frozenset({"USAGE", "SELECT", "REFERENCES", "MONITOR"})
#: Every user holds PUBLIC, so its grants are part of any role's reach.
PUBLIC = "PUBLIC"
#: Roles whose grants are read, through inheritance.
MAX_ROLES = 25
#: The runner's own ceilings: a role can hold thousands of grants.
GRANT_ROWS, GRANT_BYTES = 10_000, 1_000_000
_PRIVILEGE = re.compile(r"[A-Z][A-Z_ ]{0,60}")
_MAX_NAMED = 10

SECONDARY_ON = ("This login keeps its secondary roles on, so --role would not limit it.")
SECONDARY_UNKNOWN = "Could not confirm that this login's secondary roles are off."
UNREAD = ("Some of the role's grants could not be read, so what it can do is not fully "
          "known.")


class LoginProblem(Exception):
    """Why the login cannot be used: fixed text, the user's own names, an error number."""


@dataclass
class _Reach:
    """What a role holds beyond reading."""

    privileges: Set[str]
    admin_roles: Set[str]
    unread: bool = False

    def warnings(self) -> List[str]:
        found = []
        if self.admin_roles:
            found.append("The role inherits an administrator role: "
                         f"{', '.join(sorted(self.admin_roles))}.")
        if self.privileges:
            named = sorted(self.privileges)
            more = " and more" if len(named) > _MAX_NAMED else ""
            found.append("The role can do more than read: "
                         f"{', '.join(named[:_MAX_NAMED])}{more}.")
        if self.unread:
            found.append(UNREAD)
        return found


def _try(session: Session, what: str, sql: str, source: Tuple[str, str]) -> List[Dict[str, Any]]:
    """The rows of one check; ``what`` is blamed only when the login itself worked."""
    try:
        return session.execute(sql, *source).rows
    except RunnerError as exc:
        number = f" (Snowflake error {session.error_number})" if session.error_number else ""
        where = "could not sign in: " if isinstance(exc, ConnectionFailed) else f"{what}: "
        problem = LoginProblem(f"{where}{exc.message}{number}")
    raise problem


def _secondary_roles_warning(session: Session, source: Tuple[str, str]) -> List[str]:
    rows = _try(session, "secondary roles", "SELECT CURRENT_SECONDARY_ROLES() AS SECONDARY_ROLES",
                source)
    try:
        roles = json.loads(rows[0]["SECONDARY_ROLES"])["roles"]
    except (IndexError, KeyError, TypeError, ValueError):
        return [SECONDARY_UNKNOWN]
    if roles:
        raise LoginProblem(SECONDARY_ON)
    return []


def _grants(session: Session, role: str, source: Tuple[str, str]) -> Optional[List[Dict[str, Any]]]:
    """The role's own grants, or None when they cannot all be read."""
    try:
        result = session.execute(f"SHOW GRANTS TO ROLE {names.quoted(role)}", *source,
                                 max_rows=GRANT_ROWS, max_bytes=GRANT_BYTES)
    except RunnerError:
        return None
    complete = all({"PRIVILEGE", "GRANTED_ON", "NAME"} <= row.keys() for row in result.rows)
    return result.rows if complete and not result.truncated else None


def _note_grant(reach: _Reach, grant: Dict[str, Any], pending: List[str]) -> None:
    kind, privilege = str(grant["GRANTED_ON"]), str(grant["PRIVILEGE"])
    if kind == "ROLE" and privilege == "USAGE":
        inherited = names.from_snowflake(str(grant["NAME"]))
        if inherited is None:
            reach.unread = True
        elif inherited in ADMIN_ROLES:
            reach.admin_roles.add(inherited)
        else:
            pending.append(inherited)
    elif kind == "DATABASE_ROLE":
        reach.unread = True  # its grants need another statement; say so rather than guess
    elif privilege not in READ_PRIVILEGES:
        known = _PRIVILEGE.fullmatch(privilege)
        reach.privileges.add(privilege if known else "an unrecognised privilege")


def _reach(session: Session, role: str, source: Tuple[str, str]) -> _Reach:
    reach, pending, seen = _Reach(set(), set()), [role, PUBLIC], set()
    while pending and len(seen) < MAX_ROLES:
        current = pending.pop(0)
        if current in seen:
            continue
        seen.add(current)
        grants = _grants(session, current, source)
        if grants is None:
            reach.unread = True
            continue
        for grant in grants:
            _note_grant(reach, grant, pending)
    reach.unread = reach.unread or bool(set(pending) - seen)
    return reach


def check(record: LocalConnection, sources: Tuple[Tuple[str, str], ...]) -> List[str]:
    """Warnings about the login, or raise :class:`LoginProblem` when it cannot be used.

    It must open each of ``sources`` and read the DEV database's table list.
    """
    assert sources, "a login is always tried against at least one source schema"
    session = Session(record)
    try:
        for source in sources:
            _try(session, ".".join(source), "SELECT 1 AS OK", source)
        dev = record.dev_database
        _try(session, f"the DEV database {dev}",
             f"SELECT COUNT(*) AS N FROM {names.quoted(dev)}.INFORMATION_SCHEMA.TABLES",
             (dev, "INFORMATION_SCHEMA"))
        return [*_secondary_roles_warning(session, sources[0]),
                *_reach(session, record.role, sources[0]).warnings()]
    finally:
        session.close()

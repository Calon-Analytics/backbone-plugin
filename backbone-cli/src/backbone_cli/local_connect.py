"""`backbone connect --local <tid>`: a Snowflake login that stays on this computer (BB-1804).

It calls Backbone for nothing. The order matters: the credential store is checked before the
key file is read, and the login is tried before anything is stored. The source schemas and
the DEV database name are the user's own statement of what may be scanned, kept here and not
fetched, so the hosted service cannot widen a scan.
"""
import argparse
import dataclasses
import re
import sys
from typing import Callable, List, Optional, Tuple

from backbone_cli import credstore
from backbone_cli.keyfile import KeyFileError, read_key_file
from backbone_cli.warehouse import login_check, names, store

Passphrase = Callable[[str], Optional[str]]
Source = Tuple[str, str]

MAX_SOURCES = 100
_ACCOUNT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*(?:\.[A-Za-z0-9][A-Za-z0-9_-]*)*")
_ACCOUNT_SUFFIX = ".snowflakecomputing.com"
_USER = re.compile(r"[A-Za-z0-9_.@+$-]{1,255}")
#: What a full connect needs, by argparse name.
_NAMES = ("account", "user", "warehouse", "role", "dev_database")
#: Flags of the hosted connect: they mean nothing here, so they are refused, not ignored.
_HOSTED_ONLY = ("tenant", "database", "url", "allow_host")

BAD_SOURCE = ("each --source-schema must be DATABASE.SCHEMA (put a name in double quotes to "
              "keep its case)")
DEV_SOURCE = ("the DEV database cannot be a source: Backbone builds there, so it is never "
              "scanned")
ADMIN_ROLE = ("--role is an administrator role; use a read-only role, as this login only "
              "reads")
USE_A_READING_ROLE = ("A dedicated read-only role is recommended: the role is what limits this "
                      "login.")


class Refused(Exception):
    """The command's arguments cannot be used. The message is fixed text and flag names."""


def add_schema_command(tenant: str) -> str:
    """The command that declares one more source schema, for a refusal to quote."""
    return f"backbone connect --local {tenant} --source-schema DATABASE.SCHEMA"


def _flag(name: str) -> str:
    return "--" + name.replace("_", "-")


def _given(ns: argparse.Namespace, fields: Tuple[str, ...]) -> List[str]:
    return [_flag(name) for name in fields if getattr(ns, name) is not None]


def _sources(ns: argparse.Namespace, dev_database: str) -> Tuple[Source, ...]:
    parsed = [names.parse_source(text) for text in ns.source_schema or []]
    if not parsed or any(source is None for source in parsed):
        raise Refused(BAD_SOURCE)
    if any(names.same_name(database, dev_database) for database, _ in parsed):
        raise Refused(DEV_SOURCE)
    return tuple(dict.fromkeys(parsed))


def _name(ns: argparse.Namespace, field: str) -> str:
    name = names.parse_name(getattr(ns, field))
    if name is None:
        raise Refused(f"{_flag(field)} is not a Snowflake name")
    return name


def _account(text: str) -> str:
    """The account identifier, also from the account's own URL."""
    identifier = text.strip().removeprefix("https://").rstrip("/")
    identifier = identifier.removesuffix(_ACCOUNT_SUFFIX)
    if len(identifier) > 255 or not _ACCOUNT.fullmatch(identifier):
        raise Refused("--account is not a Snowflake account identifier")
    return identifier


def _new_record(ns: argparse.Namespace, tenant: str) -> store.LocalConnection:
    """The record the flags describe, with no key yet."""
    missing = [_flag(name) for name in _NAMES if getattr(ns, name) is None]
    if missing:
        raise Refused("a local connection also needs " + ", ".join(missing))
    if bool(ns.key) == bool(ns.sso):
        raise Refused("give exactly one of --sso (your own Snowflake user) and --key FILE "
                      "(a read-only service user)")
    if not _USER.fullmatch(ns.user):
        raise Refused("--user is not a Snowflake user name")
    role, dev_database = _name(ns, "role"), _name(ns, "dev_database")
    if role.upper() in login_check.ADMIN_ROLES:
        raise Refused(ADMIN_ROLE)
    return store.LocalConnection(
        tenant=tenant, account=_account(ns.account), user=ns.user, role=role,
        warehouse=_name(ns, "warehouse"), dev_database=dev_database,
        sources=_sources(ns, dev_database), auth=store.SSO if ns.sso else store.KEY)


def _with_key(record: store.LocalConnection, path: str,
              passphrase: Passphrase) -> store.LocalConnection:
    pem = read_key_file(path)
    return dataclasses.replace(record, private_key=pem, passphrase=passphrase(pem))


def _store_if_it_works(record: store.LocalConnection, to_check: Tuple[Source, ...]) -> int:
    if len(record.sources) > MAX_SOURCES:
        raise Refused(f"at most {MAX_SOURCES} source schemas can be declared")
    try:
        warnings = login_check.check(record, to_check)
    except login_check.LoginProblem as exc:
        print(f"error: {exc} Nothing was stored.", file=sys.stderr)
        return 1
    store.save(record)
    declared = ", ".join(f"{database}.{schema}" for database, schema in record.sources)
    print(f"connected locally: {record.tenant}. Source schemas: {declared}. "
          "The login stays in this computer's credential store.")
    for warning in warnings:
        print(f"warning: {warning} {USE_A_READING_ROLE}", file=sys.stderr)
    return 0


def _add_sources(ns: argparse.Namespace, tenant: str) -> int:
    record = store.load(tenant)
    if record is None:
        raise Refused(f"{tenant} is not connected on this computer yet; give all the "
                      "connection options")
    added = _sources(ns, record.dev_database)
    merged = tuple(dict.fromkeys((*record.sources, *added)))
    return _store_if_it_works(dataclasses.replace(record, sources=merged), added)


def _remove(tenant: str) -> int:
    if store.delete(tenant):
        print(f"{tenant}: the Snowflake login is removed from this computer.")
    else:
        print(f"{tenant} is not connected on this computer: nothing to remove.")
    return 0


def _run(ns: argparse.Namespace, tenant: str, passphrase: Passphrase) -> int:
    unused = _given(ns, _HOSTED_ONLY)
    if unused:
        raise Refused(f"{', '.join(unused)} cannot be used with --local, which sends nothing "
                      "to Backbone")
    described = _given(ns, (*_NAMES, "key")) or ns.sso
    if ns.remove and (described or ns.source_schema):
        raise Refused("--remove takes no other option")
    credstore.ensure_local_available()  # before the key file is opened
    if ns.remove:
        return _remove(tenant)
    if not described and ns.source_schema:
        return _add_sources(ns, tenant)
    record = _new_record(ns, tenant)
    if ns.key:
        record = _with_key(record, ns.key, passphrase)
    return _store_if_it_works(record, record.sources)


def run(ns: argparse.Namespace, tenant: str, passphrase: Passphrase) -> int:
    """The command. ``tenant`` is a checked tenant ID."""
    try:
        return _run(ns, tenant.upper(), passphrase)
    except (Refused, KeyFileError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

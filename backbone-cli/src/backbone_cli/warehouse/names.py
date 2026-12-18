"""Snowflake names as the user types them, and as SQL takes them.

A plain name folds to upper case, as Snowflake folds it; a name in double quotes keeps its
case. No accepted name holds a quote, a dot or a control character, so :func:`quoted` is
always one identifier and a name is always safe inside a string literal.
"""
import re
from typing import Optional, Tuple

#: The runner takes 255 characters including the two quotes.
MAX_NAME_CHARS = 253

#: A Backbone tenant ID, as a command or a tool may be given it.
TENANT_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{2,49}")

_PLAIN = r"[A-Za-z_][A-Za-z0-9_$]*"
_IN_QUOTES = r'"[A-Za-z0-9_$ -]+"'
_NAME = re.compile(f"(?:{_PLAIN}|{_IN_QUOTES})")
_SOURCE = re.compile(f"({_PLAIN}|{_IN_QUOTES})\\.({_PLAIN}|{_IN_QUOTES})")


def parse_name(text: str) -> Optional[str]:
    """The name Snowflake stores for ``text``, or None when it is not one name."""
    if not _NAME.fullmatch(text):
        return None
    name = text[1:-1] if text.startswith('"') else text.upper()
    return name if len(name) <= MAX_NAME_CHARS else None


def parse_source(text: str) -> Optional[Tuple[str, str]]:
    """``(database, schema)`` for ``DATABASE.SCHEMA``, or None."""
    match = _SOURCE.fullmatch(text)
    if match is None:
        return None
    database, schema = parse_name(match.group(1)), parse_name(match.group(2))
    return (database, schema) if database and schema else None


def quoted(name: str) -> str:
    """``name``, already parsed, as a quoted identifier."""
    return f'"{name}"'


def from_snowflake(stored: str) -> Optional[str]:
    """``stored``, a name read from the warehouse, or None when :func:`quoted` cannot take it."""
    return parse_name(f'"{stored}"')


def literal(name: str) -> str:
    """``name``, already parsed, as a string literal: it holds no quote or backslash."""
    return f"'{name}'"


def text_literal(text: str) -> str:
    """Any text as a string literal. Snowflake reads both ``''`` and backslash escapes."""
    escaped = text.replace("\\", "\\\\").replace("'", "''")
    return f"'{escaped}'"


def shown(name: str) -> str:
    """``name`` as a user would type it: in quotes only when folding would change it."""
    return name if re.fullmatch(_PLAIN, name) and name == name.upper() else quoted(name)


def same_name(one: str, other: str) -> bool:
    """Whether two names differ at most by case: the safe reading for a refusal."""
    return one.casefold() == other.casefold()

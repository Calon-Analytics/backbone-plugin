"""A server-side row limit on caller SQL. Pure, standard library only.

Copied from the Backbone backend's ``sql_row_limit`` (BB-1439) so this package stands alone.
Without it Snowflake would run a whole ``SELECT *`` over a large table and spend its credits
in full, though only ``max_rows + 1`` rows are fetched. A SELECT or WITH statement is
therefore sent under ``LIMIT``.

The LIMIT is appended in place when the statement has no top-level row clause of its own.
Snowflake does not promise that an inner ORDER BY survives ``SELECT * FROM (...) LIMIT n``,
so a wrap could return the right count in the wrong order; an appended LIMIT applies to the
ordered result. A statement whose own top-level LIMIT clause is complete (``LIMIT k``, then
nothing, a comment or a plain ``OFFSET m``) runs as written when ``k <= n``, and with ``k``
lowered to ``n`` in place otherwise. Anything else is wrapped as a subquery. SHOW, DESCRIBE
and EXPLAIN cannot be a subquery and run as written.
"""
import re
from typing import List, Optional, Tuple

from backbone_runner.readonly import (
    _BLANKED,
    _pieces,
    _top_level,
    code_only,
    first_keyword,
    without_terminators,
)

#: The statements a LIMIT can bound.
_WRAPPABLE = frozenset({"SELECT", "WITH"})
#: Top-level words that already shape how many rows come back.
_ROW_CLAUSES = frozenset({"LIMIT", "FETCH", "OFFSET", "TOP"})
_LIMIT = "LIMIT"
#: A word, a number (kept whole, so ``5.0`` is not read as ``5``), a blanked quote, a bracket.
#: Digits are ASCII only (``[0-9]``), as Snowflake reads them: ``５`` is not a number here.
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*|[0-9][0-9.]*(?:[eE][+-]?[0-9]+)?|''|[(),]")
#: A LIMIT number longer than this is over any cap: it is wrapped, never read with int()
#: (which refuses more than 4,300 digits). 18 digits still fit a signed 64-bit integer.
_MAX_LIMIT_DIGITS = 18
#: A complete own LIMIT clause at the end of the code: the number, then nothing (comments
#: are blanked to spaces) or a plain ``OFFSET <int>``. Anything else after it is wrapped.
_WHOLE_LIMIT = re.compile(
    r"\bLIMIT\s+([0-9]+)(?:\s+OFFSET\s+[0-9]+)?\s*\Z", re.IGNORECASE | re.ASCII
)


def _balanced(tokens: List[str]) -> bool:
    """True when no ``)`` closes a bracket that was never opened, and every one closes."""
    depth = 0
    for piece in tokens:
        depth += {"(": 1, ")": -1}.get(piece, 0)
        if depth < 0:
            return False
    return depth == 0


def _top_level_words(code: str) -> Optional[List[str]]:
    """The upper-cased top-level tokens of ``code``, or None when it cannot be read flat:
    it opens with a bracket, or its brackets do not balance.
    """
    tokens = _TOKEN.findall(code)
    if code.lstrip().startswith("(") or not _balanced(tokens):
        return None
    return [piece.upper() for piece in _top_level(tokens)]


def _code_with_origins(body: str) -> Tuple[str, List[int]]:
    """:func:`code_only` of ``body``, and for each of its characters the index in ``body``
    it came from (a blanked comment or quoted run maps to where that run starts).
    """
    code: List[str] = []
    origins: List[int] = []
    start = 0
    for kind, text in _pieces(body):
        shown = _BLANKED.get(kind, text)
        code.append(shown)
        origins.extend([start] * len(shown))
        start += len(text)
    return "".join(code), origins


def _own_limit_span(body: str, words: List[str]) -> Optional[Tuple[int, int, int]]:
    """``(k, start, end)`` for the number of the statement's one complete top-level LIMIT
    clause, as indices into ``body``; None when it has no such clause.

    The clause ends the code, so it cannot sit inside brackets: it is the top-level one.
    A number longer than :data:`_MAX_LIMIT_DIGITS` gives None too, so it goes to the wrap.
    """
    if words.count(_LIMIT) != 1:
        return None
    code, origins = _code_with_origins(body)
    match = _WHOLE_LIMIT.search(code)
    if match is None or len(match.group(1)) > _MAX_LIMIT_DIGITS:
        return None
    # The digits are code characters, each mapped to where it was written.
    return int(match.group(1)), origins[match.start(1)], origins[match.end(1) - 1] + 1


def _wrapped(body: str, limit: int) -> str:
    """The fallback: ``body`` as a subquery under ``LIMIT``.

    The body sits on its own lines, so a trailing ``--`` comment ends before the closing
    bracket.
    """
    return (f"SELECT * FROM (\n{body}\n) "  # noqa: S608 - body passed validate_sql_readonly
            f"LIMIT {limit}")


def row_limited_sql(sql: str, limit: int) -> str:
    """``sql`` as Snowflake should run it: a SELECT or WITH bounded by ``LIMIT limit``.

    Call only after :func:`backbone_runner.readonly.validate_sql_readonly`, which leaves a
    terminator only at the end; every branch drops it. With no top-level LIMIT, FETCH,
    OFFSET or TOP, ``\\nLIMIT limit`` is appended (on its own line, so a trailing ``--``
    comment cannot swallow it). With one complete top-level ``LIMIT k [OFFSET m]`` clause
    the statement runs as written when ``k <= limit``, and with ``k`` replaced by ``limit``
    in place otherwise, keeping its ORDER BY. Anything else, including an incomplete LIMIT
    clause or a statement that opens with a bracket, is wrapped (:func:`_wrapped`). SHOW,
    DESCRIBE and EXPLAIN are returned unchanged.
    """
    if first_keyword(sql) not in _WRAPPABLE:
        return sql
    limit = int(limit)
    body = without_terminators(sql).strip()
    try:
        words = _top_level_words(code_only(body))
    except ValueError:
        words = None  # unreadable brackets: Snowflake refuses the statement either way
    if words is None:
        return _wrapped(body, limit)
    if not _ROW_CLAUSES.intersection(words):
        return f"{body}\nLIMIT {limit}"
    own = _own_limit_span(body, words)
    if own is None:
        return _wrapped(body, limit)
    k, start, end = own
    return body if k <= limit else f"{body[:start]}{limit}{body[end:]}"

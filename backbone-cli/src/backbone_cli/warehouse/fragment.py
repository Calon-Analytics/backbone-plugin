"""A piece of SQL the caller wrote, a filter or a key expression, as one bracketed expression.

The runner's guard checks the whole statement. This checks the piece on its own, so that it
cannot close the bracket it is put in, or comment out what follows, and so change what is
measured while the statement stays one valid SELECT.
"""
from backbone_cli.warehouse.call import Refusal
from backbone_runner.readonly import code_only

MAX_CHARS = 10_000


def _is_whole(code: str) -> bool:
    """Whether ``code`` is one piece: something, with no terminator, pipe or stray bracket."""
    depth = 0
    for char in code:
        depth += {"(": 1, ")": -1}.get(char, 0)
        if depth < 0:
            return False
    return bool(code.strip()) and depth == 0 and ";" not in code and "->>" not in code


def bracketed(text: str, argument: str) -> str:
    """``text`` in brackets, on lines of its own so that a ``--`` comment ends with it."""
    try:
        whole = len(text) <= MAX_CHARS and _is_whole(code_only(text))
    except ValueError:  # an unclosed quote or comment
        whole = False
    if not whole:
        raise Refusal("invalid_argument", f"{argument} must be one complete SQL expression of "
                      f"at most {MAX_CHARS} characters, with its quotes, comments and brackets "
                      "closed and no semicolon.")
    return f"(\n{text}\n)"


def where(filter_sql: str) -> str:
    """The WHERE clause for an optional filter, else nothing."""
    return f" WHERE {bracketed(filter_sql, 'filter_sql')}" if filter_sql.strip() else ""

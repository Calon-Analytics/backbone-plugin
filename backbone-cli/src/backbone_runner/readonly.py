"""The read-only check on caller SQL. Pure, standard library only.

Copied from the Backbone backend's ``sql_readonly`` (BB-1218, BB-1439, BB-1509) so this
package stands alone; it must not import the backend. An allow-list on the first keyword,
after comments are removed, because a deny-list anchored at the start of the text passed
``/* x */ DROP TABLE T``. This is a guard on the statement, not a privilege boundary: a
dedicated read-only Snowflake role is the real boundary.

BB-1887: the guard never reads SQL more permissively than Snowflake. Where it cannot be sure
how Snowflake splits the text into code, comments and quoted runs, it refuses the statement.

Every message here is fixed text: none echoes the SQL.
"""
import re
from typing import Iterator, List, Tuple

_ALLOWED_FIRST_WORDS = frozenset({"SELECT", "WITH", "SHOW", "DESCRIBE", "DESC", "EXPLAIN"})
_FIRST_WORD = re.compile(r"[\s(]*([A-Za-z_]+)")
#: The delimiters that open a quoted run, and what closes each. ``$$`` is Snowflake's.
_QUOTES = {"'": "'", '"': '"', "$$": "$$"}
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*|''|[(),]")
#: A character an unquoted identifier continues with: ``$$`` after one opens no quote.
_WORD_CHAR = re.compile(r"[A-Za-z0-9_$]")
#: What an unquoted identifier starts with. A run of word characters that starts with a
#: digit or ``$`` is a number or ``$1``, which no identifier rule continues with ``$$``.
_WORD_START = re.compile(r"[A-Za-z_]")
#: The characters that surely end a word: ASCII whitespace and punctuation. ``$$`` opens a
#: quote only after one of these, a comment, a quoted run or the start of the text.
_WORD_END = re.compile(r"[ \t\r\n!-#%-/:-@\[-^`{-~]")
#: ``1$$``, ``$1$$`` or ``é$$``: the scanner cannot tell a quote from code there, so it refuses.
_UNCLEAR_DOLLARS = ("The SQL has $$ straight after a number or a special character; "
                    "put a space before it, or replace a non-ASCII character (such as a "
                    "non-breaking space) before it.")
_LINE_COMMENT_BREAK = ("The SQL has a line comment with a carriage return or another unusual "
                       "line break in it; end its lines with a newline.")
_NESTED_COMMENT = ("The SQL has a comment inside a comment; "
                   "remove the /* inside it, or use -- comments.")
#: An unquoted stage path can hold ``//``, ``--``, ``/*`` or a quote character as plain text.
_STAGE_OPENER = ("The SQL has a comment or a quote inside an unquoted stage name or path; "
                 "put a space before it, or put the whole path in single quotes.")
#: A quoted name that can be part of an unquoted stage reference. It holds nothing that could
#: end the reference or open a comment or quote, so it hides nothing if its ``"`` are plain.
_STAGE_PART = re.compile(r'"\w+(?:[.-]\w+)*"(?!")')
#: In a prefixed literal (``X'41'``) a backslash may not escape the quote after it.
_PREFIXED_BACKSLASH = ("The SQL has a string with a backslash straight after a word; "
                       "put a space before the string, or replace a non-ASCII character (such "
                       "as a non-breaking space) before it.")
#: Where the scanner is in an unquoted stage reference, which only whitespace surely ends.
_NO_STAGE, _STAGE_NAME, _STAGE_PATH = range(3)
#: Never allowed as a code piece in a WITH statement, which can hold its own procedure.
_WRITING_WORDS = frozenset({"PROCEDURE", "CALL", "DELETE", "INSERT", "UPDATE", "MERGE"})
_READ_MAIN = "SELECT"
#: Snowflake's flow operator: what follows it is a whole further statement.
_PIPE = "->>"
_PROHIBITED = "Only SELECT queries are allowed. Detected prohibited statement type."
_GROUP = "("
#: Every message this module raises. The runner passes one of these on and replaces any other
#: text, so an unexpected ValueError can never carry the caller's SQL into an error.
FIXED_MESSAGES = frozenset({
    "Empty SQL query.",
    _PROHIBITED,
    "Multi-statement queries are not allowed.",
    "Piped statements are not allowed.",
    "The SQL has an unclosed comment.",
    "The SQL has an unclosed quote.",
    "The SQL has an unclosed bracket.",
    _UNCLEAR_DOLLARS,
    _LINE_COMMENT_BREAK,
    _NESTED_COMMENT,
    _STAGE_OPENER,
    _PREFIXED_BACKSLASH,
})


def _end_of_comment(sql: str, start: int) -> int:
    r"""The index after the comment opening at ``start``, or ``start`` if none opens.

    A line comment ends at ``\n`` (or ``\r\n``). One holding any other line break is refused,
    as is a ``/*`` inside a block comment: each has two readings, and either can hide code.
    """
    if sql.startswith("--", start) or sql.startswith("//", start):
        newline = sql.find("\n", start)
        end = len(sql) if newline < 0 else newline
        if len(sql[start:end].splitlines()) > 1:
            raise ValueError(_LINE_COMMENT_BREAK)
        return end
    if sql.startswith("/*", start):
        close = sql.find("*/", start + 2)
        if close < 0:
            raise ValueError("The SQL has an unclosed comment.")
        if sql.find("/*", start + 2, close + 1) >= 0:  # the * of */ can also open a /*
            raise ValueError(_NESTED_COMMENT)
        return close + 2
    return start


def _end_of_quoted(sql: str, start: int, opener: str) -> int:
    """The index after the quoted run. A doubled quote stays inside it, as does a backslashed
    one in a string: Snowflake gives a backslash no meaning in a ``"`` identifier.
    """
    closer = _QUOTES[opener]
    position = start + len(opener)
    while position < len(sql):
        if opener == "'" and sql[position] == "\\":
            position += 2
        elif not sql.startswith(closer, position):
            position += 1
        elif opener != "$$" and sql.startswith(closer, position + 1):
            position += 2
        else:
            return position + len(closer)
    raise ValueError("The SQL has an unclosed quote.")


def _opening_quote(sql: str, position: int, in_word: bool = False) -> str:
    """The quote opening at ``position``, or ``""``.

    ``$$`` opens a run only at a token boundary. Inside a word (``a$$b``, where
    ``in_word``) it is part of the identifier, as Snowflake reads it.
    """
    for opener in _QUOTES:
        if sql.startswith(opener, position) and not (in_word and opener == "$$"):
            return opener
    return ""


def _stage_after(char: str, stage: int) -> int:
    """Where the code character ``char`` leaves the scanner in a stage reference."""
    if char in " \t\r\n":
        return _NO_STAGE
    if stage == _NO_STAGE:
        return _STAGE_NAME if char == "@" else _NO_STAGE
    return _STAGE_PATH if char == "/" else stage


def _refuse_inside_a_stage(sql: str, position: int, stage: int) -> None:
    """Refuse the comment or quote opening at ``position`` inside a stage reference, unless it
    opens a plain quoted name in it (:data:`_STAGE_PART`), as in ``@"DB"."SCHEMA".%"TABLE"``.
    """
    plain_name = (position > 0 and sql[position - 1] in "@.%"
                  and _STAGE_PART.match(sql, position) is not None)
    if stage == _STAGE_PATH or (stage == _STAGE_NAME and not plain_name):
        raise ValueError(_STAGE_OPENER)


def _refuse_a_prefixed_backslash(quoted: str, after_word: bool) -> None:
    """Refuse a string holding a backslash straight after a word: ``X'\\'`` may end there."""
    if after_word and quoted.startswith("'") and "\\" in quoted:
        raise ValueError(_PREFIXED_BACKSLASH)


def _pieces(sql: str) -> Iterator[Tuple[str, str]]:
    """``(kind, text)`` for each comment, quoted run and single code character, in order.

    ``kind`` is ``"comment"``, ``"quoted"`` or ``"code"``; the texts join back to ``sql``.
    """
    position = 0
    in_word = False  # the code so far ends inside an unquoted identifier
    may_continue_word = False  # the last piece was a code character that may not end a word
    stage = _NO_STAGE
    while position < len(sql):
        if may_continue_word and not in_word and sql.startswith("$$", position):
            raise ValueError(_UNCLEAR_DOLLARS)
        after_comment = _end_of_comment(sql, position)
        opener = _opening_quote(sql, position, in_word)
        if opener or after_comment > position:
            _refuse_inside_a_stage(sql, position, stage)
        if after_comment > position:
            yield "comment", sql[position:after_comment]
            position = after_comment
        elif opener:
            end = _end_of_quoted(sql, position, opener)
            _refuse_a_prefixed_backslash(sql[position:end], may_continue_word)
            yield "quoted", sql[position:end]
            position = end
        else:
            yield "code", sql[position]
            in_word = _continues_identifier(sql[position], in_word, may_continue_word)
            may_continue_word = _WORD_END.match(sql[position]) is None
            stage = _stage_after(sql[position], stage)
            position += 1
            continue
        in_word = may_continue_word = False


def _continues_identifier(char: str, in_word: bool, may_continue_word: bool) -> bool:
    """Whether the code after ``char`` is still inside an unquoted identifier.

    Only an ASCII run that starts with a letter or ``_`` is one (Snowflake's identifier rule).
    A ``$$`` after any other run (``1``, ``$1``, ``é``, ``aé``) is refused
    (:data:`_UNCLEAR_DOLLARS`), as either reading of it, quote or code, lets the other hide
    a word.
    """
    if _WORD_CHAR.match(char) is None:
        return False
    return in_word if may_continue_word else _WORD_START.match(char) is not None


#: What :func:`code_only` puts in place of a comment and of a quoted run.
_BLANKED = {"comment": " ", "quoted": "''"}


def code_only(sql: str) -> str:
    """The SQL with comments removed and quoted runs blanked, so neither can hide a word."""
    return "".join(_BLANKED.get(kind, text) for kind, text in _pieces(sql))


def without_terminators(sql: str) -> str:
    """The SQL with every ``;`` outside comments and quoted runs removed.

    After :func:`validate_sql_readonly` only trailing ones can remain, so this drops the
    statement terminator and nothing else; comments and quoted text are kept as written.
    """
    return "".join(text for kind, text in _pieces(sql) if not (kind == "code" and text == ";"))


def first_keyword(sql: str) -> str:
    """The statement's first keyword, upper-cased, past comments and ``(``."""
    match = _FIRST_WORD.match(code_only(sql).strip())
    return match.group(1).upper() if match else ""


def _top_level(tokens: List[str]) -> List[str]:
    """The tokens outside brackets, a bracketed group reduced to ``(`` + its first word."""
    level: List[str] = []
    depth = 0
    for piece in tokens:
        if piece == "(":
            depth += 1
            if depth == 1:
                level.append(_GROUP)
        elif piece == ")":
            depth -= 1
        elif depth == 0:
            level.append(piece)
        elif level[-1] == _GROUP and piece != ",":
            level[-1] = _GROUP + piece
    if depth:
        raise ValueError("The SQL has an unclosed bracket.")
    return level


def _main_statement(level: List[str]) -> str:
    """The first word of the main statement after ``WITH [RECURSIVE] name [(..)] AS (..), ..``."""
    position = 2 if level[1:2] and level[1].upper() == "RECURSIVE" else 1
    while position < len(level):
        position += 1  # the name
        if level[position:position + 1] and level[position].startswith(_GROUP):
            position += 1  # its column list
        body = level[position + 1:position + 2]
        if level[position:position + 1] and level[position].upper() != "AS":
            return ""
        if not body or not body[0].startswith(_GROUP):
            return ""
        position += 2
        if level[position:position + 1] != [","]:
            break
        position += 1
    return level[position].lstrip(_GROUP) if position < len(level) else ""


def _refuse_a_writing_with(code: str) -> None:
    """A WITH statement reads only if its main statement is SELECT and no word can write."""
    tokens = _TOKEN.findall(code)
    start = next((i for i, t in enumerate(tokens) if t.upper() == "WITH"), None)
    if start is None:  # The first word only began with WITH.
        raise ValueError(_PROHIBITED)
    tokens = tokens[start:]
    # The brackets opened before WITH close after it: they are not part of the statement.
    while tokens and tokens[-1] == ")" and tokens.count(")") > tokens.count("("):
        tokens.pop()
    words = {piece.upper() for piece in tokens}
    if words & _WRITING_WORDS or _main_statement(_top_level(tokens)).upper() != _READ_MAIN:
        raise ValueError(_PROHIBITED)


def validate_sql_readonly(sql: str) -> None:
    """Raise ValueError unless this is one statement that starts with a reading keyword."""
    code = code_only(sql).strip()
    if not code.rstrip(";").strip():
        raise ValueError("Empty SQL query.")
    match = _FIRST_WORD.match(code)
    if not match or match.group(1).upper() not in _ALLOWED_FIRST_WORDS:
        raise ValueError(_PROHIBITED)
    if ";" in code.rstrip("; \t\r\n"):
        raise ValueError("Multi-statement queries are not allowed.")
    if _PIPE in code:
        raise ValueError("Piped statements are not allowed.")
    if match.group(1).upper() == "WITH":
        _refuse_a_writing_with(code)

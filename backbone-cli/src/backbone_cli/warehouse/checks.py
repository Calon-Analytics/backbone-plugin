"""Does this SQL compile, does this filter fit its table, do these flatten paths hold values.

The first two send EXPLAIN, so Snowflake compiles the SQL and runs nothing.
"""
from typing import Any, Dict, List, Sequence

from backbone_cli.warehouse import fragment, sources
from backbone_cli.warehouse.call import Reader, Refusal, name
from backbone_cli.warehouse.keys import count, one_row
from backbone_cli.warehouse.names import quoted
from backbone_cli.warehouse.session import QueryFailed
from backbone_runner.readonly import first_keyword, validate_sql_readonly

#: Snowflake's numbers for SQL that is wrong in itself. Any other failure (a lost session, a
#: timeout, a table the role cannot see) is an error, not a verdict on the SQL.
_WRONG_SQL = {
    904: "It names a column that does not exist.",
    979: "A column is neither grouped nor aggregated.",
    1003: "It has a syntax error.",
    1044: "A function is given the wrong type of value.",
    2140: "It calls a function that does not exist.",
}
SAMPLE_ELEMENTS = 500
MAX_PATHS = 60
MAX_PATH_CHARS = 500


def _compiled(reader: Reader, sql: str, database: str, schema: str) -> Dict[str, Any]:
    try:
        reader.read(f"EXPLAIN {sql}", database, schema)
    except QueryFailed:
        number = reader.error_number
        if number not in _WRONG_SQL:
            raise
        return {"valid": False, "reason": _WRONG_SQL[number], "snowflake_error": number}
    return {"valid": True, "reason": None, "snowflake_error": None}


def check_sql(reader: Reader, database: str, schema: str, sql: str) -> Dict[str, Any]:
    """The statement is checked before EXPLAIN is put in front: the guard passes any EXPLAIN."""
    try:
        validate_sql_readonly(sql)
        is_select = first_keyword(sql) in ("SELECT", "WITH")
    except ValueError:
        is_select = False
    if not is_select:
        raise Refusal("refused_statement", "Only one SELECT or WITH statement can be checked.")
    return _compiled(reader, sql, reader.database(database), name(schema, "schema"))


def check_filter(reader: Reader, source: str, table: str, filter_sql: str) -> Dict[str, Any]:
    at = sources.table(reader, source, table)
    condition = fragment.bracketed(filter_sql, "filter_sql")
    return {"source": at.source, "table": at.name, **_compiled(
        reader, f"SELECT 1 AS OK FROM {at.sql} WHERE {condition}", at.database, at.schema)}


def _element_path(path: str) -> str:
    """``price:amount`` as ``:"price"."amount"``: each name is quoted, as its case matters."""
    parts = [part.strip() for part in path.split(":")]
    if len(path) > MAX_PATH_CHARS or not path.isprintable() or not all(parts):
        raise Refusal("invalid_argument", "each path is the names from the element down, with "
                      "a colon between them, for example price:amount.")
    escaped = [part.replace('"', '""') for part in parts]
    return ":" + ".".join(f'"{part}"' for part in escaped)


def check_flatten(reader: Reader, source: str, table: str, array_column: str,
                  paths: Sequence[str]) -> Dict[str, Any]:
    """How many of up to 500 array elements hold a value at each path."""
    at, column = sources.table(reader, source, table), name(array_column, "array_column")
    if not 1 <= len(paths) <= MAX_PATHS:
        raise Refusal("invalid_argument", f"paths takes 1 to {MAX_PATHS} paths.")
    values = ", ".join(f"F.VALUE{_element_path(path)} AS V{index}"
                       for index, path in enumerate(paths))
    # A JSON null is a value to IS NOT NULL, and IS_NULL_VALUE tells it apart.
    counts: List[str] = [f"COUNT_IF(NOT COALESCE(IS_NULL_VALUE(V{index}), TRUE)) AS P{index}"
                         for index in range(len(paths))]
    row = one_row(
        reader,
        f"SELECT COUNT(*) AS SAMPLED, {', '.join(counts)} FROM (SELECT {values} "
        f"FROM {at.sql} AS SRC, LATERAL FLATTEN(INPUT => SRC.{quoted(column)}) AS F "
        f"LIMIT {SAMPLE_ELEMENTS})", at)
    sampled = count(row, "SAMPLED")
    return {"source": at.source, "table": at.name, "array_column": column, "sampled": sampled,
            "paths": [{"path": path, "non_null": count(row, f"P{index}")}
                      for index, path in enumerate(paths)],
            "message": None if sampled else "The array has no elements, so no path was judged."}

"""List, describe, count and query: the local versions of the hosted ``snowflake_*`` tools.

Every name in the SQL here is a parsed name (``names.parse_name``), so it holds no quote.
"""
from typing import Any, Dict

from backbone_cli.warehouse.call import Reader, Refusal, name
from backbone_cli.warehouse.names import literal, quoted
from backbone_cli.warehouse.session import QueryResult

_METADATA = "INFORMATION_SCHEMA"


def _table(result: QueryResult) -> Dict[str, Any]:
    return {"columns": result.columns, "rows": result.rows, "row_count": result.row_count,
            "truncated": result.truncated, "truncated_reason": result.truncated_reason}


def list_schemas(reader: Reader, database: str) -> Dict[str, Any]:
    db = reader.database(database)
    views = f"{quoted(db)}.{_METADATA}"
    result = reader.read(
        "SELECT s.SCHEMA_NAME, COUNT(t.TABLE_NAME) AS TABLE_COUNT "
        f"FROM {views}.SCHEMATA s "
        f"LEFT JOIN {views}.TABLES t ON t.TABLE_SCHEMA = s.SCHEMA_NAME "
        f"WHERE s.SCHEMA_NAME <> '{_METADATA}' "
        "GROUP BY s.SCHEMA_NAME ORDER BY s.SCHEMA_NAME", db, _METADATA)
    return {"database": db, **_table(result)}


def list_tables(reader: Reader, database: str, schema: str) -> Dict[str, Any]:
    db, sch = reader.database(database), name(schema, "schema")
    result = reader.read(
        "SELECT TABLE_NAME, TABLE_TYPE, ROW_COUNT "
        f"FROM {quoted(db)}.{_METADATA}.TABLES "
        f"WHERE TABLE_SCHEMA = {literal(sch)} ORDER BY TABLE_NAME", db, _METADATA)
    return {"database": db, "schema": sch, **_table(result)}


def describe_table(reader: Reader, database: str, schema: str, table: str) -> Dict[str, Any]:
    db, sch, tab = reader.database(database), name(schema, "schema"), name(table, "table")
    result = reader.read(
        "SELECT COLUMN_NAME, DATA_TYPE, ORDINAL_POSITION, IS_NULLABLE "
        f"FROM {quoted(db)}.{_METADATA}.COLUMNS "
        f"WHERE TABLE_SCHEMA = {literal(sch)} AND TABLE_NAME = {literal(tab)} "
        "ORDER BY ORDINAL_POSITION", db, _METADATA)
    if not result.rows:
        raise Refusal("table_not_found", "There is no such table, or the role cannot see it. "
                      "Put a name in double quotes to keep its case.")
    return {"database": db, "schema": sch, "table": tab, **_table(result)}


def row_count(reader: Reader, database: str, schema: str, table: str) -> Dict[str, Any]:
    db, sch, tab = reader.database(database), name(schema, "schema"), name(table, "table")
    result = reader.read(
        f"SELECT COUNT(*) AS ROW_COUNT FROM {quoted(db)}.{quoted(sch)}.{quoted(tab)}", db, sch)
    if not result.rows:
        raise Refusal("query_failed", "Snowflake returned no count.")
    return {"database": db, "schema": sch, "table": tab,
            "row_count": next(iter(result.rows[0].values()))}


def query(reader: Reader, database: str, schema: str, sql: str, max_rows: int,
          timeout_seconds: int) -> Dict[str, Any]:
    result = reader.read(sql, reader.database(database), name(schema, "schema"), max_rows,
                         timeout_seconds)
    return {**_table(result), "execution_time_ms": result.execution_time_ms}

"""The source scan: one declared schema's tables and columns, from its metadata views only.

It reads no table's rows. A page is at most 500 columns, and the next one starts after the
last column of this one (by table name, then position), so a table added while a scan is
under way never shifts a page.
"""
import re
from typing import Any, Dict, List, Optional, Tuple

from backbone_cli.warehouse import sources
from backbone_cli.warehouse.call import Reader, Refusal
from backbone_cli.warehouse.names import literal, quoted, text_literal

_METADATA = "INFORMATION_SCHEMA"
#: ``<position>:<table>`` of the last column already returned.
_CURSOR = re.compile(r"([0-9]{1,9}):(.{1,255})", re.DOTALL)


def _after(cursor: str) -> Optional[Tuple[str, int]]:
    if not cursor:
        return None
    match = _CURSOR.fullmatch(cursor)
    if match is None:
        raise Refusal("invalid_argument", "cursor must be a next_cursor from this tool.")
    return match.group(2), int(match.group(1))


def _page_sql(database: str, schema: str, after: Optional[Tuple[str, int]]) -> str:
    views = f"{quoted(database)}.{_METADATA}"
    where = f"c.TABLE_SCHEMA = {literal(schema)}"
    if after is not None:
        table = text_literal(after[0])
        where += (f" AND (c.TABLE_NAME > {table} OR "
                  f"(c.TABLE_NAME = {table} AND c.ORDINAL_POSITION > {after[1]}))")
    return ("SELECT c.TABLE_NAME, t.TABLE_TYPE, t.ROW_COUNT, c.COLUMN_NAME, c.DATA_TYPE, "
            "c.ORDINAL_POSITION, c.IS_NULLABLE "
            f"FROM {views}.COLUMNS c "
            f"JOIN {views}.TABLES t "
            "ON t.TABLE_SCHEMA = c.TABLE_SCHEMA AND t.TABLE_NAME = c.TABLE_NAME "
            f"WHERE {where} ORDER BY c.TABLE_NAME, c.ORDINAL_POSITION")


def _by_table(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    tables: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        table = tables.setdefault(row["TABLE_NAME"], {
            "table": row["TABLE_NAME"], "type": row["TABLE_TYPE"],
            "row_count": row["ROW_COUNT"], "columns": []})
        table["columns"].append({
            "name": row["COLUMN_NAME"], "type": row["DATA_TYPE"],
            "position": row["ORDINAL_POSITION"], "nullable": row["IS_NULLABLE"]})
    return list(tables.values())


def source_scan(reader: Reader, source: str, cursor: str) -> Dict[str, Any]:
    database, schema = sources.declared(reader, source)
    after = _after(cursor)
    result = reader.read(_page_sql(database, schema, after), database, _METADATA)
    if not result.rows and after is None:
        raise Refusal("nothing_to_scan", "That schema has no tables the role can see.")
    last = result.rows[-1] if result.truncated and result.rows else None
    return {"source": sources.shown((database, schema)), "tables": _by_table(result.rows),
            "next_cursor": f"{last['ORDINAL_POSITION']}:{last['TABLE_NAME']}" if last else None}

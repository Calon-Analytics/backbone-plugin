"""The key checks on a declared source: candidates, overlap between sources, and collapse.

Each is measured inside Snowflake and answers with counts: no key value leaves the warehouse.
The rules are the hosted checks' own (``key_candidate_probe_service``, ``uow_collapse_probe``
and ``cross_source_overlap`` in the backend).
"""
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from backbone_cli.warehouse import fragment, sources
from backbone_cli.warehouse.call import Reader, Refusal, name
from backbone_cli.warehouse.names import from_snowflake, literal, quoted

PROBE_TIMEOUT_SECONDS = 120
#: Columns measured approximately, and how many of the best are then measured exactly.
MAX_CANDIDATES, MAX_EXACT = 60, 5
#: An approximate count may run low, so a column this close to unique is still measured.
NEARLY_UNIQUE = 0.95
MAX_KEY_COLUMNS = 16
#: Every pair of sources is one row of the answer, which holds 500.
MAX_CONTRIBUTIONS = 20
_NOT_A_KEY_TYPE = ("FLOAT", "DOUBLE", "REAL", "BOOLEAN", "VARIANT", "ARRAY", "OBJECT", "BINARY",
                   "GEOGRAPHY", "GEOMETRY")
_CONTRIBUTION = ("source", "table", "key_column", "key_expr", "filter_sql")
#: Arguments of the hosted tool that change no count.
_NOT_USED = ("kind", "derived")
NO_LOADER_COLUMNS = (
    "No loader_metadata was given, so a column the loader adds (a row ID, a load time) can be "
    "offered here. It is complete and unique but changes on a reload, so it is never a key.")


@dataclass(frozen=True)
class _Column:
    name: str
    ordinal: int


@dataclass(frozen=True)
class _Stat:
    """One column's figures over the rows measured."""

    column: str
    ordinal: int
    total_rows: int
    non_null_rows: int
    distinct_rows: int
    approximate: bool

    @property
    def completeness(self) -> float:
        return self.non_null_rows / self.total_rows if self.total_rows else 0.0

    @property
    def uniqueness(self) -> float:
        return self.distinct_rows / self.non_null_rows if self.non_null_rows else 0.0

    @property
    def qualifies(self) -> bool:
        """Complete and unique, on rows that exist and were counted exactly."""
        return not self.approximate and 0 < self.total_rows == self.non_null_rows \
            == self.distinct_rows

    def shown(self) -> Dict[str, Any]:
        return {**asdict(self), "completeness": self.completeness,
                "uniqueness": self.uniqueness, "qualifies": self.qualifies}


def count(row: Dict[str, Any], key: str) -> int:
    """A count from a result row. A failed measure must never read as a zero."""
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        raise Refusal("query_failed", "Snowflake returned no usable count.")
    return int(value)


def one_row(reader: Reader, sql: str, table: sources.Table) -> Dict[str, Any]:
    rows = reader.read(sql, table.database, table.schema, 1, PROBE_TIMEOUT_SECONDS).rows
    if not rows:
        raise Refusal("query_failed", "Snowflake returned no result.")
    return rows[0]


# --- key candidates -----------------------------------------------------------------------------


def _measure(reader: Reader, table: sources.Table, where: str, columns: Sequence[_Column],
             exact: bool) -> List[_Stat]:
    distinct = "COUNT(DISTINCT {})" if exact else "APPROX_COUNT_DISTINCT({})"
    parts = ["COUNT(*) AS TOTAL_ROWS"]
    for index, column in enumerate(columns):
        # A blank key is a missing key.
        value = f"NULLIF(TRIM(TO_VARCHAR({quoted(column.name)})), '')"
        parts += [f"COUNT({value}) AS N_{index}", f"{distinct.format(value)} AS D_{index}"]
    row = one_row(reader, f"SELECT {', '.join(parts)} FROM {table.sql}{where}", table)
    total = count(row, "TOTAL_ROWS")
    return [_Stat(column.name, column.ordinal, total, count(row, f"N_{index}"),
                  count(row, f"D_{index}"), not exact) for index, column in enumerate(columns)]


def _table_columns(reader: Reader, table: sources.Table, only: Sequence[str]
                   ) -> List[Dict[str, Any]]:
    chosen = f" AND COLUMN_NAME IN ({', '.join(map(literal, only))})" if only else ""
    result = reader.read(
        "SELECT COLUMN_NAME, DATA_TYPE, ORDINAL_POSITION "
        f"FROM {quoted(table.database)}.INFORMATION_SCHEMA.COLUMNS "
        f"WHERE TABLE_SCHEMA = {literal(table.schema)} AND TABLE_NAME = {literal(table.name)}"
        f"{chosen} ORDER BY ORDINAL_POSITION", table.database, "INFORMATION_SCHEMA")
    if result.truncated:
        raise Refusal("too_many_columns", "The table has too many columns to rank, and a partial "
                      "ranking could miss the key. Name the likely columns in confirm.")
    if not result.rows or len(result.rows) < len(only):
        raise Refusal("column_not_found", "There is no such table or column, or the role cannot "
                      "see it. Put a name in double quotes to keep its case.")
    return result.rows


def _is_key_type(data_type: Any) -> bool:
    return not any(word in str(data_type).upper() for word in _NOT_A_KEY_TYPE)


def _sorted_out(rows: List[Dict[str, Any]], blocked: Sequence[str]
                ) -> Tuple[List[_Column], Dict[str, List[str]]]:
    """The columns that could be a key, and why each of the others is left out."""
    able: List[_Column] = []
    left_out: Dict[str, List[str]] = {"excluded": [], "not_a_key_type": [],
                                      "unsupported_name": []}
    for row in rows:
        stored = str(row["COLUMN_NAME"])
        if stored in blocked:
            left_out["excluded"].append(stored)
        elif not _is_key_type(row["DATA_TYPE"]):
            left_out["not_a_key_type"].append(stored)
        elif from_snowflake(stored) is None:
            left_out["unsupported_name"].append(stored)
        else:
            able.append(_Column(stored, count(row, "ORDINAL_POSITION")))
    return able, left_out


def _names(values: Optional[Sequence[str]], argument: str) -> List[str]:
    return list(dict.fromkeys(name(value, argument) for value in values or ()))


def _ranked(stats: List[_Stat]) -> Dict[str, Any]:
    good = sorted((s for s in stats if s.qualifies), key=lambda s: s.ordinal)
    near = sorted((s for s in stats if not s.qualifies),
                  key=lambda s: (-s.completeness, -s.uniqueness, s.ordinal))
    return {"qualifying": [s.shown() for s in good], "near_misses": [s.shown() for s in near],
            "none_qualify": not good}


def _ranking(reader: Reader, table: sources.Table, where: str, able: List[_Column]
             ) -> Dict[str, Any]:
    """Every column approximately, then the few that could be a key exactly."""
    measured = able[:MAX_CANDIDATES]
    rough = _measure(reader, table, where, measured, exact=False) if measured else []
    hopeful = sorted((s for s in rough if 0 < s.total_rows == s.non_null_rows
                      and s.uniqueness >= NEARLY_UNIQUE),
                     key=lambda s: (-s.uniqueness, s.ordinal))
    best = [_Column(s.column, s.ordinal) for s in hopeful[:MAX_EXACT]]
    exact = _measure(reader, table, where, best, exact=True) if best else []
    done = {s.column for s in exact}
    return {**_ranked([*exact, *(s for s in rough if s.column not in done)]),
            "promising_but_not_confirmed": [s.column for s in hopeful[MAX_EXACT:]],
            "not_measured": [column.name for column in able[MAX_CANDIDATES:]]}


def key_candidates(reader: Reader, source: str, table: str, exclude: Optional[Sequence[str]],
                   loader_metadata: Optional[Sequence[str]], confirm: Optional[Sequence[str]],
                   filter_sql: str) -> Dict[str, Any]:
    at, where = sources.table(reader, source, table), fragment.where(filter_sql)
    loader = _names(loader_metadata, "loader_metadata")
    blocked, wanted = [*_names(exclude, "exclude"), *loader], _names(confirm, "confirm")
    if len(wanted) > MAX_EXACT:
        raise Refusal("invalid_argument", f"confirm takes at most {MAX_EXACT} columns.")
    able, left_out = _sorted_out(_table_columns(reader, at, wanted), blocked)
    if len(able) < len(wanted):
        raise Refusal("invalid_argument", "confirm names a column that is excluded, or whose "
                      "type cannot be a key.")
    answer = {"source": at.source, "table": at.name, "left_out": left_out,
              "warning": None if loader else NO_LOADER_COLUMNS}
    if wanted:
        return {**answer, **_ranked(_measure(reader, at, where, able, exact=True))}
    return {**answer, **_ranking(reader, at, where, able)}


# --- collapse -----------------------------------------------------------------------------------------


def uow_collapse(reader: Reader, source: str, table: str, columns: Sequence[str],
                 filter_sql: str) -> Dict[str, Any]:
    """Rows lost to a sibling, and rows with a missing key, counted separately."""
    at, where = sources.table(reader, source, table), fragment.where(filter_sql)
    keys = _names(columns, "columns")
    if not 1 <= len(keys) <= MAX_KEY_COLUMNS or len(keys) != len(columns):
        raise Refusal("invalid_argument", f"columns takes 1 to {MAX_KEY_COLUMNS} different "
                      "columns.")
    aliases = [f"K{index}" for index in range(len(keys))]
    chosen = ", ".join(f"{quoted(key)} AS {alias}" for key, alias in zip(keys, aliases))
    present = " AND ".join(f"{alias} IS NOT NULL" for alias in aliases)
    row = one_row(
        reader,
        f"WITH PAIRS AS (SELECT {chosen} FROM {at.sql}{where}), "
        f"COMPLETE AS (SELECT * FROM PAIRS WHERE {present}) "
        "SELECT (SELECT COUNT(*) FROM PAIRS) AS TOTAL_ROWS, "
        "(SELECT COUNT(*) FROM COMPLETE) AS COMPLETE_ROWS, "
        f"(SELECT COUNT(DISTINCT {', '.join(aliases)}) FROM COMPLETE) AS DISTINCT_PAIRS", at)
    total, complete, distinct = (count(row, key) for key in (
        "TOTAL_ROWS", "COMPLETE_ROWS", "DISTINCT_PAIRS"))
    if not total >= complete >= distinct >= 0:
        raise Refusal("query_failed", "Snowflake returned counts that do not add up.")
    return {"source": at.source, "table": at.name, "columns": keys, "total_rows": total,
            "complete_rows": complete, "distinct_pairs": distinct,
            "null_child_key_rows": total - complete, "collapsing_rows": complete - distinct,
            "collapses": complete > distinct}


# --- overlap ---------------------------------------------------------------------------------------------


def _text(contribution: Dict[str, Any], key: str) -> str:
    value = contribution.get(key)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise Refusal("invalid_argument", f"a contribution's {key} must be text.")
    return value


def _contribution_sql(reader: Reader, contribution: Dict[str, Any]) -> Tuple[sources.Table, str]:
    if set(contribution) - {*_CONTRIBUTION, *_NOT_USED}:
        raise Refusal("invalid_argument",
                      f"a contribution takes only {', '.join(_CONTRIBUTION)}.")
    at = sources.table(reader, _text(contribution, "source"), _text(contribution, "table"))
    expression = _text(contribution, "key_expr")
    key = (fragment.bracketed(expression, "key_expr") if expression.strip()
           else quoted(name(_text(contribution, "key_column"), "key_column")))
    where = fragment.where(_text(contribution, "filter_sql"))
    return at, f"TO_VARCHAR({key}) AS V FROM {at.sql}{where}"


def key_overlap(reader: Reader, contributions: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """How many keys each pair of sources shares, from one statement."""
    if not 1 <= len(contributions) <= MAX_CONTRIBUTIONS:
        raise Refusal("invalid_argument",
                      f"contributions takes 1 to {MAX_CONTRIBUTIONS} bindings.")
    parts = [_contribution_sql(reader, contribution) for contribution in contributions]
    order = sorted({at.source for at, _ in parts})
    if len(order) < 2:
        return {"measured": False, "sources": order, "pairwise": [],
                "message": "Fewer than two sources give keys, so there is no overlap."}
    # UNION leaves each source one copy of a key, and the join drops a missing key. A source
    # joined to itself counts its own keys.
    keys = " UNION ".join(f"SELECT {order.index(at.source)} AS S, {sql}" for at, sql in parts)
    rows = reader.read(
        f"WITH K AS ({keys}) SELECT A.S AS ONE, B.S AS OTHER, COUNT(*) AS SHARED "
        "FROM K A JOIN K B ON A.V = B.V GROUP BY A.S, B.S ORDER BY A.S, B.S",
        parts[0][0].database, parts[0][0].schema, timeout_seconds=PROBE_TIMEOUT_SECONDS).rows
    shared = {(count(row, "ONE"), count(row, "OTHER")): count(row, "SHARED") for row in rows}
    own = [shared.get((index, index), 0) for index in range(len(order))]
    pairs = [(a, b) for a in range(len(order)) for b in range(len(order)) if a != b]
    return {"measured": True,
            "sources": [{"source": source, "distinct_keys": own[index]}
                        for index, source in enumerate(order)],
            "pairwise": [{"source_a": order[a], "source_b": order[b], "a_distinct_keys": own[a],
                          "overlap_count": shared.get((a, b), 0),
                          "orphan_count": own[a] - shared.get((a, b), 0)} for a, b in pairs]}

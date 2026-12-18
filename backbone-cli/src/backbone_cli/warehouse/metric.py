"""A metric's total against its counterpart's, read from the DEV database.

The rules are the hosted verify's (``metric_reconcile_shape`` in the backend): a vault
counterpart leaves out its ghost rows, and the two agree when they differ by less than the
tolerance. Only one total against another: no slices, and no list of measures.
"""
import math
from dataclasses import dataclass
from typing import Any, Dict, Optional

from backbone_cli.warehouse.call import Reader, Refusal, name
from backbone_cli.warehouse.names import from_snowflake, literal, quoted

AGGREGATIONS = ("sum", "count", "avg", "min", "max")
#: What is left out of each kind of counterpart. Only the vault holds ghost rows.
_LEFT_OUT = {"vault": " WHERE RECORD_SOURCE IS NOT NULL", "model": "", "seed": ""}
TIMEOUT_SECONDS = 120
NOT_SUPPORTED = ("Sliced and per-measure checks are not supported locally yet (BB-1883). Use "
                 "snowflake_query to total each side by the slice, or for each measure, and "
                 "compare them.")


@dataclass(frozen=True)
class Metric:
    """What to compare, as the caller gives it: from the metric's own declaration."""

    model: str
    column: str
    aggregation: str
    counterpart_model: str
    counterpart_column: str
    counterpart_aggregation: str
    counterpart_kind: str
    counterpart_sign: int
    tolerance_absolute: float
    tolerance_relative: Optional[float]


def _check(metric: Metric) -> None:
    if metric.aggregation.lower() not in AGGREGATIONS \
            or metric.counterpart_aggregation.lower() not in AGGREGATIONS:
        raise Refusal("invalid_argument",
                      f"an aggregation is one of {', '.join(AGGREGATIONS)}.")
    if metric.counterpart_kind not in _LEFT_OUT:
        raise Refusal("invalid_argument",
                      f"counterpart_kind is one of {', '.join(_LEFT_OUT)}.")
    if metric.counterpart_sign not in (1, -1):
        raise Refusal("invalid_argument", "counterpart_sign is 1 or -1.")
    relative = metric.tolerance_relative
    if not 0 < metric.tolerance_absolute < math.inf or (
            relative is not None and not 0 < relative < 1):
        raise Refusal("invalid_argument", "tolerance_absolute is more than 0, and "
                      "tolerance_relative is between 0 and 1.")


def _relations(reader: Reader, *models: str) -> Dict[str, str]:
    """Each built model's full name in SQL, by its upper-case name."""
    dev = reader.record.dev_database
    wanted = sorted({name(model, "a model").upper() for model in models})
    rows = reader.read(
        f"SELECT TABLE_SCHEMA, TABLE_NAME FROM {quoted(dev)}.INFORMATION_SCHEMA.TABLES "
        f"WHERE UPPER(TABLE_NAME) IN ({', '.join(map(literal, wanted))})",
        dev, "INFORMATION_SCHEMA").rows
    found: Dict[str, str] = {}
    for row in rows:
        schema, table = (from_snowflake(str(row[key])) for key in ("TABLE_SCHEMA", "TABLE_NAME"))
        if schema is None or table is None or table.upper() in found:
            raise Refusal("model_is_ambiguous", "More than one schema of the DEV database holds "
                          "that model, or its name cannot be used. Compare the totals with "
                          "snowflake_query.")
        found[table.upper()] = f"{quoted(dev)}.{quoted(schema)}.{quoted(table)}"
    if set(wanted) - set(found):
        raise Refusal("model_not_built", "The metric's model or its counterpart is not in the "
                      "DEV database, or the role cannot see it. Build and run it first; a seed "
                      "is loaded by dbt seed.")
    return found


def _total(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Refusal("not_a_number", "A total is not a number, so it cannot be compared.")
    return float(value)


def verify(reader: Reader, metric: Metric) -> Dict[str, Any]:
    _check(metric)
    column = quoted(name(metric.column, "column"))
    other = quoted(name(metric.counterpart_column, "counterpart_column"))
    found = _relations(reader, metric.model, metric.counterpart_model)
    model, counterpart = (found[name(one, "a model").upper()]
                          for one in (metric.model, metric.counterpart_model))
    rows = reader.read(
        f"SELECT (SELECT {metric.aggregation.upper()}({column}) FROM {model}) AS METRIC_TOTAL, "
        f"(SELECT {metric.counterpart_sign} * {metric.counterpart_aggregation.upper()}({other}) "
        f"FROM {counterpart}{_LEFT_OUT[metric.counterpart_kind]}) AS COUNTERPART_TOTAL",
        reader.record.dev_database, "INFORMATION_SCHEMA", 1, TIMEOUT_SECONDS).rows
    if not rows:
        raise Refusal("query_failed", "Snowflake returned no totals.")
    mine, theirs = _total(rows[0]["METRIC_TOTAL"]), _total(rows[0]["COUNTERPART_TOTAL"])
    delta = None if mine is None or theirs is None else mine - theirs
    bound = max(metric.tolerance_absolute,
                (metric.tolerance_relative or 0) * abs(theirs or 0))
    return {"metric_name": name(metric.model, "a model"), "metric_total": mine,
            "counterpart_total": theirs, "delta": delta, "bound": bound,
            "reconciles": delta is not None and abs(delta) < bound,
            "message": None if delta is not None else
            "One side has no rows to total, so nothing was verified."}

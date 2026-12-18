"""Which schemas count as sources: the ones the user declared, and never the DEV database.

The list comes only from this computer's stored login (`connect --local --source-schema`), so
neither an agent nor the hosted service can widen it.
"""
from dataclasses import dataclass
from typing import Tuple

from backbone_cli.local_connect import add_schema_command
from backbone_cli.warehouse import names
from backbone_cli.warehouse.call import Reader, Refusal, name


@dataclass(frozen=True)
class Table:
    """One table of a declared source, by its parsed names."""

    database: str
    schema: str
    name: str

    @property
    def source(self) -> str:
        return shown((self.database, self.schema))

    @property
    def sql(self) -> str:
        return ".".join(map(names.quoted, (self.database, self.schema, self.name)))


def shown(source: Tuple[str, str]) -> str:
    return ".".join(names.shown(part) for part in source)


def declared(reader: Reader, source: str) -> Tuple[str, str]:
    """``(database, schema)`` for a declared ``DATABASE.SCHEMA``, else refuse.

    DEV is checked here too, though `connect --local` never stores it: Backbone builds there,
    and a scan of its output would read as a source.
    """
    parsed = names.parse_source(source.strip())
    if parsed is None:
        raise Refusal("invalid_argument", "source must be DATABASE.SCHEMA. Put a name in "
                      "double quotes to keep its case.")
    record = reader.record
    if names.same_name(parsed[0], record.dev_database):
        raise Refusal("dev_database_is_not_a_source",
                      "That is the DEV database. Backbone builds there, so it is never "
                      "scanned as a source.")
    if parsed not in record.sources:
        raise Refusal("source_not_declared",
                      "That schema is not declared as a source on this computer. Declared: "
                      f"{', '.join(map(shown, record.sources))}. To add one, the user runs "
                      f"`{add_schema_command(record.tenant)}` in their own terminal.")
    return parsed


def table(reader: Reader, source: str, table_name: str) -> Table:
    """A table of a declared source, else refuse."""
    return Table(*declared(reader, source), name(table_name, "table"))

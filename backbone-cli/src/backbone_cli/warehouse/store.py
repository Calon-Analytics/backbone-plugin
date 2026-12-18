"""One tenant's local Snowflake login, kept only in the OS credential store.

The record is the connection names, the declared source schemas, the DEV database name and,
for a key login, the private key and its passphrase. It is stored in parts because Windows
Credential Manager refuses a secret over 2,560 bytes. Each save is a new generation of parts,
and two more entries, with no secret in them, keep track:

* the header, named for the tenant, says which generation is the login;
* the list of generations names every one that may still hold parts. A save adds its own
  before it writes any part, so wherever it is stopped, no part of a key is left that the next
  save or a remove cannot find.
"""
import json
import logging
import secrets
import sys
from dataclasses import asdict, dataclass, field
from typing import Any, List, Optional, Tuple

from backbone_cli import credstore

logger = logging.getLogger(__name__)

SERVICE = "backbone-warehouse"
#: 2,560 bytes hold 1,280 UTF-16 characters; the record is ASCII JSON.
WINDOWS_PART_CHARS = 1_200
#: Elsewhere one part is enough: each entry can be its own Keychain prompt.
PART_CHARS = WINDOWS_PART_CHARS if sys.platform == "win32" else 100_000
MAX_PARTS = 500
KEY, SSO = "key", "sso"
UNREADABLE = ("The stored Snowflake login for this tenant cannot be read; run "
              "`backbone connect --local` again with all its options.")

#: A generation's name and how many parts it has at most.
Generation = Tuple[str, int]


@dataclass(frozen=True)
class LocalConnection:
    """What the local server needs to read one tenant's warehouse."""

    tenant: str
    account: str
    user: str
    role: str
    warehouse: str
    dev_database: str
    sources: Tuple[Tuple[str, str], ...]
    auth: str
    private_key: Optional[str] = field(default=None, repr=False)
    passphrase: Optional[str] = field(default=None, repr=False)


def _part_name(tenant: str, generation: str, index: int) -> str:
    return f"{tenant}#{generation}#{index}"


def _list_name(tenant: str) -> str:
    return f"{tenant}#generations"


def _as_json(generation: Generation) -> dict:
    return {"generation": generation[0], "parts": generation[1]}


def _generation(value: Any) -> Generation:
    """Raises ValueError, KeyError or TypeError when ``value`` is not one."""
    name, parts = value["generation"], value["parts"]
    if not isinstance(name, str) or type(parts) is not int or not 1 <= parts <= MAX_PARTS:
        raise ValueError("not a generation")
    return name, parts


def _header(tenant: str) -> Optional[Generation]:
    """The login's generation, None when there is no entry; raises on a damaged one."""
    text = credstore.read_entry(SERVICE, tenant)
    if text is None:
        return None
    try:
        return _generation(json.loads(text))
    except (ValueError, KeyError, TypeError):
        raise credstore.CredentialStoreUnavailable(UNREADABLE) from None


def _readable(text: Optional[str]) -> List[Generation]:
    """The generations in an entry, the list's or the header's one; none when it is missing
    or damaged."""
    try:
        value = json.loads(text or "[]")
        return [_generation(one) for one in (value if isinstance(value, list) else [value])]
    except (ValueError, KeyError, TypeError):
        logger.debug("a record of stored generations is damaged")
        return []


def _known(tenant: str) -> List[Generation]:
    """Every generation that may hold parts of this tenant's login: the list's, and the
    header's, so that damage to one of the two entries hides nothing."""
    listed = _readable(credstore.read_entry(SERVICE, _list_name(tenant)))
    header = _readable(credstore.read_entry(SERVICE, tenant))
    return [*listed, *(one for one in header if one not in listed)]


def _write_list(tenant: str, generations: List[Generation]) -> None:
    if generations:
        credstore.write_entry(SERVICE, _list_name(tenant),
                              json.dumps([_as_json(one) for one in generations]))
    else:
        credstore.delete_entry(SERVICE, _list_name(tenant))


def _parse(text: str) -> LocalConnection:
    try:
        values = json.loads(text)
        values["sources"] = tuple((database, schema) for database, schema in values["sources"])
        return LocalConnection(**values)
    except (ValueError, KeyError, TypeError):
        raise credstore.CredentialStoreUnavailable(UNREADABLE) from None


def load(tenant: str) -> Optional[LocalConnection]:
    """The stored login, or None when this tenant is not connected on this computer."""
    tenant = tenant.upper()
    header = _header(tenant)
    if header is None:
        return None
    generation, parts = header
    texts = [credstore.read_entry(SERVICE, _part_name(tenant, generation, i))
             for i in range(parts)]
    if any(text is None for text in texts):
        raise credstore.CredentialStoreUnavailable(UNREADABLE)
    return _parse("".join(texts))


def _delete_parts(tenant: str, generation: Generation) -> bool:
    """Delete a generation's parts. True if there were any."""
    name, parts = generation
    removed = [credstore.delete_entry(SERVICE, _part_name(tenant, name, index))
               for index in range(parts)]
    return any(removed)


def _undo(tenant: str, new: Generation, known: List[Generation]) -> None:
    """Take back a save that failed: every part it could have written, since a write that
    raised may still have stored its part. If this fails too, the list still names the parts,
    and the caller reports the first error."""
    try:
        _delete_parts(tenant, new)
        _write_list(tenant, known)
    except credstore.CredentialStoreUnavailable:
        logger.debug("a failed save could not be cleaned up; --remove will")


def save(record: LocalConnection) -> None:
    """Store ``record``, replacing the tenant's earlier login."""
    tenant = record.tenant.upper()
    text = json.dumps(asdict(record))
    chunks = [text[i:i + PART_CHARS] for i in range(0, len(text), PART_CHARS)]
    if len(chunks) > MAX_PARTS:
        raise credstore.CredentialStoreUnavailable(credstore.LOCAL_STORE_FAILED)
    known, new = _known(tenant), (secrets.token_hex(8), len(chunks))
    try:
        _write_list(tenant, [*known, new])
        for index, chunk in enumerate(chunks):
            credstore.write_entry(SERVICE, _part_name(tenant, new[0], index), chunk)
        credstore.write_entry(SERVICE, tenant, json.dumps(_as_json(new)))
    except credstore.CredentialStoreUnavailable:
        _undo(tenant, new, known)
        raise
    for old in known:
        _delete_parts(tenant, old)
    _write_list(tenant, [new])


def delete(tenant: str) -> bool:
    """Remove every copy of the tenant's login. True if there was anything to remove.

    The list goes last, so a remove that is stopped can be run again.
    """
    tenant = tenant.upper()
    removed = [_delete_parts(tenant, generation) for generation in _known(tenant)]
    removed.append(credstore.delete_entry(SERVICE, tenant))
    removed.append(credstore.delete_entry(SERVICE, _list_name(tenant)))
    return any(removed)

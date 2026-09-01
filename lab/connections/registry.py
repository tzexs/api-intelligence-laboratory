"""Reading and writing connections. The filesystem is the registry.

Layout, at the same level as everything else that is owned by nobody::

    connections/<id>.yaml       reusable, referenced by datasets
    datasets/<id>.yaml          a saved query, naming one connection
    destinations/<id>.yaml      the other side
    projects/<project>/…        one investigation's organisation

That position is the whole point of the file. A connection referenced from two
datasets is *one* connection: correcting the credential behind it corrects both,
and neither dataset can hold a variant the other does not know about.

Same mechanism as everywhere else — a directory scan, no index, whole-file
writes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from lab.connections.model import Connection, slugify

CONNECTIONS_DIRNAME = "connections"

#: Ids are derived from names; bound the result so a pathological name cannot
#: produce a path the filesystem refuses.
MAX_ID_LENGTH = 64

HEADER = """\
# A connection: how Forge API reaches a system, in one direction or the other.
#
# `direction` is source or destination. `secret_ref` NAMES where the password
# lives; it is never the password. No credential value lives here and there is
# no field one could occupy — the reference is resolved once, at the moment of
# connecting, behind the redactor.
"""


class ConnectionError_(RuntimeError):
    """A connection operation that cannot be satisfied, stated readably.

    Trailing underscore because ``ConnectionError`` is a builtin, and shadowing
    it in a module that talks about connections failing is a way to write an
    ``except ConnectionError`` somewhere that silently means the wrong one.
    Exported as :class:`lab.connections.ConnectionError_`.
    """


def connections_dir(root: Path) -> Path:
    return root / CONNECTIONS_DIRNAME


def _check_id(candidate: str) -> str:
    """Refuse an id that is not a plain slug.

    Ids reach this module from URL paths, so a traversal attempt has to fail
    here rather than resolve into a path outside ``connections/``.
    """
    if not candidate or candidate != slugify(candidate) or len(candidate) > MAX_ID_LENGTH:
        raise ConnectionError_(f"invalid connection id {candidate!r}")
    return candidate


def _free_id(base: str, taken: set[str]) -> str:
    """``base``, or a refusal. Never a suffixed variant.

    Datasets reference a connection by id, so a silently suffixed duplicate
    would produce a second credential configuration somebody believes they are
    editing — and their datasets would go on using the first one.
    """
    if base in taken:
        raise ConnectionError_(
            f"a connection with id {base!r} already exists. Rename this one, or edit "
            f"the existing connection — nothing here replaces one."
        )
    return base


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def dump_connection(connection: Connection) -> str:
    body = yaml.safe_dump(
        _plain(connection.model_dump(mode="python")),
        sort_keys=False, allow_unicode=True, default_flow_style=False,
    )
    return f"{HEADER}\n{body}"


@dataclass(frozen=True)
class LoadedConnections:
    """Connections, plus whichever files could not be read.

    Errors are returned rather than raised: one hand-edited file is a repair job
    on one file, and making it fail the whole listing would remove the screen
    somebody would use to find out which file it was.
    """

    connections: tuple[Connection, ...] = ()
    errors: tuple[str, ...] = ()


def load_connections(root: Path) -> LoadedConnections:
    """Every connection in the workspace. No project is involved."""
    base = connections_dir(root)
    if not base.exists():
        return LoadedConnections()

    found: list[Connection] = []
    errors: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("did not parse to a mapping")
            connection = Connection.model_validate(raw)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if connection.id != path.stem:
            errors.append(f"{path.name}: id {connection.id!r} does not match the file name")
            continue
        found.append(connection)
    found.sort(key=lambda c: (c.created_at, c.id))
    return LoadedConnections(connections=tuple(found), errors=tuple(errors))


def load_connection(root: Path, connection_id: str) -> Connection:
    _check_id(connection_id)
    for connection in load_connections(root).connections:
        if connection.id == connection_id:
            return connection
    raise ConnectionError_(f"no connection {connection_id!r}")


def create_connection(root: Path, connection: Connection) -> Connection:
    taken = {c.id for c in load_connections(root).connections}
    connection_id = _check_id(_free_id(slugify(connection.name)[:MAX_ID_LENGTH], taken))
    stored = connection.model_copy(update={"id": connection_id})
    path = connections_dir(root) / f"{connection_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_connection(stored), encoding="utf-8")
    return stored


def update_connection(root: Path, connection: Connection) -> Connection:
    path = connections_dir(root) / f"{_check_id(connection.id)}.yaml"
    if not path.exists():
        raise ConnectionError_(f"no connection {connection.id!r}")
    path.write_text(dump_connection(connection), encoding="utf-8")
    return connection


def delete_connection(root: Path, connection_id: str) -> None:
    """Remove a connection. **The caller must have checked for datasets first.**

    This function is the mechanism, not the policy. The policy — a connection
    with datasets on it cannot be deleted — lives in the service, where the
    refusal can name the datasets that are in the way and offer to reassign
    them. See ``Workbench.delete_connection``.
    """
    path = connections_dir(root) / f"{_check_id(connection_id)}.yaml"
    if not path.exists():
        raise ConnectionError_(f"no connection {connection_id!r}")
    path.unlink()

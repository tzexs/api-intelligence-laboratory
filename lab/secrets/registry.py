"""Reading and writing declared secret references. The filesystem is the registry.

Layout, beside the other two things a workspace owns rather than a project::

    secrets/<id>.yaml           a reference, and never a value
    destinations/<id>.yaml      where data lands
    profiles/<id>.yaml          how you authenticate
    projects/<project>/…    one investigation's organisation

Same mechanism as its neighbours -- a directory scan, no index, whole-file
writes -- and the same reason for sitting at this level: a credential reference
is used by APIs, targets, profiles and destinations across every project, so
there must be exactly one of it.

Deleting one removes the *note*, never the credential. The value lives in AWS,
Azure, GCP, Databricks, Snowflake or a shell, and nothing in this module can
reach any of them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from lab.secrets.model import MAX_ID_LENGTH, DeclaredSecret, slugify

SECRETS_DIRNAME = "secrets"

HEADER = """\
# A declared credential reference. NOT a credential.
#
# Everything in this file is safe to commit, render and log: a reference names
# where a value lives and is never the value. The workbench has no route that
# accepts one — `POST /api/secrets` takes this shape and nothing else.
#
# To put a value somewhere this reference can reach, use the store's own tool:
# `aws secretsmanager put-secret-value`, `az keyvault secret set`, `gcloud
# secrets versions add`, `databricks secrets put`, `CREATE SECRET`, or an
# `export` in the shell that starts the process.
"""


class SecretRegistryError(RuntimeError):
    """A declared-secret operation that cannot be satisfied, stated readably."""


def secrets_dir(root: Path) -> Path:
    return root / SECRETS_DIRNAME


def _check_id(candidate: str) -> str:
    """Refuse an id that is not a plain slug.

    Ids reach this module from URL paths, so a traversal attempt has to fail
    here rather than resolve into a path outside ``secrets/``.
    """
    if not candidate or candidate != slugify(candidate) or len(candidate) > MAX_ID_LENGTH:
        raise SecretRegistryError(f"invalid secret id {candidate!r}")
    return candidate


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def dump_secret(secret: DeclaredSecret) -> str:
    body = yaml.safe_dump(
        _plain(secret.model_dump(mode="python")),
        sort_keys=False, allow_unicode=True, default_flow_style=False,
    )
    return f"{HEADER}\n{body}"


@dataclass(frozen=True)
class LoadedSecrets:
    """Declared references, plus whichever files could not be read.

    Errors are returned rather than raised, exactly as for profiles and
    destinations: one hand-edited file is a repair job on one file, and failing
    the whole listing would remove the screen somebody would use to find it.
    """

    secrets: tuple[DeclaredSecret, ...] = ()
    errors: tuple[str, ...] = ()


def load_secrets(root: Path) -> LoadedSecrets:
    """Every declared reference in the workspace. Nothing is contacted."""
    base = secrets_dir(root)
    if not base.exists():
        return LoadedSecrets()

    found: list[DeclaredSecret] = []
    errors: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("did not parse to a mapping")
            secret = DeclaredSecret.model_validate(raw)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if secret.id != path.stem:
            errors.append(f"{path.name}: id {secret.id!r} does not match the file name")
            continue
        found.append(secret)
    found.sort(key=lambda s: (s.created_at, s.id))
    return LoadedSecrets(secrets=tuple(found), errors=tuple(errors))


def load_secret(root: Path, secret_id: str) -> DeclaredSecret:
    _check_id(secret_id)
    for secret in load_secrets(root).secrets:
        if secret.id == secret_id:
            return secret
    raise SecretRegistryError(f"no declared secret {secret_id!r}")


def create_secret(root: Path, secret: DeclaredSecret) -> DeclaredSecret:
    """Write a new declaration. Duplicate ids and duplicate references refuse.

    The second check is the one worth stating. Two declarations of one reference
    are two names for one credential, and they will eventually disagree about
    what it is for -- which is precisely the ambiguity a single workspace-level
    registry exists to remove.
    """
    existing = load_secrets(root).secrets
    secret_id = _check_id(slugify(secret.name)[:MAX_ID_LENGTH])
    if any(s.id == secret_id for s in existing):
        raise SecretRegistryError(
            f"a declared secret with id {secret_id!r} already exists. Rename this "
            f"one, or edit the existing declaration — nothing here replaces one."
        )
    if (clash := next((s for s in existing if s.ref == secret.ref), None)) is not None:
        raise SecretRegistryError(
            f"{secret.ref!r} is already declared, as {clash.name!r}. One reference "
            f"is one credential: a second name for it would be a second answer to "
            f"where that credential comes from."
        )
    stored = secret.model_copy(update={"id": secret_id})
    path = secrets_dir(root) / f"{secret_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_secret(stored), encoding="utf-8")
    return stored


def update_secret(root: Path, secret: DeclaredSecret) -> DeclaredSecret:
    path = secrets_dir(root) / f"{_check_id(secret.id)}.yaml"
    if not path.exists():
        raise SecretRegistryError(f"no declared secret {secret.id!r}")
    clash = next(
        (s for s in load_secrets(root).secrets
         if s.ref == secret.ref and s.id != secret.id),
        None,
    )
    if clash is not None:
        raise SecretRegistryError(
            f"{secret.ref!r} is already declared, as {clash.name!r}"
        )
    path.write_text(dump_secret(secret), encoding="utf-8")
    return secret


def delete_secret(root: Path, secret_id: str) -> None:
    """Remove the declaration. The credential itself is untouched.

    Nothing follows the reference to a store, and an API, target or profile that
    names it keeps working exactly as before -- the declaration was a note about
    a reference, never the thing that made it resolvable.
    """
    path = secrets_dir(root) / f"{_check_id(secret_id)}.yaml"
    if not path.exists():
        raise SecretRegistryError(f"no declared secret {secret_id!r}")
    path.unlink()

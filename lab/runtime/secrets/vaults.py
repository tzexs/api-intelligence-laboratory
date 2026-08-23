"""The five managed secret stores, behind one interface.

AWS Secrets Manager, Azure Key Vault, GCP Secret Manager, Databricks secret
scopes and Snowflake secret objects. Five products, five SDKs, five addressing
schemes -- and exactly the two questions
:class:`~lab.runtime.secrets.SecretProvider` asks, because the laboratory's read
paths must not learn that any of them exist.

**Every SDK is imported inside the method that needs it.** The laboratory, its
test suite and the workbench all run with none of the four installed. A provider
whose SDK is missing does not disappear and does not report ``absent``: it
reports ``unresolved`` with the pip name, which is a statement about this build
rather than about the vault. Collapsing that into "no credential here" is the
defect this whole package was written to make impossible -- it sends an operator
to add a key to a vault that was never read.

**Addressing.** Each provider owns its path grammar, and a ``#fragment`` selects
one key inside a secret that holds a JSON object -- the shape they support and
each one spells differently::

    aws:prod/lab/ocm#api_key          secret id, then a key in its JSON
    azure:https://v.vault.azure.net/#ocm-api-key   vault URL, then secret name
    gcp:projects/123/secrets/ocm/versions/latest   fully qualified version
    databricks:lab-scope#ocm-api-key               scope, then key
    snowflake:LAB.PUBLIC.OCM_API_KEY               database.schema.secret

**Nothing here may return a value from ``status``.** Rendering a list of
destinations calls ``status`` once per row; a ``status`` that fetched values
would turn drawing a page into fetching every credential the workspace knows.

**Listing is names, never values.** :meth:`_Vault.entries` asks a store what it
holds so an operator can write a reference by picking rather than by typing a
path from memory. It returns a name, a description and a timestamp -- the same
class of thing a reference is, and safe everywhere a reference is safe. It is a
separate method from ``status`` and ``resolve`` precisely so that "show me what
is in the vault" cannot become "fetch me what is in the vault": browsing a store
with a thousand secrets fetches zero of them.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

from lab.runtime.secrets import (
    MIN_REDACTABLE_LENGTH,
    SecretRef,
    SecretState,
    SecretStatus,
    SecretUnavailable,
)

#: How many entries a single browse returns. A cap rather than a page: this
#: exists to help somebody write one reference, and an account with more secrets
#: than this needs a prefix, not an infinite scroll.
MAX_ENTRIES = 200


@dataclass(frozen=True)
class VaultEntry:
    """One thing a store holds, described by everything except its value.

    ``ref`` is the reference that addresses it, ready to be written into a
    profile or an ``api.yaml``. That is the whole point of browsing: the operator
    ends up holding a *reference*, which is the only form of a credential
    anything in the laboratory is allowed to keep.
    """

    #: The store's own name for it, as the store spells it.
    name: str
    #: ``provider:path``, assembled by the provider that owns the grammar.
    ref: str
    #: Whatever the store says about it that is not the value: a description, a
    #: scope, a version count. Never derived from the secret itself.
    detail: str | None = None
    #: ISO-8601, when the store reports one.
    updated_at: str | None = None

    def to_json(self) -> dict[str, object]:
        return {
            "name": self.name,
            "ref": self.ref,
            "detail": self.detail,
            "updated_at": self.updated_at,
        }


def _split_fragment(path: str) -> tuple[str, str | None]:
    """``a/b#key`` -> ``("a/b", "key")``. No fragment is ``None``, never ``""``."""
    base, sep, fragment = path.partition("#")
    return base, (fragment.strip() or None) if sep else None


def _select(payload: str, fragment: str | None, *, ref: SecretRef) -> str | None:
    """Pull ``fragment`` out of a JSON secret, or return the whole string.

    A secret that holds one value is used whole. A secret that holds a JSON
    object needs a key, and asking for a key that is not there is an error
    rather than an absence: the operator named something specific and it is not
    in the document, which is a different problem from an empty vault entry.
    """
    if fragment is None:
        return payload or None
    try:
        document = json.loads(payload)
    except ValueError as exc:
        raise SecretUnavailable(
            f"{ref.raw}: the secret names key {fragment!r} but its value is not JSON"
        ) from exc
    if not isinstance(document, dict):
        raise SecretUnavailable(
            f"{ref.raw}: the secret names key {fragment!r} but its value is not an object"
        )
    if fragment not in document:
        # The key names are safe to show -- they are not the secret. The values
        # are not, and are never touched here.
        raise SecretUnavailable(
            f"{ref.raw}: no key {fragment!r} in that secret. It holds: "
            f"{', '.join(sorted(document)[:10])}"
        )
    value = document[fragment]
    return str(value) if value is not None else None


def _missing(package: str, provider: str, ref: SecretRef) -> SecretState:
    """This build cannot ask. Never `absent`, which is a claim about the vault."""
    return SecretState(
        SecretStatus.UNRESOLVED,
        f"the {provider} SDK is not installed, so this build cannot read "
        f"{ref.raw!r}. Install it with `pip install {package}`. Nothing is known "
        f"about whether the secret exists.",
        ref=ref.raw,
        provider=provider,
    )


def _present(ref: SecretRef, provider: str, value: str) -> SecretState:
    return SecretState(
        SecretStatus.PRESENT,
        "the secret exists. Its value is never displayed, logged or recorded.",
        ref=ref.raw,
        provider=provider,
        redaction_risk=len(value) < MIN_REDACTABLE_LENGTH,
    )


class _Vault:
    """Shared shape: fetch once, and report the three states honestly.

    ``status`` is implemented in terms of ``resolve`` because none of these four
    offers an existence check that is cheaper than a read. That is a real cost
    and it is why every one of them sets ``cacheable = True``: the resolver
    holds the answer for a few seconds so that rendering a page is one call per
    distinct reference rather than one per row.
    """

    id = "unset"
    package = ""
    label = ""
    cacheable = True

    #: What ``entries`` needs to know before it can ask, in the operator's words.
    #: ``None`` means the store is browsable with nothing at all -- AWS has an
    #: ambient region, Databricks an ambient workspace. Azure and GCP do not:
    #: there is no "current vault" and no "current project", so asking without
    #: one would have to guess, and a guess here reads a store nobody named.
    scope_label: str | None = None
    scope_example: str = ""
    scope_required: bool = False

    def _fetch(self, ref: SecretRef) -> str | None:  # pragma: no cover - abstract
        raise NotImplementedError

    def entries(self, scope: str = "") -> list[VaultEntry]:  # pragma: no cover - abstract
        """What this store holds. Names and metadata; never a value.

        Raises :class:`~lab.runtime.secrets.SecretUnavailable` when the store
        could not be asked -- a missing SDK, a missing scope, a refused
        credential. Never returns an empty list to mean "we could not look",
        for the same reason ``status`` never returns ``absent`` to mean it.
        """
        raise NotImplementedError

    def status(self, ref: SecretRef) -> SecretState:
        try:
            value = self._fetch(ref)
        except _SDKMissing as exc:
            return _missing(exc.package, self.label, ref)
        except SecretUnavailable as exc:
            return SecretState(
                SecretStatus.UNRESOLVED, str(exc), ref=ref.raw, provider=self.id
            )
        except Exception as exc:
            # Deliberately broad. Every one of these SDKs raises its own tree of
            # errors, and a read path that renders a list must be able to *say*
            # the vault is unreachable rather than fail drawing the page.
            return SecretState(
                SecretStatus.UNRESOLVED,
                f"{self.label} could not be reached: {type(exc).__name__}: {exc}",
                ref=ref.raw,
                provider=self.id,
            )
        if not value:
            return SecretState(
                SecretStatus.ABSENT,
                f"{self.label} answered, and there is no value at {ref.path!r}.",
                ref=ref.raw,
                provider=self.id,
            )
        return _present(ref, self.id, value)

    def resolve(self, ref: SecretRef) -> str | None:
        try:
            return self._fetch(ref)
        except _SDKMissing as exc:
            raise SecretUnavailable(
                f"the {self.label} SDK is not installed "
                f"(`pip install {exc.package}`), so {ref.raw!r} cannot be read"
            ) from exc

    # -- browsing ----------------------------------------------------------

    def _needs_scope(self, scope: str) -> str:
        """The scope, or an explicit refusal naming what is missing."""
        cleaned = (scope or "").strip()
        if self.scope_required and not cleaned:
            raise SecretUnavailable(
                f"{self.label} cannot be listed without a {self.scope_label}, "
                f"for example {self.scope_example!r}. Nothing was contacted."
            )
        return cleaned

    def _browse(self, call):
        """Run a listing, turning a missing SDK into the sentence that fixes it."""
        try:
            return call()
        except _SDKMissing as exc:
            raise SecretUnavailable(
                f"the {self.label} SDK is not installed (`pip install "
                f"{exc.package}`), so this build cannot list what it holds. "
                f"Nothing is known about what is there."
            ) from exc
        except SecretUnavailable:
            raise
        except Exception as exc:
            raise SecretUnavailable(
                f"{self.label} could not be listed: {type(exc).__name__}: {exc}"
            ) from exc


class _SDKMissing(Exception):
    def __init__(self, package: str):
        super().__init__(package)
        self.package = package


class AWSSecretsManagerProvider(_Vault):
    """``aws:<secret-id>[#<json-key>]``.

    The region comes from the ambient AWS configuration -- ``AWS_REGION``, a
    profile, or an instance role -- and not from the reference. A reference that
    carried a region would be a deployment detail committed to the corpus, which
    is the thing ``secret_ref`` exists to avoid.
    """

    id = "aws"
    label = "AWS Secrets Manager"
    package = "boto3"
    scope_label = "name prefix"
    scope_example = "prod/lab/"

    def _client(self):
        try:
            import boto3  # noqa: PLC0415
        except ImportError as exc:
            raise _SDKMissing(self.package) from exc
        return boto3.client("secretsmanager")

    def _fetch(self, ref: SecretRef) -> str | None:
        secret_id, fragment = _split_fragment(ref.path)
        response = self._client().get_secret_value(SecretId=secret_id)
        payload = response.get("SecretString")
        if payload is None:
            raise SecretUnavailable(
                f"{ref.raw}: that secret holds binary data, which this build does "
                f"not decode"
            )
        return _select(payload, fragment, ref=ref)

    def entries(self, scope: str = "") -> list[VaultEntry]:
        """``ListSecrets`` in the ambient region. Names, never ``GetSecretValue``."""
        prefix = self._needs_scope(scope)

        def call() -> list[VaultEntry]:
            client = self._client()
            filters = [{"Key": "name", "Values": [prefix]}] if prefix else []
            out: list[VaultEntry] = []
            token: str | None = None
            while len(out) < MAX_ENTRIES:
                page = client.list_secrets(
                    MaxResults=100, Filters=filters,
                    **({"NextToken": token} if token else {}),
                )
                for item in page.get("SecretList", []):
                    name = item.get("Name")
                    if not name:
                        continue
                    changed = item.get("LastChangedDate")
                    out.append(VaultEntry(
                        name=name,
                        ref=f"{self.id}:{name}",
                        detail=item.get("Description"),
                        updated_at=changed.isoformat() if changed else None,
                    ))
                token = page.get("NextToken")
                if not token:
                    break
            return out[:MAX_ENTRIES]

        return self._browse(call)


class AzureKeyVaultProvider(_Vault):
    """``azure:<vault-url>#<secret-name>``.

    The vault URL is part of the reference because one workspace routinely reads
    from several vaults, and Azure has no ambient "current vault" the way AWS
    has a current region.
    """

    id = "azure"
    label = "Azure Key Vault"
    package = "azure-keyvault-secrets azure-identity"
    scope_label = "vault URL"
    scope_example = "https://my-vault.vault.azure.net/"
    scope_required = True

    def _client(self, vault_url: str):
        try:
            from azure.identity import DefaultAzureCredential  # noqa: PLC0415
            from azure.keyvault.secrets import SecretClient  # noqa: PLC0415
        except ImportError as exc:
            raise _SDKMissing(self.package) from exc
        return SecretClient(vault_url=vault_url, credential=DefaultAzureCredential())

    def _fetch(self, ref: SecretRef) -> str | None:
        vault_url, name = _split_fragment(ref.path)
        if not name:
            raise SecretUnavailable(
                f"{ref.raw}: an Azure reference is <vault-url>#<secret-name>, and "
                f"this one names no secret"
            )
        return self._client(vault_url).get_secret(name).value or None

    def entries(self, scope: str = "") -> list[VaultEntry]:
        """``list_properties_of_secrets``: properties, which is not the value.

        Azure separates the two in its own API -- the properties call returns
        names, enabled flags and timestamps and no secret material at all. This
        method is that call and nothing else.
        """
        vault_url = self._needs_scope(scope).rstrip("/")

        def call() -> list[VaultEntry]:
            client = self._client(vault_url)
            out: list[VaultEntry] = []
            for prop in client.list_properties_of_secrets():
                if len(out) >= MAX_ENTRIES:
                    break
                name = getattr(prop, "name", None)
                if not name:
                    continue
                updated = getattr(prop, "updated_on", None)
                out.append(VaultEntry(
                    name=name,
                    ref=f"{self.id}:{vault_url}/#{name}",
                    detail=None if getattr(prop, "enabled", True) else "disabled",
                    updated_at=updated.isoformat() if updated else None,
                ))
            return out

        return self._browse(call)


class GCPSecretManagerProvider(_Vault):
    """``gcp:projects/<p>/secrets/<s>/versions/<v>[#<json-key>]``.

    A bare ``projects/<p>/secrets/<s>`` is completed with ``/versions/latest``,
    because a reference with no version is almost always a person meaning
    "current" rather than a person who forgot that versions exist.
    """

    id = "gcp"
    label = "GCP Secret Manager"
    package = "google-cloud-secret-manager"
    scope_label = "project"
    scope_example = "projects/my-project"
    scope_required = True

    def _client(self):
        try:
            from google.cloud import secretmanager  # noqa: PLC0415
        except ImportError as exc:
            raise _SDKMissing(self.package) from exc
        return secretmanager.SecretManagerServiceClient()

    def _fetch(self, ref: SecretRef) -> str | None:
        name, fragment = _split_fragment(ref.path)
        if "/versions/" not in name:
            name = f"{name.rstrip('/')}/versions/latest"
        response = self._client().access_secret_version(request={"name": name})
        payload = response.payload.data.decode("utf-8")
        return _select(payload, fragment, ref=ref)

    def entries(self, scope: str = "") -> list[VaultEntry]:
        """``list_secrets``: the secret objects, not their versions' payloads.

        GCP is the clearest of the five about the distinction -- listing secrets
        and accessing a version are different permissions, and this method needs
        only the first.
        """
        parent = self._needs_scope(scope).strip("/")
        if not parent.startswith("projects/"):
            parent = f"projects/{parent}"

        def call() -> list[VaultEntry]:
            client = self._client()
            out: list[VaultEntry] = []
            for secret in client.list_secrets(request={"parent": parent}):
                if len(out) >= MAX_ENTRIES:
                    break
                # `projects/123/secrets/ocm` -> `ocm`, for a readable list; the
                # reference keeps the fully qualified form the API needs.
                full = getattr(secret, "name", "")
                if not full:
                    continue
                created = getattr(secret, "create_time", None)
                out.append(VaultEntry(
                    name=full.rsplit("/", 1)[-1],
                    ref=f"{self.id}:{full}/versions/latest",
                    detail=full,
                    updated_at=created.isoformat() if created else None,
                ))
            return out

        return self._browse(call)


class DatabricksSecretsProvider(_Vault):
    """``databricks:<scope>#<key>``.

    Databricks is the one of the four that will not return a secret to a caller
    outside a notebook: ``secrets.get`` redacts it. So ``status`` is honest and
    ``resolve`` says plainly that the value cannot be fetched from here, rather
    than returning the redaction string and sending ``[REDACTED]`` as a
    credential.
    """

    id = "databricks"
    label = "Databricks secret scopes"
    package = "databricks-sdk"
    scope_label = "secret scope"
    scope_example = "lab-scope"

    def _client(self):
        try:
            from databricks.sdk import WorkspaceClient  # noqa: PLC0415
        except ImportError as exc:
            raise _SDKMissing(self.package) from exc
        return WorkspaceClient()

    def entries(self, scope: str = "") -> list[VaultEntry]:
        """The keys in one scope, or in every scope this workspace can see.

        ``list_secrets`` returns key names and timestamps and no values -- which
        is the one thing Databricks will happily tell a caller outside a
        notebook, and exactly what somebody writing a reference needs.
        """
        wanted = self._needs_scope(scope)

        def call() -> list[VaultEntry]:
            client = self._client()
            names = [wanted] if wanted else [
                s.name for s in client.secrets.list_scopes() if getattr(s, "name", None)
            ]
            out: list[VaultEntry] = []
            for name in names:
                for item in client.secrets.list_secrets(scope=name):
                    if len(out) >= MAX_ENTRIES:
                        return out
                    key = getattr(item, "key", None)
                    if not key:
                        continue
                    stamp = getattr(item, "last_updated_timestamp", None)
                    out.append(VaultEntry(
                        name=f"{name}#{key}",
                        ref=f"{self.id}:{name}#{key}",
                        detail=f"scope {name}",
                        # Databricks reports epoch milliseconds.
                        updated_at=_epoch_ms(stamp),
                    ))
            return out

        return self._browse(call)

    def _fetch(self, ref: SecretRef) -> str | None:
        scope, key = _split_fragment(ref.path)
        if not key:
            raise SecretUnavailable(
                f"{ref.raw}: a Databricks reference is <scope>#<key>, and this one "
                f"names no key"
            )
        import base64  # noqa: PLC0415

        response = self._client().secrets.get_secret(scope=scope, key=key)
        raw = getattr(response, "value", None)
        if raw is None:
            return None
        value = base64.b64decode(raw).decode("utf-8")
        # The workspace API returns `[REDACTED]` for a caller that may see that
        # a secret exists but not read it. Sending that string as a credential
        # would produce a 401 that looks like a wrong password.
        if value == "[REDACTED]":
            raise SecretUnavailable(
                f"{ref.raw}: Databricks confirms this secret exists but will not "
                f"return its value to this caller. Read it from a notebook, or "
                f"mirror it into a store this build can read."
            )
        return value or None


#: Snowflake identifiers this build will interpolate into ``SHOW SECRETS IN
#: SCHEMA <x>``. There is no bind parameter for an identifier, so the shape
#: Snowflake accepts unquoted is the shape allowed here -- the same rule
#: ``lab.destinations.snowflake`` applies to a table name, for the same reason.
_SNOWFLAKE_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")

#: Where the connection comes from: the environment, exactly as the Snowflake
#: driver's own documentation names it. Ambient, like AWS's region and unlike
#: Azure's vault URL -- a reference that carried an account would put a
#: deployment detail in the corpus, which is what ``secret_ref`` exists to avoid.
SNOWFLAKE_ENV: dict[str, str] = {
    "account": "SNOWFLAKE_ACCOUNT",
    "user": "SNOWFLAKE_USER",
    "password": "SNOWFLAKE_PASSWORD",
    "role": "SNOWFLAKE_ROLE",
    "warehouse": "SNOWFLAKE_WAREHOUSE",
}


def _epoch_ms(stamp: object) -> str | None:
    """Databricks' epoch milliseconds as ISO-8601, or ``None``."""
    if not isinstance(stamp, (int, float)) or not stamp:
        return None
    from datetime import UTC, datetime  # noqa: PLC0415

    return datetime.fromtimestamp(stamp / 1000, UTC).isoformat()


class SnowflakeSecretsProvider(_Vault):
    """``snowflake:<database>.<schema>.<name>`` -- a Snowflake SECRET object.

    The fifth store, and the one that is *not* like the other four, which is
    exactly why it is worth having behind the same interface.

    Snowflake does hold secrets: ``CREATE SECRET`` makes a first-class schema
    object, and ``SHOW SECRETS`` lists them with owner, type and comment. What it
    does not do -- by design, not by permission -- is hand the value back to a
    client session. A secret is readable only from inside a UDF, procedure or
    function handler that was granted it through an ``EXTERNAL ACCESS
    INTEGRATION``. There is no ``SELECT`` that returns one.

    So this provider answers two of the three honestly and refuses the third:

    - ``absent``     Snowflake answered, and there is no such secret object.
    - ``unresolved`` the object exists, and this build cannot read its value.
    - ``resolve``    raises, always, and says why.

    ``present`` is deliberately unreachable, because in this laboratory
    ``present`` means "a request will carry this credential", and no request ever
    will. Reporting a Snowflake secret as available would send an operator away
    believing a run is authenticated, and it would fail at the one moment nobody
    is watching. The right use is the one the message points at: mirror the value
    into a store this build can read, and keep Snowflake's copy for the pipelines
    that run inside Snowflake.
    """

    id = "snowflake"
    label = "Snowflake secrets"
    package = "snowflake-connector-python"
    scope_label = "database.schema"
    scope_example = "LAB.PUBLIC"

    # -- connecting --------------------------------------------------------

    def _connect(self):
        try:
            import snowflake.connector  # noqa: PLC0415
        except ImportError as exc:
            raise _SDKMissing(self.package) from exc

        parameters = {
            key: os.environ[variable]
            for key, variable in SNOWFLAKE_ENV.items()
            if os.environ.get(variable)
        }
        missing = [
            SNOWFLAKE_ENV[k] for k in ("account", "user") if not parameters.get(k)
        ]
        if missing:
            raise SecretUnavailable(
                f"Snowflake is not configured for this process: {', '.join(missing)} "
                f"{'is' if len(missing) == 1 else 'are'} not set. Nothing was "
                f"contacted, and nothing is known about what the account holds."
            )
        return snowflake.connector.connect(**parameters)

    def _show(self, where: str) -> list[dict[str, object]]:
        """``SHOW SECRETS IN <where>`` as dictionaries. Metadata only.

        ``SHOW`` returns a describable result set with no value column in it --
        there is no column here that could carry secret material, which is the
        property that makes listing safe rather than merely careful.
        """
        connection = self._connect()
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(f"SHOW SECRETS IN {where}")
                columns = [c[0].lower() for c in (cursor.description or [])]
                return [dict(zip(columns, row, strict=False)) for row in cursor.fetchall()]
            finally:
                cursor.close()
        finally:
            connection.close()

    @staticmethod
    def _parts(ref: SecretRef) -> tuple[str, str, str]:
        parts = [p.strip() for p in ref.path.split(".")]
        if len(parts) != 3 or not all(_SNOWFLAKE_IDENTIFIER.match(p) for p in parts):
            raise SecretUnavailable(
                f"{ref.raw}: a Snowflake reference is "
                f"snowflake:<database>.<schema>.<name>, in plain identifiers"
            )
        return parts[0], parts[1], parts[2]

    # -- the two questions -------------------------------------------------

    def status(self, ref: SecretRef) -> SecretState:
        """Existence, from ``SHOW SECRETS``. Never ``present``; see the class docstring."""
        try:
            database, schema, name = self._parts(ref)
            rows = self._show(f"SCHEMA {database}.{schema}")
        except _SDKMissing as exc:
            return _missing(exc.package, self.label, ref)
        except SecretUnavailable as exc:
            return SecretState(
                SecretStatus.UNRESOLVED, str(exc), ref=ref.raw, provider=self.id
            )
        except Exception as exc:
            return SecretState(
                SecretStatus.UNRESOLVED,
                f"{self.label} could not be reached: {type(exc).__name__}: {exc}",
                ref=ref.raw, provider=self.id,
            )

        match = next(
            (r for r in rows if str(r.get("name", "")).upper() == name.upper()), None
        )
        if match is None:
            return SecretState(
                SecretStatus.ABSENT,
                f"Snowflake answered, and {database}.{schema} holds no secret "
                f"named {name!r}.",
                ref=ref.raw, provider=self.id,
            )
        kind = str(match.get("secret_type") or "secret").lower()
        return SecretState(
            SecretStatus.UNRESOLVED,
            f"the {kind} object {ref.path} exists. Snowflake does not return a "
            f"secret's value to a client session -- only a UDF or procedure "
            f"granted it through an external access integration can read it -- so "
            f"this build cannot present it as a credential. Mirror the value into "
            f"a store it can read, or run that step inside Snowflake.",
            ref=ref.raw, provider=self.id,
        )

    def resolve(self, ref: SecretRef) -> str | None:
        """Always refuses. There is no client-side read of a Snowflake secret."""
        self._parts(ref)
        raise SecretUnavailable(
            f"{ref.raw}: Snowflake never returns a secret's value to a client "
            f"session. It is readable only from a UDF, procedure or function "
            f"handler granted it through an EXTERNAL ACCESS INTEGRATION. Nothing "
            f"was sent, and no request can be authenticated from this reference."
        )

    def entries(self, scope: str = "") -> list[VaultEntry]:
        """``SHOW SECRETS``, in one schema, one database, or the account."""
        wanted = self._needs_scope(scope)

        def call() -> list[VaultEntry]:
            where = "ACCOUNT"
            if wanted:
                parts = [p.strip() for p in wanted.split(".")]
                if not all(_SNOWFLAKE_IDENTIFIER.match(p) for p in parts) or len(parts) > 2:
                    raise SecretUnavailable(
                        f"{wanted!r} is not a Snowflake database or "
                        f"database.schema, in plain identifiers"
                    )
                where = f"SCHEMA {wanted}" if len(parts) == 2 else f"DATABASE {wanted}"

            out: list[VaultEntry] = []
            for row in self._show(where)[:MAX_ENTRIES]:
                name = str(row.get("name") or "")
                database = str(row.get("database_name") or "")
                schema = str(row.get("schema_name") or "")
                if not (name and database and schema):
                    continue
                created = row.get("created_on")
                comment = str(row.get("comment") or "").strip()
                kind = str(row.get("secret_type") or "").strip()
                out.append(VaultEntry(
                    name=f"{database}.{schema}.{name}",
                    ref=f"{self.id}:{database}.{schema}.{name}",
                    detail=" · ".join(p for p in (kind, comment) if p) or None,
                    updated_at=created.isoformat() if hasattr(created, "isoformat") else None,
                ))
            return out

        return self._browse(call)


__all__ = [
    "MAX_ENTRIES",
    "AWSSecretsManagerProvider",
    "AzureKeyVaultProvider",
    "DatabricksSecretsProvider",
    "GCPSecretManagerProvider",
    "SnowflakeSecretsProvider",
    "VaultEntry",
]

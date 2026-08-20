"""The four managed secret stores, behind one interface.

AWS Secrets Manager, Azure Key Vault, GCP Secret Manager and Databricks secret
scopes. Four products, four SDKs, four addressing schemes -- and exactly the two
questions :class:`~lab.runtime.secrets.SecretProvider` asks, because the
laboratory's read paths must not learn that any of them exist.

**Every SDK is imported inside the method that needs it.** The laboratory, its
test suite and the workbench all run with none of the four installed. A provider
whose SDK is missing does not disappear and does not report ``absent``: it
reports ``unresolved`` with the pip name, which is a statement about this build
rather than about the vault. Collapsing that into "no credential here" is the
defect this whole package was written to make impossible -- it sends an operator
to add a key to a vault that was never read.

**Addressing.** Each provider owns its path grammar, and a ``#fragment`` selects
one key inside a secret that holds a JSON object -- the shape all four support
and all four spell differently::

    aws:prod/lab/ocm#api_key          secret id, then a key in its JSON
    azure:https://v.vault.azure.net/#ocm-api-key   vault URL, then secret name
    gcp:projects/123/secrets/ocm/versions/latest   fully qualified version
    databricks:lab-scope#ocm-api-key               scope, then key

**Nothing here may return a value from ``status``.** Rendering a list of
destinations calls ``status`` once per row; a ``status`` that fetched values
would turn drawing a page into fetching every credential the workspace knows.
"""

from __future__ import annotations

import json

from lab.runtime.secrets import (
    MIN_REDACTABLE_LENGTH,
    SecretRef,
    SecretState,
    SecretStatus,
    SecretUnavailable,
)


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

    def _fetch(self, ref: SecretRef) -> str | None:  # pragma: no cover - abstract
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

    def _fetch(self, ref: SecretRef) -> str | None:
        try:
            import boto3  # noqa: PLC0415
        except ImportError as exc:
            raise _SDKMissing(self.package) from exc

        secret_id, fragment = _split_fragment(ref.path)
        client = boto3.client("secretsmanager")
        response = client.get_secret_value(SecretId=secret_id)
        payload = response.get("SecretString")
        if payload is None:
            raise SecretUnavailable(
                f"{ref.raw}: that secret holds binary data, which this build does "
                f"not decode"
            )
        return _select(payload, fragment, ref=ref)


class AzureKeyVaultProvider(_Vault):
    """``azure:<vault-url>#<secret-name>``.

    The vault URL is part of the reference because one workspace routinely reads
    from several vaults, and Azure has no ambient "current vault" the way AWS
    has a current region.
    """

    id = "azure"
    label = "Azure Key Vault"
    package = "azure-keyvault-secrets azure-identity"

    def _fetch(self, ref: SecretRef) -> str | None:
        try:
            from azure.identity import DefaultAzureCredential  # noqa: PLC0415
            from azure.keyvault.secrets import SecretClient  # noqa: PLC0415
        except ImportError as exc:
            raise _SDKMissing(self.package) from exc

        vault_url, name = _split_fragment(ref.path)
        if not name:
            raise SecretUnavailable(
                f"{ref.raw}: an Azure reference is <vault-url>#<secret-name>, and "
                f"this one names no secret"
            )
        client = SecretClient(vault_url=vault_url, credential=DefaultAzureCredential())
        return client.get_secret(name).value or None


class GCPSecretManagerProvider(_Vault):
    """``gcp:projects/<p>/secrets/<s>/versions/<v>[#<json-key>]``.

    A bare ``projects/<p>/secrets/<s>`` is completed with ``/versions/latest``,
    because a reference with no version is almost always a person meaning
    "current" rather than a person who forgot that versions exist.
    """

    id = "gcp"
    label = "GCP Secret Manager"
    package = "google-cloud-secret-manager"

    def _fetch(self, ref: SecretRef) -> str | None:
        try:
            from google.cloud import secretmanager  # noqa: PLC0415
        except ImportError as exc:
            raise _SDKMissing(self.package) from exc

        name, fragment = _split_fragment(ref.path)
        if "/versions/" not in name:
            name = f"{name.rstrip('/')}/versions/latest"
        client = secretmanager.SecretManagerServiceClient()
        response = client.access_secret_version(request={"name": name})
        payload = response.payload.data.decode("utf-8")
        return _select(payload, fragment, ref=ref)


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

    def _fetch(self, ref: SecretRef) -> str | None:
        try:
            from databricks.sdk import WorkspaceClient  # noqa: PLC0415
        except ImportError as exc:
            raise _SDKMissing(self.package) from exc

        scope, key = _split_fragment(ref.path)
        if not key:
            raise SecretUnavailable(
                f"{ref.raw}: a Databricks reference is <scope>#<key>, and this one "
                f"names no key"
            )
        import base64  # noqa: PLC0415

        response = WorkspaceClient().secrets.get_secret(scope=scope, key=key)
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


__all__ = [
    "AWSSecretsManagerProvider",
    "AzureKeyVaultProvider",
    "DatabricksSecretsProvider",
    "GCPSecretManagerProvider",
]

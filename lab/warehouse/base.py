"""What a warehouse is to Forge API, said once, so the seventh costs one module.

Snowflake was the first system this could reach and for a while the only one,
so its name was written into the connection model, the connection test, the
dataset preview, the load and the interface. A second system done the same way
would have meant a second copy of each. Instead every system is a
:class:`Warehouse`: which configuration keys open a session, how a resolved
credential becomes one, what a preview runs before the person's query, and the
SQL a load needs — the type of the column the record lands in, how bound JSON
becomes that type, which placeholder the driver binds with. Everything above
this module asks the record and never the name.

**The credential is still never configuration.** Every warehouse names where its
secret lives in ``secret_ref`` and resolves it once, at the moment of connecting,
behind a redactor armed before the driver is imported. What the secret *is*
differs — a password, a personal access token, a service-account key — and each
:class:`AuthMethod` says which, so the form can ask for the right thing and the
redactor knows what to hide. A method may need no secret at all (a managed
identity, application-default credentials, an AWS profile), or more than one
(a private key and its passphrase, an access key and a session token): the
extras are *references* in the configuration, resolved the same way and hidden
the same way at the moment of connecting, and never values.

**Every method a driver documents is listed, and not every one can run here.**
A browser sign-in needs a browser on the machine the server is not; those
methods are marked interactive, offered so the answer to "does it support X" is
honest, and refused with a sentence rather than a hang.

**Four outcomes, not two.** ``ok`` and ``failed`` are the obvious pair.
``blocked`` means Forge API declined to try — no reference, no secret, missing
configuration — which is a statement about us, not about the warehouse.
``unsupported`` means the driver is not installed, which is a statement about
this build. Collapsing either into ``failed`` would report "your warehouse is
unreachable" about a warehouse nobody contacted.

Every driver is an optional extra (``uv sync --extra <name>``), imported inside
the function that connects, so the rest of Forge API — the whole test suite
included — runs with none of them installed.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from lab.core.redaction import Redactor

#: The statement a connection test is allowed to run. A literal, not a
#: parameter: the test exists to prove a session can be opened, and anything
#: else would make it a query interface nobody asked for. Every system here
#: accepts it.
PROBE = "SELECT 1"

OK = "ok"
FAILED = "failed"
BLOCKED = "blocked"
UNSUPPORTED = "unsupported"


class CredentialUnavailable(RuntimeError):
    """No secret could be presented, and nothing was sent.

    Carries the reason already redacted, so a caller can put it straight into a
    ``blocked`` result without thinking about what it might contain.
    """


@dataclass(frozen=True)
class Credential:
    """A resolved secret, a redactor that already knows it, and the way to more.

    The three travel together on purpose. A secret without its redactor is a
    value somebody has to remember to scrub, and "somebody has to remember" is
    how a credential ends up in a log. ``password`` is the field's name for
    history's sake; for some methods it is a token, a key, or empty. A method
    that names a second secret — a passphrase, a session token, a certificate —
    gets it through :meth:`resolve`, which hides it before returning it.
    """

    password: str
    redactor: Redactor
    resolver: Callable[[str], str | None] | None = None

    def resolve(self, reference: str | None) -> str | None:
        """Another secret this connection names, resolved and hidden the same way.

        ``None`` for an empty reference, so an optional passphrase is simply
        not given. Anything that resolves is registered with the redactor
        before it is returned.

        :raises CredentialUnavailable: when the reference will not resolve.
        """
        if not reference:
            return None
        resolver = self.resolver
        if resolver is None:  # pragma: no cover - exercised via injection in tests
            from lab.runtime.secrets import default_resolver  # noqa: PLC0415

            resolver = default_resolver().resolve
        try:
            value = resolver(reference)
        except Exception as exc:
            raise CredentialUnavailable(
                f"the credential behind {reference!r} could not be resolved: "
                f"{self.redactor.text(f'{type(exc).__name__}: {exc}')}. Nothing was sent"
            ) from exc
        if not value:
            raise CredentialUnavailable(
                f"no value is available at {reference!r}. Nothing was sent"
            )
        self.redactor.register(value)
        return value


def credential_for(
    secret_ref: str | None,
    *,
    resolve_secret: Callable[[str], str | None] | None = None,
    required: bool = True,
) -> Credential:
    """Resolve ``secret_ref``, and arm a redactor with what comes back.

    Only the steps that are identical everywhere live here: no reference, a
    reference that will not resolve, and a reference that resolves to nothing.
    Whether the entity is configured enough to attempt anything is the caller's
    decision — those refusals need to name the thing being connected.

    ``required=False`` is for a method that needs no secret of its own: a
    managed identity, application-default credentials, an AWS profile. The
    credential then carries an empty password and a redactor that is still
    armed by whatever :meth:`Credential.resolve` is asked for later.

    :raises CredentialUnavailable: with a detail already safe to display.
    """
    resolver = resolve_secret
    if resolver is None:  # pragma: no cover - exercised via injection in tests
        from lab.runtime.secrets import default_resolver  # noqa: PLC0415

        resolver = default_resolver().resolve

    # A fresh redactor per call. It is armed below with this secret and nothing
    # else, so it cannot outlive the value it exists to hide.
    redactor = Redactor()

    if not secret_ref:
        if not required:
            return Credential(password="", redactor=redactor, resolver=resolver)
        raise CredentialUnavailable(
            "no credential reference is set on this connection, so there is no "
            "secret to present. This is a configuration gap, not a failure to "
            "connect"
        )

    try:
        secret = resolver(secret_ref)
    except Exception as exc:
        raise CredentialUnavailable(
            f"the credential behind {secret_ref!r} could not be resolved: "
            f"{redactor.text(f'{type(exc).__name__}: {exc}')}. Nothing was sent"
        ) from exc

    if not secret:
        raise CredentialUnavailable(
            f"no value is available at {secret_ref!r}. Nothing was sent"
        )

    # Registered before the driver exists, so a driver exception that quotes the
    # secret cannot carry it out of the calling function.
    redactor.register(secret)
    return Credential(password=secret, redactor=redactor, resolver=resolver)


@dataclass(frozen=True)
class AuthMethod:
    """One way a warehouse accepts a credential, as its driver documents it.

    A method adds configuration keys to the warehouse's own — a client id, a
    region, an identity provider — and says what ``secret_ref`` points at, or
    that it points at nothing. Keys ending in ``_ref`` are references to further
    secrets, resolved at the moment of connecting; a value never sits in a
    configuration file under any name.
    """

    #: The ``auth_method`` a connection carries. Stable, in the files.
    id: str
    label: str
    required: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()
    #: Configuration keys whose value is a *reference* to a further secret.
    references: tuple[str, ...] = ()
    help: dict[str, str] = field(default_factory=dict)
    placeholders: dict[str, str] = field(default_factory=dict)
    #: What ``secret_ref`` points at: ``password``, ``personal access token``,
    #: ``private key (PEM)``... ``None`` when the method needs no secret of its
    #: own, and the form then has no reference to ask for.
    secret_kind: str | None = "password"
    secret_placeholder: str = ""
    secret_help: str = ""
    #: Needs a browser on this machine. Listed so the answer to "does it
    #: support X" is honest; refused at the moment of connecting, by name.
    interactive: bool = False
    notes: str = ""

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(self.required + self.optional + self.references)

    @property
    def needs_secret(self) -> bool:
        return self.secret_kind is not None

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "required": list(self.required),
            "optional": list(self.optional),
            "references": list(self.references),
            "help": dict(self.help),
            "placeholders": dict(self.placeholders),
            "secret_kind": self.secret_kind,
            "secret_placeholder": self.secret_placeholder,
            "secret_help": self.secret_help,
            "interactive": self.interactive,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class Dialect:
    """The SQL a load needs that differs between systems, and nothing else.

    The load itself is one function: create the table if it is absent, truncate
    if asked, insert the records as JSON beside their provenance. What differs
    is the type the JSON lands in and how a bound string becomes it, the driver's
    placeholder, and — for two systems — the shape of "create if absent".
    """

    #: The type of the column the record lands in: the decision *not* to infer
    #: a schema, per system. ``VARIANT``, ``JSONB``, ``SUPER``, ``JSON`` — or
    #: plain text where the system has no semi-structured type.
    record_type: str
    string_type: str
    timestamp_type: str
    #: What the driver binds with: ``%s`` or ``?``.
    placeholder: str
    #: How a bound text placeholder becomes :attr:`record_type`, with ``{p}``
    #: standing for the placeholder: ``PARSE_JSON({p})``, ``{p}::jsonb``,
    #: ``JSON_PARSE({p})``, or ``{p}`` where the column is text.
    json_expression: str
    #: Snowflake will not accept ``PARSE_JSON`` inside ``VALUES``; the rows go
    #: through ``INSERT ... SELECT ... FROM VALUES`` there and nowhere else.
    select_from_values: bool = False
    #: How many bind parameters one statement may carry. ``None`` for a system
    #: whose limit is not worth pacing. Databricks allows 255 and SQL Server
    #: 2 100, which is what makes this a property rather than a constant.
    max_parameters: int | None = None
    #: ``(table, columns)`` to a statement, where the default
    #: ``CREATE TABLE IF NOT EXISTS`` is not the system's syntax.
    create_table: Callable[[str, str], str] | None = None
    #: ``(schema)`` to a statement, same reason.
    create_schema: Callable[[str], str] | None = None


@dataclass(frozen=True)
class Warehouse:
    """One system Forge API can read a dataset from and load a plan into."""

    #: The ``type`` a connection carries. Lower-case, stable, in the files.
    id: str
    label: str
    #: ``uv sync --extra <extra>`` installs the driver.
    extra: str
    #: The module the extra provides; probed with ``find_spec`` so the interface
    #: can say "not installed" before anybody presses Test.
    driver: str
    #: Configuration keys needed before a session can be opened.
    required: tuple[str, ...]
    #: Session context; nothing here is needed to answer :data:`PROBE`.
    optional: tuple[str, ...]
    #: What a *query* needs that a connection test does not — Snowflake's
    #: warehouse, and for most systems nothing.
    query_required: tuple[str, ...]
    #: One sentence per key, for the form.
    help: dict[str, str]
    #: The keyword the driver takes the primary secret under. An injected
    #: ``connect`` in a test receives it under this name too, so a fake sees
    #: what the driver would.
    secret_parameter: str
    #: ``(config, credential)`` to an open DB-API connection, dispatching on
    #: ``config["auth_method"]``. Imports the driver inside, so an
    #: ``ImportError`` here means ``unsupported``.
    connect: Callable[[dict[str, Any], Credential], Any]
    dialect: Dialect
    #: Every way the driver documents to present a credential. The first is
    #: the default, and what a connection written before methods existed uses.
    auth_methods: tuple[AuthMethod, ...]
    #: A statement run before the person's query — a timeout, a tag — or
    #: ``None`` where the system offers nothing worth setting.
    session_setup_sql: Callable[[str], str | None] = lambda tag: None
    #: ``cursor.description`` type codes to names, for the preview's columns.
    type_name: Callable[[Any], str] = lambda code: str(code)
    placeholders: dict[str, str] = field(default_factory=dict)
    #: A paragraph for the guide: what is worth knowing before the first test.
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.auth_methods:
            raise ValueError(f"{self.id}: a warehouse needs at least one auth method")

    @property
    def keys(self) -> frozenset[str]:
        """The warehouse's own keys, before any method adds its own."""
        return frozenset(self.required + self.optional)

    @property
    def default_method(self) -> AuthMethod:
        return self.auth_methods[0]

    def method(self, method_id: str | None) -> AuthMethod:
        """The method a connection names, the default when it names none."""
        if not method_id:
            return self.default_method
        for candidate in self.auth_methods:
            if candidate.id == method_id:
                return candidate
        raise LookupError(
            f"unknown auth_method {method_id!r} for {self.id}; known: "
            f"{[m.id for m in self.auth_methods]}"
        )

    def keys_for(self, method: AuthMethod) -> frozenset[str]:
        """Everything a connection using ``method`` may carry in ``config``."""
        return self.keys | {"auth_method"} | method.keys

    # The default method's answers, by the names the interface learnt first.
    @property
    def secret_kind(self) -> str | None:
        return self.default_method.secret_kind

    @property
    def secret_placeholder(self) -> str:
        return self.default_method.secret_placeholder

    @property
    def secret_help(self) -> str:
        return self.default_method.secret_help

    def installed(self) -> bool:
        """Whether the driver can be imported in this build."""
        try:
            return importlib.util.find_spec(self.driver) is not None
        except (ModuleNotFoundError, ValueError):
            return False

    def unsupported_detail(self, redactor: Redactor, exc: BaseException) -> str:
        return (
            f"the {self.label} driver is not installed in this build. Install the "
            f"optional extra: uv sync --extra {self.extra} "
            f"({redactor.text(str(exc))})"
        )

    def describe(self) -> dict[str, Any]:
        """The record, for the interface. Nothing here is a credential."""
        return {
            "type": self.id,
            "label": self.label,
            "extra": self.extra,
            "installed": self.installed(),
            "required": list(self.required),
            "optional": list(self.optional),
            "query_required": list(self.query_required),
            "help": dict(self.help),
            "placeholders": dict(self.placeholders),
            "secret_kind": self.secret_kind,
            "secret_placeholder": self.secret_placeholder,
            "secret_help": self.secret_help,
            "auth_methods": [m.describe() for m in self.auth_methods],
            "record_type": self.dialect.record_type,
            "notes": self.notes,
        }


def open_session(
    warehouse: Warehouse,
    config: dict[str, Any],
    credential: Credential,
    *,
    connect: Callable[..., Any] | None = None,
) -> Any:
    """Open a session on ``warehouse`` from ``config`` plus the resolved secret.

    ``connect`` is injectable so every decision tree above this can be tested
    without a warehouse or a driver; it receives the configuration as keywords
    and the secret under the driver's own name for it. An ``ImportError`` from
    the real path propagates unchanged: it means the driver is absent, which is
    ``unsupported`` rather than ``failed``, and only the caller knows how to say
    that about the entity it is connecting.
    """
    if connect is not None:
        return connect(**{**config, warehouse.secret_parameter: credential.password})
    return warehouse.connect(config, credential)


__all__ = [
    "AuthMethod",
    "BLOCKED",
    "FAILED",
    "OK",
    "PROBE",
    "UNSUPPORTED",
    "Credential",
    "CredentialUnavailable",
    "Dialect",
    "Warehouse",
    "credential_for",
    "open_session",
]

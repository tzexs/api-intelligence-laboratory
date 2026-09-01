"""A Dataset: one saved SQL query, belonging to one Connection.

The source a pipeline reads from. It holds a query and a *reference* to the
connection that query runs on — never a copy of that connection's configuration
and never a credential, for the same reason an ingestion plan holds neither: the
connection is one thing in the workspace, and a dataset that carried its own
copy would drift from it the first time somebody fixed an account identifier.

**On the name.** ``dataset`` is the industry term for exactly this, and it is
deliberately *not* ``Model`` — that word already means too many things here.
Note that :attr:`lab.projects.model.IngestionPlan.dataset_path` uses "dataset"
in an older and unrelated sense: the JSON path inside an API response where the
records live (``$.data``). The two never appear in the same sentence, and the
older one is always the compound ``dataset_path``, but a rename of that field to
``record_path`` would remove the collision entirely and is worth doing.

**Read-only, by construction where it can be and by refusal where it cannot.**
See :func:`normalised_sql`.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: How a preview begins. Anything else is refused before it reaches a warehouse.
READ_PREFIXES: tuple[str, ...] = ("select", "with")

#: Comment forms stripped before deciding what the statement starts with, so a
#: query that opens with an explanatory paragraph is not mistaken for one that
#: opens with a keyword nobody recognises. Pasted SQL frequently does this.
_LINE_COMMENT = re.compile(r"--[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)


def now() -> datetime:
    return datetime.now(UTC)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(name).strip().lower()).strip("-")
    return slug or "untitled"


def normalised_sql(sql: str) -> str:
    """``sql`` with trailing whitespace and a trailing ``;`` removed, or a refusal.

    Two rules, and it is worth being exact about what each is for.

    **One statement.** A trailing semicolon is stripped, because typing one is a
    habit rather than an intention. A semicolon anywhere else means a second
    statement, and a "preview" that runs two statements is a preview that can
    write. Refused.

    **It has to read.** The statement must begin with ``SELECT`` or ``WITH``.

    This is **not a security boundary and must not be described as one.** It
    catches mistakes — a pasted ``DELETE``, a script with two statements — and a
    determined person can defeat it, because deciding what arbitrary SQL does
    requires a parser this does not have. The actual boundary is the Snowflake
    role the connection authenticates as: give it ``SELECT`` and nothing else,
    and the warehouse enforces what this function merely encourages. That
    guidance belongs in the interface, and it is there.

    What this *does* buy, and the reason it is worth having: because the
    statement is known to be a single read, the 100-row cap in
    :mod:`lab.datasets.preview` cannot be evaded by appending a second query, and
    the preview never has to reason about what a multi-statement result set means.
    """
    text = (sql or "").strip()
    if not text:
        raise ValueError("a dataset needs a query")

    text = text.rstrip().rstrip(";").rstrip()
    if not text:
        raise ValueError("a dataset needs a query")

    # Only for the two checks below. The stored and executed SQL keeps every
    # comment the person wrote — they are how a query explains itself.
    bare = _BLOCK_COMMENT.sub(" ", _LINE_COMMENT.sub(" ", text)).strip()

    if ";" in bare:
        raise ValueError(
            "a dataset is one statement. A preview that runs several statements is "
            "a preview that can write, so the semicolon between them is refused"
        )

    head = bare.split(None, 1)[0].lower() if bare.split() else ""
    if head not in READ_PREFIXES:
        raise ValueError(
            f"a dataset reads: its query must start with "
            f"{' or '.join(p.upper() for p in READ_PREFIXES)}, and this one starts "
            f"with {head.upper() or 'nothing'!r}. Grant the connection's Snowflake "
            f"role SELECT only if you want that enforced by the warehouse too"
        )
    return text


class Dataset(BaseModel):
    """A saved query on a connection. No credential, no connection config."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    description: str | None = None
    #: The connection this query runs on, by id. Required: a query with no
    #: system to run against is not a half-configured dataset, it is a note.
    connection_id: str
    sql: str
    notes: str | None = None

    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

    @field_validator("connection_id")
    @classmethod
    def _needs_a_connection(cls, v: str) -> str:
        if not (v or "").strip():
            raise ValueError("a dataset belongs to a connection; none was given")
        return v.strip()

    @field_validator("sql")
    @classmethod
    def _reads_one_statement(cls, v: str) -> str:
        return normalised_sql(v)

    def touched(self, **updates: Any) -> Dataset:
        return self.model_copy(update={**updates, "updated_at": now()})

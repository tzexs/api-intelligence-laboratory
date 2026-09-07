"""One API's standing: who owns it, who imported it, and who vouched for it.

Four states, and the transitions between them are the product's review process::

    personal  --submit-->  submitted  --approve-->  published
                              |  \\--reject-------->  rejected
                              \\--withdraw------->  personal

``rejected`` is a state rather than a deletion, and that is deliberate: an admin
who declines an API has said something the person who submitted it needs to
read, and silently dropping the submission back to ``personal`` would lose both
the answer and the reason. Nothing about the API is changed by any of it -- a
rejected API still works perfectly well in the library of whoever built it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: In somebody's own library. The state every API starts in.
PERSONAL = "personal"
#: Offered to the Store, awaiting an admin.
SUBMITTED = "submitted"
#: Credentialed by an admin. Anybody may import it.
PUBLISHED = "published"
#: An admin declined it, with a reason attached.
REJECTED = "rejected"

STATES: frozenset[str] = frozenset({PERSONAL, SUBMITTED, PUBLISHED, REJECTED})


def now() -> datetime:
    return datetime.now(UTC)


class LibraryEntry(BaseModel):
    """The standing of one API. A reference by corpus id, never a copy."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    api_id: str
    state: str = PERSONAL

    #: The user who added it. ``None`` for everything that existed before
    #: accounts did, which is a real state and reads as "the workspace's" --
    #: never as "nobody's", which would hide it from every library.
    owner: str | None = None

    #: Users who took it out of the Store, from before holdings had a table.
    #: The owner is not listed here; they have it because they made it. New
    #: holdings are rows (``library_entry``, see :mod:`lab.store`); what a file
    #: declares here is still honoured and mirrored into the same table, so a
    #: file written by hand keeps working and nothing has two records.
    members: tuple[str, ...] = ()

    submitted_by: str | None = None
    submitted_at: datetime | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    #: Why an admin published or declined it. Read by the person who submitted.
    review_note: str | None = None

    created_at: datetime = Field(default_factory=now)
    updated_at: datetime = Field(default_factory=now)

    @field_validator("state")
    @classmethod
    def _known_state(cls, value: str) -> str:
        if value not in STATES:
            raise ValueError(f"unknown library state {value!r}; known: {sorted(STATES)}")
        return value

    @field_validator("members", mode="before")
    @classmethod
    def _clean_members(cls, v: Any) -> Any:
        if v is None:
            return ()
        if isinstance(v, str):
            v = [v]
        seen: set[str] = set()
        out: list[str] = []
        for member in v:
            cleaned = str(member).strip()
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            out.append(cleaned)
        return tuple(out)

    @property
    def published(self) -> bool:
        return self.state == PUBLISHED

    def held_by(self, user_id: str | None) -> bool:
        """Whether this API is in that person's library, by the file alone.

        An entry with no owner is in everybody's: it predates accounts, it is
        already on this machine, and hiding the existing corpus behind an
        ownership record nobody wrote would make the tool look empty the moment
        the first account was declared.

        **Unless it is offered in the Store.** A published API is the Store's to
        hand out and is yours when you took it, and taking is a row rather than
        a line in this file -- so the workbench decides that case with the
        database beside it (``Workbench._holds``), and this method is the file's
        half of the answer.
        """
        if self.owner is None:
            return True
        if user_id is None:
            return True
        return user_id == self.owner or user_id in self.members

    def with_member(self, user_id: str) -> LibraryEntry:
        if user_id == self.owner or user_id in self.members:
            return self
        return self.model_copy(
            update={"members": (*self.members, user_id), "updated_at": now()}
        )

    def without_member(self, user_id: str) -> LibraryEntry:
        return self.model_copy(
            update={
                "members": tuple(m for m in self.members if m != user_id),
                "updated_at": now(),
            }
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "api_id": self.api_id,
            "state": self.state,
            "owner": self.owner,
            "members": list(self.members),
            "submitted_by": self.submitted_by,
            "submitted_at": self.submitted_at.isoformat() if self.submitted_at else None,
            "reviewed_by": self.reviewed_by,
            "reviewed_at": self.reviewed_at.isoformat() if self.reviewed_at else None,
            "review_note": self.review_note,
        }

    def touched(self, **updates: Any) -> LibraryEntry:
        return self.model_copy(update={**updates, "updated_at": now()})

"""Whose API this is, and whether the team has vouched for it.

Two libraries that must not be confused, and the whole package exists to keep
them apart:

**A personal library** is what one person has. They added it, from a document or
by hand, and nobody has checked it. It is theirs, it may be wrong, and that is
fine -- most integration work starts with an API somebody is still figuring out.

**The Store** is the product's library. An API is in it because an admin looked
at it and credentialed it, and *that is the only thing publication means*. Once
it is there anybody can import it into their own library and start from a
configuration somebody stood behind. A word anybody could give would not be
worth anything, which is why approving is the one action a ``user`` cannot take.

What this package records is that judgement, and only that::

    library/<api_id>.yaml     owner, state, who imported it, who reviewed it

Nothing about the API itself lives here. The base URL, the auth block, the
endpoints and the budget stay in ``corpus/<api>/``, exactly as a project holds a
reference and never a copy. Publication is a fact about people, not about the
API, and putting it in ``api.yaml`` would make an operator's edit to a URL look
like a change to the team's endorsement.
"""

from __future__ import annotations

from lab.library.model import (
    PERSONAL,
    PUBLISHED,
    REJECTED,
    STATES,
    SUBMITTED,
    LibraryEntry,
)
from lab.library.registry import (
    LibraryError,
    LoadedLibrary,
    delete_entry,
    entry_for,
    load_library,
    save_entry,
)

__all__ = [
    "PERSONAL",
    "PUBLISHED",
    "REJECTED",
    "STATES",
    "SUBMITTED",
    "LibraryEntry",
    "LibraryError",
    "LoadedLibrary",
    "delete_entry",
    "entry_for",
    "load_library",
    "save_entry",
]

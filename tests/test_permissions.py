"""The role vocabulary, and the one thing that keeps its two homes honest."""

from __future__ import annotations

import pytest

from lab.access import model as access_model

pytest.importorskip("sqlalchemy")

from lab.db import models as db_models  # noqa: E402


def test_the_two_role_vocabularies_agree():
    """`lab.access.model` names them; `lab.db.models` constrains the column.

    They are declared twice on purpose — importing one from the other would drag
    the whole runtime secrets stack into the schema module — so something has to
    notice when they drift. This is that something.
    """
    assert set(access_model.ROLES) == set(db_models.WORKSPACE_ROLES)


def test_the_old_user_role_maps_to_operator():
    """Nobody's capability changes on the day the vocabulary lands.

    `user` could already execute against real APIs, so it becomes `operator`.
    Mapping it to `member` would be a permission change disguised as a rename.
    """
    assert access_model.USER == db_models.OPERATOR


def test_roles_are_ordered_by_capability():
    """The tuple's order is meaning, not taste — it is the ladder."""
    assert db_models.WORKSPACE_ROLES == (
        db_models.VIEWER, db_models.MEMBER, db_models.OPERATOR,
        db_models.ADMIN, db_models.OWNER,
    )

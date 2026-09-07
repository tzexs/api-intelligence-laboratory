"""Two accounts on one installation are two workspaces.

Proposal 0013 §7, question 1, and the last thing between this repository and a
second instance. Everything a customer owns has been rows since step 4, and
the row-level policies have been enforced since Proposal 0007 -- but the
workspace was derived from the *directory name*, so every account on one
installation scoped to the same one and the isolation had nothing to isolate.

What has to be true now:

**Two people do not see each other's work.** The point of the change, and the
one assertion that would matter on the day somebody else signs up.

**The first account keeps what is already there.** Every laptop that has run
this has one workspace holding everything made before anybody signed up.
Handing that person a fresh empty one would look exactly like data loss.

**A laptop with no accounts is unchanged.** Nothing is set, and the service
falls back to the workspace for the directory, which is what every
command-line path gets too.

**The choice does not leak between requests.** A workspace left set on a
recycled context is the next request reading the wrong rows.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lab.db.records import Records, current_workspace, ensure_local_workspace
from lab.workbench.app import create_app

CONNECTION = {
    "name": "Analytics", "type": "snowflake",
    "config": {"account": "ab12345.eu-west-1", "user": "READER",
               "warehouse": "COMPUTE_WH", "database": "RAW", "schema": "PUBLIC"},
    "secret_ref": "env:SNOWFLAKE_PASSWORD",
}


@pytest.fixture
def client(root: Path) -> TestClient:
    (root / "corpus").mkdir(exist_ok=True)
    return TestClient(create_app(root))


def _sign_up(client: TestClient, address: str) -> None:
    body = client.post("/api/auth/signup", json={
        "email": address, "password": "a-long-enough-password",
        "confirmation": "a-long-enough-password",
    }).json()
    client.get(f"/api/auth/confirm?token={body['confirm_url'].split('token=')[1]}")


def _sign_in(client: TestClient, address: str) -> None:
    assert client.post("/api/auth/login", json={
        "user": address, "password": "a-long-enough-password",
    }).status_code == 200, address


def _sign_out(client: TestClient) -> None:
    client.post("/api/auth/logout")


def test_two_accounts_do_not_see_each_others_work(client: TestClient):
    """The whole change, in one assertion."""
    _sign_up(client, "ada@example.com")
    _sign_up(client, "grace@example.com")

    _sign_in(client, "ada@example.com")
    assert client.post("/api/projects", json={"name": "Ada's"}).status_code == 200
    assert client.post("/api/connections", json=CONNECTION).status_code == 200
    _sign_out(client)

    _sign_in(client, "grace@example.com")
    assert client.get("/api/projects").json()["projects"] == []
    assert client.get("/api/connections").json()["connections"] == []
    assert client.post("/api/projects", json={"name": "Grace's"}).status_code == 200
    _sign_out(client)

    _sign_in(client, "ada@example.com")
    listed = [p["id"] for p in client.get("/api/projects").json()["projects"]]
    assert listed == ["ada-s"]


def test_the_same_id_in_two_workspaces_is_two_objects(client: TestClient):
    """The names do not collide, because the uniqueness is per workspace."""
    _sign_up(client, "ada@example.com")
    _sign_up(client, "grace@example.com")

    for address in ("ada@example.com", "grace@example.com"):
        _sign_in(client, address)
        created = client.post("/api/projects", json={"name": "Rent roll"})
        assert created.status_code == 200, created.text
        _sign_out(client)

    _sign_in(client, "grace@example.com")
    assert [p["id"] for p in client.get("/api/projects").json()["projects"]] == ["rent-roll"]


def test_the_first_account_keeps_what_the_machine_already_had(client: TestClient, root: Path):
    """An existing install must not look like it lost everything on sign-up."""
    before = client.post("/api/projects", json={"name": "Made before anybody signed up"})
    assert before.status_code == 200

    _sign_up(client, "ada@example.com")
    _sign_in(client, "ada@example.com")

    assert [p["id"] for p in client.get("/api/projects").json()["projects"]] == [
        "made-before-anybody-signed-up"
    ]


def test_a_second_account_starts_empty_rather_than_adopting_the_machine(
    client: TestClient
):
    client.post("/api/projects", json={"name": "On the machine"})
    _sign_up(client, "ada@example.com")
    _sign_up(client, "grace@example.com")

    _sign_in(client, "ada@example.com")  # adopts what was there
    assert client.get("/api/projects").json()["projects"] != []
    _sign_out(client)

    _sign_in(client, "grace@example.com")
    assert client.get("/api/projects").json()["projects"] == []


def test_with_nobody_signed_in_the_directory_is_the_workspace(
    client: TestClient, root: Path
):
    """The laptop, unchanged. Every command-line path gets this too."""
    client.post("/api/projects", json={"name": "Local"})

    records = Records.local(root)
    assert records.workspace_id == ensure_local_workspace(records.engine, root)
    from lab.projects import registry as projects_mod

    assert projects_mod.project_ids(records) == ["local"]


def test_the_choice_does_not_survive_the_request_that_made_it(client: TestClient):
    """A workspace left set is the next request reading the wrong rows."""
    _sign_up(client, "ada@example.com")
    _sign_in(client, "ada@example.com")
    client.get("/api/projects")

    assert current_workspace.get() is None


def test_a_membership_is_the_answer_for_good(client: TestClient, root: Path):
    """Once written, this never moves somebody between workspaces."""
    from sqlalchemy import func, select

    from lab.db.models import WorkspaceMember

    _sign_up(client, "ada@example.com")
    _sign_in(client, "ada@example.com")
    client.get("/api/projects")
    client.get("/api/projects")
    client.get("/api/connections")

    records = Records.local(root)
    with records.session() as session:
        assert session.execute(
            select(func.count()).select_from(WorkspaceMember)).scalar_one() == 1

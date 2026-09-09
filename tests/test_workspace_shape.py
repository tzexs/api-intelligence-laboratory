"""The way in: which workspace this is, what it is called, and what has run.

The home screen and the switcher above it. Three things worth pinning, and
two of them are bugs this found.

**A name grants nothing.** It is tempting to read a well-named workspace as a
privileged one, and the schema refuses that: what somebody may do to the
*estate* is a `platform_role` on their account, and `lab.access.permissions`
keeps the two capability sets in separate enums so one cannot satisfy the
other. Naming a workspace "Forge Central Command" makes it no more powerful
than naming it "test", and the rename route cannot be used to say otherwise.

**A rename survives the mirror.** `bench db sync` runs on every write, and
`ensure_local_workspace` was resetting the name to the directory's on each
pass — so a rename was undone within seconds of being made.

**The chart answers a question rather than drawing thirty bars.** Every day in
the window is returned, including the empty ones: a chart that skipped them
would draw a busy fortnight and a quiet one as the same picture.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lab.db.records import Records, ensure_local_workspace
from lab.workbench.app import create_app


@pytest.fixture
def client(root: Path) -> TestClient:
    (root / "corpus").mkdir(exist_ok=True)
    return TestClient(create_app(root))


# ---------------------------------------------------------------------------
# Which workspace this is
# ---------------------------------------------------------------------------


def test_the_home_screen_says_which_workspace_it_is_about(client: TestClient):
    """The switcher reads this. Everything below the switcher is scoped to it."""
    body = client.get("/api/home").json()
    assert body["workspace"]["id"]
    assert body["workspace"]["name"]
    assert body["workspace"]["slug"].startswith("local-")


def test_with_no_account_the_picker_offers_the_one_workspace_there_is(
    client: TestClient
):
    """The honest answer on a laptop, rather than an empty list."""
    body = client.get("/api/workspaces").json()
    assert len(body["workspaces"]) == 1
    assert body["workspaces"][0]["current"] is True
    assert body["workspaces"][0]["id"] == body["current"]


# ---------------------------------------------------------------------------
# Naming it
# ---------------------------------------------------------------------------


def test_a_workspace_can_be_named_and_the_name_sticks(client: TestClient):
    named = client.put("/api/workspaces/current",
                       json={"name": "Forge Central Command"})
    assert named.status_code == 200, named.text
    assert named.json()["name"] == "Forge Central Command"
    assert client.get("/api/home").json()["workspace"]["name"] == "Forge Central Command"


def test_a_rename_survives_the_mirror(client: TestClient, root: Path):
    """`bench db sync` runs on every write, and used to reset the name."""
    from lab.db.sync import sync_workspace

    client.put("/api/workspaces/current", json={"name": "Forge Central Command"})
    sync_workspace(root, Records.local(root).engine)

    assert client.get("/api/home").json()["workspace"]["name"] == "Forge Central Command"


def test_naming_a_workspace_cannot_grant_anything(client: TestClient):
    """The payload has no field a role could travel in, and refuses an extra."""
    refused = client.put("/api/workspaces/current",
                         json={"name": "x", "platform_role": "admin"})
    assert refused.status_code == 422
    assert "extra_forbidden" in refused.text

    # And the name itself changes nothing about what this caller may do.
    client.put("/api/workspaces/current", json={"name": "Forge Central Command"})
    assert client.get("/api/auth/me").json()["platform_role"] is None


def test_a_workspace_needs_a_name(client: TestClient):
    assert client.put("/api/workspaces/current", json={"name": "   "}).status_code == 400


def test_an_explicit_name_still_moves_it(root: Path):
    """`bench db sync --name` is the one thing that overrides a chosen name."""
    from sqlalchemy import select

    from lab.db.models import Workspace

    records = Records.local(root)
    ensure_local_workspace(records.engine, root, name="Renamed By Command")
    with records.session() as session:
        assert session.execute(
            select(Workspace.name).filter_by(id=records.workspace_id)
        ).scalar_one() == "Renamed By Command"


# ---------------------------------------------------------------------------
# What has been happening
# ---------------------------------------------------------------------------


def test_the_run_chart_returns_every_day_including_the_empty_ones(
    client: TestClient
):
    """Skipping them would draw a busy fortnight and a quiet one alike."""
    activity = client.get("/api/home").json()["activity"]
    assert len(activity) == 30

    days = [row["date"] for row in activity]
    assert days == sorted(days), "oldest first, so the chart reads left to right"
    assert days[-1] == datetime.now(UTC).date().isoformat()
    assert all(set(row) == {"date", "ok", "failed"} for row in activity)


def test_a_failed_run_is_counted_apart_from_a_successful_one(
    client: TestClient, root: Path
):
    """The two questions this chart answers are "is anything happening" and
    "did something start failing". The second needs the split."""
    from lab.db.models import Run

    records = Records.local(root)
    today = datetime.now(UTC)
    with records.session() as session:
        for n, status in enumerate(("succeeded", "succeeded", "failed")):
            session.add(Run(
                workspace_id=records.workspace_id, api_key="demo",
                run_key=f"run-{n}", status=status, started_at=today,
            ))

    activity = client.get("/api/home").json()["activity"]
    assert activity[-1]["ok"] >= 2
    assert activity[-1]["failed"] >= 1


# ---------------------------------------------------------------------------
# What "needs attention" means — Proposal 0016 §7.1
# ---------------------------------------------------------------------------


def _bare_api(root: Path, api_id: str, name: str) -> None:
    """An API in the corpus with no endpoints imported: the Store's shape."""
    d = root / "corpus" / api_id
    (d / "endpoints").mkdir(parents=True, exist_ok=True)
    (d / "api.yaml").write_text(
        f"id: {api_id}\nprovider: P\nname: {name}\ntier: A\n"
        f"base_url: https://api.demo.invalid\n"
        f"allowed_hosts: [api.demo.invalid]\n"
        f"auth: {{mode: none, required: false}}\n",
        encoding="utf-8")


def test_taking_an_api_from_the_store_is_not_outstanding_work(
    client: TestClient, root: Path
):
    """Ten APIs picked up to look at later are inventory, not ten warnings.

    The attention list walked every API in the workspace, so a person browsing
    the Store accumulated a warning per API about work they had never asked
    for — and a list that is mostly noise stops being read at all.
    """
    for i in range(3):
        _bare_api(root, f"spare{i}", f"Spare {i}")

    body = client.get("/api/home").json()
    assert not [a for a in body["attention"] if "endpoints" in a["title"]]
    # Still counted. Inventory is where inventory belongs.
    assert body["counts"]["apis"] == 3


def test_an_api_a_project_actually_uses_is_still_flagged(
    client: TestClient, root: Path
):
    """The other half: scoping the list must not empty it."""
    _bare_api(root, "spare0", "Spare Nought")
    _bare_api(root, "chosen", "The Chosen One")

    project = client.post("/api/projects", json={"name": "Real work"}).json()
    client.post(f"/api/projects/{project['id']}/apis", json={"api_id": "chosen"})

    flagged = [a for a in client.get("/api/home").json()["attention"]
               if "endpoints" in a["title"]]
    assert [a["api_id"] for a in flagged] == ["chosen"]
    # And it says who is waiting on it, because that is what makes it work.
    assert "Real work" in flagged[0]["detail"]

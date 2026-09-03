"""Does a fresh install answer a request at all.

This file exists because of a failure that every other test in this suite was
blind to. `uv sync` installs default groups and no extras, and SQLAlchemy was an
extra, so a clean install produced a workbench that *started* — `create_app`
returned, uvicorn bound the port, the startup log was clean — and then raised
`ModuleNotFoundError` on every request. 1267 tests passed the whole time,
because the test environment always had the driver.

The lesson is not "add a driver". It is that a suite which only ever runs in a
fully-provisioned environment cannot see an under-provisioned one. So this is
the shallowest possible test on purpose — boot the application and get one real
answer out of it — and the job that matters runs it after a plain `uv sync` with
no extras at all (.github/workflows/ci.yml).

Nothing here should ever need a service, a credential or a fixture. If this file
starts needing setup, it has stopped being the test it is meant to be.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from lab.workbench.app import create_app


def test_the_application_boots_and_answers(tmp_path: Path):
    """One request, over an empty workspace, with nothing configured.

    `/api/apis` because it is unauthenticated and still reaches the database,
    which is the combination that was broken: a route that needs no session but
    does need a driver.
    """
    client = TestClient(create_app(tmp_path))

    response = client.get("/api/apis")

    assert response.status_code == 200, (
        f"the workbench booted but could not answer: {response.status_code} "
        f"{response.text[:300]}"
    )
    assert response.json() == {"apis": []}


def test_the_database_is_built_without_being_asked(tmp_path: Path):
    """No `bench db init` above, on purpose.

    Somebody opening this for the first time has not run it, and the answer to
    their first request must not depend on knowing that they should have.
    """
    client = TestClient(create_app(tmp_path))
    assert client.get("/api/apis").status_code == 200
    assert (tmp_path / "workbench.db").exists(), (
        "no SQLite file beside the workspace — either the default moved or the "
        "request never reached a database"
    )

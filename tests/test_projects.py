"""Projects and saved requests, at the model and filesystem layer.

The claim under test throughout is the boundary: a project references API
knowledge and never copies it, and a saved request is the planner's ``caller``
layer and never a snapshot of an endpoint. Most of these tests are therefore
assertions about what is *absent* from a stored file.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from lab.projects import registry as reg
from lab.projects.model import DateWindow, Project, SavedRequest, slugify


def _request(**overrides) -> SavedRequest:
    base = {
        "id": "pending",
        "name": "Current Generation",
        "api_id": "elexon",
        "endpoint_id": "get__generation_outturn_current",
    }
    return SavedRequest(**{**base, **overrides})


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


def test_create_and_load_a_project(root: Path):
    created = reg.create_project(root, "My API Tests")
    assert created.id == "my-api-tests"
    assert created.name == "My API Tests"
    assert (root / "projects" / "my-api-tests" / "project.yaml").exists()

    assert reg.load_project(root, "my-api-tests") == created
    assert reg.project_ids(root) == ["my-api-tests"]


def test_a_project_with_no_apis_is_valid(root: Path):
    """A project is created before it has anything in it. That is the normal path."""
    project = reg.create_project(root, "Empty")
    assert project.members == ()
    assert reg.load_project(root, "empty").members == ()


def test_adding_an_api_stores_a_reference_and_nothing_else(root: Path):
    reg.create_project(root, "My API Tests")
    reg.add_member(root, "my-api-tests", "elexon")

    raw = yaml.safe_load(
        (root / "projects" / "my-api-tests" / "project.yaml").read_text("utf-8")
    )
    assert [m["api"] for m in raw["members"]] == ["elexon"]
    # A membership carries a corpus id, when it was added, and an optional note.
    # Anything more would be a copy of something the corpus owns.
    assert set(raw["members"][0]) == {"api", "added_at", "notes"}
    # `destinations` is the other half of the same idea: the project's own
    # references, source side and destination side. Still no copied configuration.
    #
    # `description` and `tags` are the project's own words about itself. They
    # pass the same test every other key here passes -- no corpus ever asserts
    # them, so nothing in this file can go stale against one.
    #
    # `status` passes it too, and is the only key here that changes what the
    # laboratory *does*: `paused` is a lock the execution path checks. It is
    # stored rather than derived precisely because a state the laboratory could
    # recompute would not be a lock.
    assert set(raw) == {"id", "name", "status", "description", "tags", "notes",
                        "members", "destinations", "created_at", "updated_at"}
    assert raw["status"] == "active"
    assert raw["destinations"] == []
    assert raw["tags"] == []


def test_a_project_carries_its_own_description_and_tags(root: Path):
    project = reg.create_project(
        root, "Rent Roll", description="  Yardi and RealPage  ",
        tags=["Billing", " eu ", "billing", "", "spike"],
    )

    assert project.description == "Yardi and RealPage"
    # De-duplicated case-insensitively, blanks dropped, and the order the person
    # typed is preserved rather than sorted.
    assert project.tags == ("Billing", "eu", "spike")

    reloaded = reg.load_project(root, "rent-roll")
    assert reloaded.description == "Yardi and RealPage"
    assert reloaded.tags == ("Billing", "eu", "spike")


def test_a_blank_description_is_none_not_empty_string(root: Path):
    """`None` and `""` must not both mean "no description".

    The interface renders one of them; two spellings of absent is how a list
    ends up with a row of empty lines nobody can account for.
    """
    assert reg.create_project(root, "A", description="   ").description is None
    assert reg.create_project(root, "B").description is None


def test_adding_the_same_api_twice_does_not_duplicate_it(root: Path):
    reg.create_project(root, "My API Tests")
    reg.add_member(root, "my-api-tests", "elexon")
    reg.add_member(root, "my-api-tests", "elexon")
    assert [m.api for m in reg.load_project(root, "my-api-tests").members] == ["elexon"]


def test_removing_an_api_removes_only_the_membership(root: Path):
    reg.create_project(root, "My API Tests")
    reg.add_member(root, "my-api-tests", "elexon")
    reg.add_member(root, "my-api-tests", "smard")
    reg.remove_member(root, "my-api-tests", "elexon")
    assert [m.api for m in reg.load_project(root, "my-api-tests").members] == ["smard"]


def test_removing_an_api_that_is_not_a_member_is_refused_readably(root: Path):
    reg.create_project(root, "My API Tests")
    with pytest.raises(reg.ProjectError, match="not a member"):
        reg.remove_member(root, "my-api-tests", "elexon")


def test_a_dangling_membership_loads(root: Path):
    """A reference is allowed to dangle; reporting it as missing is the UI's job.

    Refusing to load the project would take away the only screen from which a
    person could see which reference went stale.
    """
    reg.create_project(root, "My API Tests")
    reg.add_member(root, "my-api-tests", "an-api-that-was-deleted")
    assert reg.load_project(root, "my-api-tests").has("an-api-that-was-deleted")


def test_a_duplicate_project_is_refused(root: Path):
    reg.create_project(root, "My API Tests")
    with pytest.raises(reg.ProjectError, match="already exists"):
        reg.create_project(root, "my api tests")


def test_an_unknown_project_is_refused_readably(root: Path):
    reg.create_project(root, "My API Tests")
    with pytest.raises(reg.ProjectError, match="my-api-tests"):
        reg.load_project(root, "nope")


@pytest.mark.parametrize("bad", ["../escape", "a/b", "..", "", "Not A Slug"])
def test_a_project_id_that_is_not_a_slug_is_refused(root: Path, bad: str):
    """Ids arrive from URL paths, so traversal has to fail before it resolves."""
    with pytest.raises(reg.ProjectError):
        reg.load_project(root, bad)


# ---------------------------------------------------------------------------
# Saved requests
# ---------------------------------------------------------------------------


def test_create_and_load_a_saved_request(root: Path):
    reg.create_project(root, "My API Tests")
    stored = reg.create_request(root, "my-api-tests", _request())

    assert stored.id == "current-generation"
    path = root / "projects" / "my-api-tests" / "requests" / "current-generation.yaml"
    assert path.exists()

    loaded = reg.load_request(root, "my-api-tests", "current-generation")
    assert loaded.name == "Current Generation"
    assert loaded.api_id == "elexon"
    assert loaded.endpoint_id == "get__generation_outturn_current"


def test_a_saved_request_holds_the_caller_layer_and_nothing_else(root: Path):
    """The whole boundary, asserted against what is actually persisted.

    Read as data rather than as text: the file's explanatory header names the
    things it must not contain, and a substring scan would trip over the very
    comment that documents the rule.
    """
    reg.create_project(root, "My API Tests")
    reg.create_request(root, "my-api-tests", _request(parameters={"format": "csv"}))
    raw = yaml.safe_load(
        (root / "projects" / "my-api-tests" / "requests" / "current-generation.yaml")
        .read_text("utf-8")
    )

    assert raw["parameters"] == {"format": "csv"}  # the delta is there
    assert set(raw) == {
        "id", "name", "description", "api_id", "endpoint_id", "target_id",
        "parameters", "headers", "accept", "body", "date_window",
        "experiments", "experiment_config", "created_at", "updated_at",
        # A reference to a profile in this project, never the configuration and
        # never a credential. `None` when nothing was selected.
        "auth_profile_id",
    }
    # No key anywhere in the document may describe the API rather than the
    # intent, and no value may be a URL.
    flat = yaml.safe_dump(raw)
    for leaked in (
        "base_url", "allowed_hosts", "budget", "server", "secret_ref", "env_var",
        "allow_evaluation", "constraints", "dependencies", "https://", "http://",
    ):
        assert leaked not in flat, f"{leaked!r} must not be persisted in a saved request"


def test_an_empty_override_set_is_valid(root: Path):
    """`parameters: {}` is the common case, not a degenerate one.

    Elexon already pins `format: json` in bench.yaml, so a saved request that
    accepts it overrides nothing. Storing the effective value instead would fork
    a copy that stops tracking the default it came from.
    """
    reg.create_project(root, "My API Tests")
    stored = reg.create_request(root, "my-api-tests", _request())
    assert stored.parameters == {}
    assert reg.load_request(root, "my-api-tests", stored.id).parameters == {}


def test_several_saved_requests_can_address_one_endpoint(root: Path):
    reg.create_project(root, "My API Tests")
    a = reg.create_request(root, "my-api-tests", _request(name="As JSON"))
    b = reg.create_request(root, "my-api-tests", _request(
        name="As CSV", parameters={"format": "csv"}, accept="text/csv"))

    assert a.id != b.id
    assert a.endpoint_id == b.endpoint_id
    loaded = reg.load_requests(root, "my-api-tests").requests
    assert {r.name for r in loaded} == {"As JSON", "As CSV"}


def test_a_name_collision_suffixes_rather_than_overwrites(root: Path):
    """Never delete somebody's work to save them a decision."""
    reg.create_project(root, "My API Tests")
    first = reg.create_request(root, "my-api-tests", _request(name="Current Generation"))
    second = reg.create_request(root, "my-api-tests", _request(name="Current Generation"))
    assert first.id == "current-generation"
    assert second.id == "current-generation-2"
    assert len(reg.load_requests(root, "my-api-tests").requests) == 2


def test_updating_a_saved_request_overwrites_in_place(root: Path):
    reg.create_project(root, "My API Tests")
    stored = reg.create_request(root, "my-api-tests", _request())
    reg.update_request(
        root, "my-api-tests", stored.touched(parameters={"format": "csv"})
    )
    reloaded = reg.load_request(root, "my-api-tests", stored.id)
    assert reloaded.parameters == {"format": "csv"}
    assert reloaded.updated_at >= stored.updated_at
    assert len(reg.load_requests(root, "my-api-tests").requests) == 1


def test_deleting_a_saved_request(root: Path):
    reg.create_project(root, "My API Tests")
    stored = reg.create_request(root, "my-api-tests", _request())
    reg.delete_request(root, "my-api-tests", stored.id)
    assert reg.load_requests(root, "my-api-tests").requests == ()


def test_a_saved_request_in_an_unknown_project_is_refused(root: Path):
    with pytest.raises(reg.ProjectError):
        reg.create_request(root, "nope", _request())


def test_a_broken_saved_request_does_not_break_the_project(root: Path):
    """One hand-edited file is a repair job on one file, not a lost project."""
    reg.create_project(root, "My API Tests")
    reg.create_request(root, "my-api-tests", _request(name="Good"))
    (root / "projects" / "my-api-tests" / "requests" / "broken.yaml").write_text(
        "this: [is not, a saved request\n", encoding="utf-8"
    )

    loaded = reg.load_requests(root, "my-api-tests")
    assert [r.name for r in loaded.requests] == ["Good"]
    assert len(loaded.errors) == 1
    assert "broken.yaml" in loaded.errors[0]


# ---------------------------------------------------------------------------
# What a saved request structurally cannot hold
# ---------------------------------------------------------------------------


def test_allow_evaluation_cannot_be_persisted(root: Path):
    """A per-act safety decision must never become a standing bypass.

    The model has no field for it, so this is structural: a hand-written file
    declaring it fails at load rather than quietly arming the evaluation corpus
    guard's opposite.
    """
    with pytest.raises(ValueError, match="allow_evaluation"):
        SavedRequest(
            id="x", name="x", api_id="elexon", endpoint_id="e", allow_evaluation=True
        )


@pytest.mark.parametrize("field", ["secret_ref", "secret", "token", "api_key", "base_url"])
def test_a_saved_request_has_nowhere_to_put_a_credential_or_a_url(field: str):
    with pytest.raises(ValueError, match=field):
        SavedRequest(**{"id": "x", "name": "x", "api_id": "a", "endpoint_id": "e",
                        field: "value"})


@pytest.mark.parametrize(
    "header", ["Authorization", "X-API-Key", "Cookie", "apikey", "Private-Token"]
)
def test_credential_headers_cannot_be_persisted(header: str):
    """Refused in the model too, not only at the browser boundary.

    A saved request is a committed, shareable artifact. One carrying a bearer
    token would put a secret in the repository through the file-editing path,
    which the workbench's own refusal does not cover.
    """
    with pytest.raises(ValueError, match="carries credentials"):
        SavedRequest(
            id="x", name="x", api_id="a", endpoint_id="e", headers={header: "sekrit"}
        )


def test_a_benign_header_is_accepted():
    request = SavedRequest(
        id="x", name="x", api_id="a", endpoint_id="e", headers={"X-Trace-Id": "abc"}
    )
    assert request.headers == {"X-Trace-Id": "abc"}


def test_a_target_is_referenced_never_defined():
    """`target_id` is a name. There is nowhere to redefine the connection."""
    request = SavedRequest(id="x", name="x", api_id="ocpi", endpoint_id="e",
                           target_id="peer-alpha")
    assert request.target_id == "peer-alpha"
    with pytest.raises(ValueError):
        SavedRequest(id="x", name="x", api_id="ocpi", endpoint_id="e",
                     target={"id": "peer-alpha", "base_url": "https://elsewhere.invalid"})


def test_null_target_means_the_apis_own_configuration():
    """Explicitly null, never "inherit whatever the project prefers"."""
    assert SavedRequest(id="x", name="x", api_id="a", endpoint_id="e").target_id is None


# ---------------------------------------------------------------------------
# Small pieces
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("My API Tests", "my-api-tests"),
        ("  Energy APIs  ", "energy-apis"),
        ("Berlin / charging stations", "berlin-charging-stations"),
        ("!!!", "untitled"),
    ],
)
def test_slugify(name: str, expected: str):
    assert slugify(name) == expected


def test_an_empty_date_window_is_not_an_empty_interval():
    assert DateWindow().empty is True
    assert DateWindow(start="2026-01-01", end="2026-01-02").empty is False


def test_a_project_file_round_trips(root: Path):
    project = Project(id="p", name="P").with_member("elexon")
    reg.save_project(root, project)
    assert reg.load_project(root, "p").members[0].api == "elexon"

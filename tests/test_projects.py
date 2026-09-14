"""Projects and syncs, at the model and registry layer.

The claim under test throughout is the boundary: a project references API
knowledge and never copies it, and a sync is the planner's ``caller`` layer
plus where its records land -- never a snapshot of an endpoint, and never a
copy of a destination's configuration. Most of these tests are therefore
assertions about what is *absent* from what is stored.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from lab.db.records import Records
from lab.projects import registry as reg
from lab.projects.model import DateWindow, Project, Sync, slugify


@pytest.fixture
def records(root: Path) -> Records:
    """The workspace's rows. Projects are the record since Proposal 0013 step 3."""
    return Records.local(root)


def _sync(**overrides) -> Sync:
    base = {
        "id": "pending",
        "name": "Current Generation",
        "api_id": "elexon",
        "endpoint_id": "get__generation_outturn_current",
    }
    return Sync(**{**base, **overrides})


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


def test_create_and_load_a_project(records: Records, root: Path):
    created = reg.create_project(records, "My API Tests")
    assert created.id == "my-api-tests"
    assert created.name == "My API Tests"
    # A row, not a file (Proposal 0013 step 3).
    assert not (root / "projects").exists()

    assert reg.load_project(records, "my-api-tests") == created
    assert reg.project_ids(records) == ["my-api-tests"]


def test_a_project_with_no_apis_is_valid(records: Records):
    """A project is created before it has anything in it. That is the normal path."""
    project = reg.create_project(records, "Empty")
    assert project.members == ()
    assert reg.load_project(records, "empty").members == ()


def test_adding_an_api_stores_a_reference_and_nothing_else(
    records: Records, root: Path
):
    reg.create_project(records, "My API Tests")
    reg.add_member(records, "my-api-tests", "elexon")

    # Read through the export, which is what the row says in the form a person
    # would diff -- and which turns tuples into the lists YAML has.
    raw = yaml.safe_load(
        reg.dump_project(reg.load_project(records, "my-api-tests")).split("\n\n", 1)[1]
    )
    assert [m["api"] for m in raw["members"]] == ["elexon"]
    # A membership carries a corpus id, when it was added, and an optional note.
    # Anything more would be a copy of something the corpus owns.
    assert set(raw["members"][0]) == {"api", "connection", "added_at", "notes"}
    assert not (root / "projects").exists()  # a row, not a file
    # `destinations` is the other half of the same idea: the project's own
    # references, source side and destination side. Still no copied configuration.
    #
    # `description` and `tags` are the project's own words about itself. They
    # pass the same test every other key here passes -- no corpus ever asserts
    # them, so nothing in this file can go stale against one.
    #
    # `status` passes it too, and is the only key here that changes what
    # Forge API *does*: `paused` is a lock the execution path checks. It is
    # stored rather than derived precisely because a state Forge API could
    # recompute would not be a lock.
    assert set(raw) == {"id", "name", "status", "description", "tags", "notes",
                        "members", "destinations", "source", "created_at", "updated_at"}
    assert raw["status"] == "active"
    assert raw["destinations"] == []
    assert raw["tags"] == []


def test_a_project_carries_its_own_description_and_tags(records: Records):
    project = reg.create_project(records, "Rent Roll", description="  Yardi and RealPage  ",
        tags=["Billing", " eu ", "billing", "", "spike"],
    )

    assert project.description == "Yardi and RealPage"
    # De-duplicated case-insensitively, blanks dropped, and the order the person
    # typed is preserved rather than sorted.
    assert project.tags == ("Billing", "eu", "spike")

    reloaded = reg.load_project(records, "rent-roll")
    assert reloaded.description == "Yardi and RealPage"
    assert reloaded.tags == ("Billing", "eu", "spike")


def test_a_blank_description_is_none_not_empty_string(records: Records):
    """`None` and `""` must not both mean "no description".

    The interface renders one of them; two spellings of absent is how a list
    ends up with a row of empty lines nobody can account for.
    """
    assert reg.create_project(records, "A", description="   ").description is None
    assert reg.create_project(records, "B").description is None


def test_adding_the_same_api_twice_does_not_duplicate_it(records: Records):
    reg.create_project(records, "My API Tests")
    reg.add_member(records, "my-api-tests", "elexon")
    reg.add_member(records, "my-api-tests", "elexon")
    assert [m.api for m in reg.load_project(records, "my-api-tests").members] == ["elexon"]


def test_removing_an_api_removes_only_the_membership(records: Records):
    reg.create_project(records, "My API Tests")
    reg.add_member(records, "my-api-tests", "elexon")
    reg.add_member(records, "my-api-tests", "smard")
    reg.remove_member(records, "my-api-tests", "elexon")
    assert [m.api for m in reg.load_project(records, "my-api-tests").members] == ["smard"]


def test_removing_an_api_that_is_not_a_member_is_refused_readably(records: Records):
    reg.create_project(records, "My API Tests")
    with pytest.raises(reg.ProjectError, match="not a member"):
        reg.remove_member(records, "my-api-tests", "elexon")


def test_a_dangling_membership_loads(records: Records):
    """A reference is allowed to dangle; reporting it as missing is the UI's job.

    Refusing to load the project would take away the only screen from which a
    person could see which reference went stale.
    """
    reg.create_project(records, "My API Tests")
    reg.add_member(records, "my-api-tests", "an-api-that-was-deleted")
    assert reg.load_project(records, "my-api-tests").has("an-api-that-was-deleted")


def test_a_duplicate_project_is_refused(records: Records):
    reg.create_project(records, "My API Tests")
    with pytest.raises(reg.ProjectError, match="already exists"):
        reg.create_project(records, "my api tests")


def test_an_unknown_project_is_refused_readably(records: Records):
    reg.create_project(records, "My API Tests")
    with pytest.raises(reg.ProjectError, match="my-api-tests"):
        reg.load_project(records, "nope")


@pytest.mark.parametrize("bad", ["../escape", "a/b", "..", "", "Not A Slug"])
def test_a_project_id_that_is_not_a_slug_is_refused(records: Records, root: Path, bad: str):
    """Ids arrive from URL paths, so traversal has to fail before it resolves."""
    with pytest.raises(reg.ProjectError):
        reg.load_project(records, bad)


# ---------------------------------------------------------------------------
# Syncs
# ---------------------------------------------------------------------------


def test_create_and_load_a_sync(records: Records, root: Path):
    reg.create_project(records, "My API Tests")
    stored = reg.create_sync(records, "my-api-tests", _sync())

    assert stored.id == "current-generation"
    assert not (root / "projects").exists()  # a row, not a file

    loaded = reg.load_sync(records, "my-api-tests", "current-generation")
    assert loaded.name == "Current Generation"
    assert loaded.api_id == "elexon"
    assert loaded.endpoint_id == "get__generation_outturn_current"
    # Nothing said where the records land, so this is a draft: a state the
    # screen renders, not a reason to refuse the call.
    assert loaded.lands is False


def test_a_sync_holds_the_caller_layer_and_the_landing_and_nothing_else(records: Records):
    """The whole boundary, asserted against what is actually persisted.

    Read as data rather than as text: the export's explanatory header names the
    things it must not contain, and a substring scan would trip over the very
    comment that documents the rule.
    """
    reg.create_project(records, "My API Tests")
    reg.create_sync(records, "my-api-tests", _sync(parameters={"format": "csv"}))
    raw = yaml.safe_load(
        reg.dump_sync(
            reg.load_sync(records, "my-api-tests", "current-generation")
        ).split("\n\n", 1)[1]
    )

    assert raw["parameters"] == {"format": "csv"}  # the delta is there
    assert set(raw) == {
        "id", "name", "description", "api_id", "endpoint_id", "target_id",
        "parameters", "headers", "accept", "body", "date_window",
        "experiments", "experiment_config", "created_at", "updated_at",
        # A reference to the api connection the call goes through (Proposal
        # 0018 §3.1), never the configuration and never a credential. `None`
        # when nothing was selected.
        "connection_id",
        # Where the records land (Proposal 0019 §3.1): the destination by
        # reference, the table this sync fills, and the record path the person
        # confirmed. Not one byte of the warehouse's configuration.
        "destination_id", "record_path", "destination_table", "notes",
    }
    # No key anywhere in the document may describe the API or the warehouse
    # rather than the intent, and no value may be a URL.
    flat = yaml.safe_dump(raw)
    for leaked in (
        "base_url", "allowed_hosts", "budget", "server", "secret_ref", "env_var",
        "allow_evaluation", "constraints", "dependencies", "account", "password",
        "https://", "http://",
    ):
        assert leaked not in flat, f"{leaked!r} must not be persisted in a sync"


def test_an_empty_override_set_is_valid(records: Records):
    """`parameters: {}` is the common case, not a degenerate one.

    Elexon already pins `format: json` in bench.yaml, so a sync that accepts
    it overrides nothing. Storing the effective value instead would fork a
    copy that stops tracking the default it came from.
    """
    reg.create_project(records, "My API Tests")
    stored = reg.create_sync(records, "my-api-tests", _sync())
    assert stored.parameters == {}
    assert reg.load_sync(records, "my-api-tests", stored.id).parameters == {}


def test_several_syncs_can_address_one_endpoint(records: Records):
    reg.create_project(records, "My API Tests")
    a = reg.create_sync(records, "my-api-tests", _sync(name="As JSON"))
    b = reg.create_sync(records, "my-api-tests", _sync(
        name="As CSV", parameters={"format": "csv"}, accept="text/csv"))

    assert a.id != b.id
    assert a.endpoint_id == b.endpoint_id
    loaded = reg.load_syncs(records, "my-api-tests").syncs
    assert {s.name for s in loaded} == {"As JSON", "As CSV"}


def test_a_name_collision_suffixes_rather_than_overwrites(records: Records):
    """Never delete somebody's work to save them a decision."""
    reg.create_project(records, "My API Tests")
    first = reg.create_sync(records, "my-api-tests", _sync(name="Current Generation"))
    second = reg.create_sync(records, "my-api-tests", _sync(name="Current Generation"))
    assert first.id == "current-generation"
    assert second.id == "current-generation-2"
    assert len(reg.load_syncs(records, "my-api-tests").syncs) == 2


def test_updating_a_sync_overwrites_in_place(records: Records):
    reg.create_project(records, "My API Tests")
    stored = reg.create_sync(records, "my-api-tests", _sync())
    reg.update_sync(records, "my-api-tests", stored.touched(parameters={"format": "csv"}))
    reloaded = reg.load_sync(records, "my-api-tests", stored.id)
    assert reloaded.parameters == {"format": "csv"}
    assert reloaded.updated_at >= stored.updated_at
    assert len(reg.load_syncs(records, "my-api-tests").syncs) == 1


def test_a_sync_lands_once_a_destination_is_chosen(records: Records):
    """Draft or not is one question with one answer: is a destination named.

    The landing is the other half of the same row, so choosing where the
    records go is an update of the sync, not the creation of a second thing
    that points at it.
    """
    reg.create_project(records, "My API Tests")
    draft = reg.create_sync(records, "my-api-tests", _sync())
    assert draft.lands is False

    reg.update_sync(records, "my-api-tests", draft.touched(
        destination_id="warehouse", record_path="$.data", destination_table="RAW.THINGS"))
    landed = reg.load_sync(records, "my-api-tests", draft.id)
    assert landed.lands is True
    assert (landed.destination_id, landed.record_path, landed.destination_table) == (
        "warehouse", "$.data", "RAW.THINGS")
    # The call half did not move.
    assert landed.endpoint_id == draft.endpoint_id


def test_deleting_a_sync(records: Records):
    reg.create_project(records, "My API Tests")
    stored = reg.create_sync(records, "my-api-tests", _sync())
    reg.delete_sync(records, "my-api-tests", stored.id)
    assert reg.load_syncs(records, "my-api-tests").syncs == ()


def test_a_sync_in_an_unknown_project_is_refused(records: Records):
    with pytest.raises(reg.ProjectError):
        reg.create_sync(records, "nope", _sync())


def test_a_broken_sync_file_is_named_at_adoption(records: Records, root: Path):
    """One hand-edited file is a repair job on one file, not a lost project.

    The files a workspace had are taken in once (Proposal 0013 step 3): a
    sync that cannot be read is named in the report, and the project and its
    readable syncs arrive anyway.
    """
    syncs = root / "projects" / "my-api-tests" / "syncs"
    syncs.mkdir(parents=True)
    (syncs.parent / "project.yaml").write_text(
        reg.dump_project(Project(id="my-api-tests", name="My API Tests")), encoding="utf-8"
    )
    (syncs / "good.yaml").write_text(
        reg.dump_sync(_sync(id="good", name="Good")), encoding="utf-8"
    )
    (syncs / "broken.yaml").write_text(
        "this: [is not, a sync\n", encoding="utf-8"
    )

    report = reg.adopt_files(records, root)
    assert report.adopted == 1
    assert len(report.errors) == 1
    assert "broken.yaml" in report.errors[0]
    assert [s.name for s in reg.load_syncs(records, "my-api-tests").syncs] == ["Good"]


# ---------------------------------------------------------------------------
# What a sync structurally cannot hold
# ---------------------------------------------------------------------------


def test_allow_evaluation_cannot_be_persisted(records: Records):
    """A per-act safety decision must never become a standing bypass.

    The model has no field for it, so this is structural: a hand-written file
    declaring it fails at load rather than quietly arming the evaluation corpus
    guard's opposite.
    """
    with pytest.raises(ValueError, match="allow_evaluation"):
        Sync(id="x", name="x", api_id="elexon", endpoint_id="e", allow_evaluation=True)


@pytest.mark.parametrize("field", ["secret_ref", "secret", "token", "api_key", "base_url"])
def test_a_sync_has_nowhere_to_put_a_credential_or_a_url(field: str):
    with pytest.raises(ValueError, match=field):
        Sync(**{"id": "x", "name": "x", "api_id": "a", "endpoint_id": "e", field: "value"})


@pytest.mark.parametrize(
    "header", ["Authorization", "X-API-Key", "Cookie", "apikey", "Private-Token"]
)
def test_credential_headers_cannot_be_persisted(header: str):
    """Refused in the model too, not only at the browser boundary.

    A sync is a committed, shareable artifact. One carrying a bearer token
    would put a secret in the repository through the file-editing path, which
    the workbench's own refusal does not cover.
    """
    with pytest.raises(ValueError, match="carries credentials"):
        Sync(id="x", name="x", api_id="a", endpoint_id="e", headers={header: "sekrit"})


def test_a_benign_header_is_accepted():
    sync = Sync(id="x", name="x", api_id="a", endpoint_id="e", headers={"X-Trace-Id": "abc"})
    assert sync.headers == {"X-Trace-Id": "abc"}


def test_a_target_is_referenced_never_defined():
    """`target_id` is a name. There is nowhere to redefine the connection."""
    sync = Sync(id="x", name="x", api_id="ocpi", endpoint_id="e", target_id="peer-alpha")
    assert sync.target_id == "peer-alpha"
    with pytest.raises(ValueError):
        Sync(id="x", name="x", api_id="ocpi", endpoint_id="e",
             target={"id": "peer-alpha", "base_url": "https://elsewhere.invalid"})


def test_null_target_means_the_apis_own_configuration():
    """Explicitly null, never "inherit whatever the project prefers"."""
    assert Sync(id="x", name="x", api_id="a", endpoint_id="e").target_id is None


def test_a_sync_needs_a_call():
    """The pointers are not optional: a sync with no endpoint is not a draft,
    it is nothing, and the model says so before a row can be made of it."""
    with pytest.raises(ValueError, match="endpoint_id"):
        Sync(id="x", name="x", api_id="a")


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


def test_a_project_round_trips(records: Records):
    reg.create_project(records, "P")
    project = reg.load_project(records, "p").with_member("elexon")
    reg.save_project(records, project)
    assert reg.load_project(records, "p").members[0].api == "elexon"

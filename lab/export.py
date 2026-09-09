"""Writing a workspace out as YAML somebody can read and diff.

Proposal 0010 §4 named the cost of the record moving into the database and the
thing that pays it back:

    A row is not diffable by opening it. The change log answers "what changed"
    better than a diff does, and answers "what does this look like now" worse.
    ``bench export``, writing the YAML tree a person can read and diff, is the
    answer.

This is that, and it is step 5 of Proposal 0013. Every registry already knows
how to write its own objects as YAML -- ``dump_connection``, ``dump_profile``,
``dump_project`` and the rest were kept for exactly this -- so what is here is
composition and two decisions.

**Export-only, and every file says so.** An export that could be re-imported
is a backup, and a backup invites somebody to edit one and load it, which is
the editable record again by another name (0010, question 3). Nothing in this
repository reads these files back. The one apparent exception is not one:
``adopt_files`` reads the directories a workspace had *before* the flip, once,
and records that it did -- so a file written here afterwards is never adopted.

**Never into the workspace root.** Writing ``corpus/<id>/api.yaml`` beside the
research corpus would make a workspace API indistinguishable from a research
one to every reader that tells them apart by that file, and would put the rest
back in the directories ``.gitignore`` was changed to exclude. The refusal is
in :func:`export_workspace` rather than in the caller, so no second entry
point can get it wrong.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from lab.apis import materialise as materialise_mod
from lab.apis import registry as apis_mod
from lab.connections import registry as connections_mod
from lab.datasets import registry as datasets_mod
from lab.db.records import Records
from lab.profiles import registry as profiles_mod
from lab.projects import ingestion as ingestion_mod
from lab.projects import registry as projects_mod
from lab.secrets import registry as secrets_mod

README = """\
# What this directory is

An export of one workspace, written by `bench export` on {when}.

**It is not the record and nothing reads it back.** The record is the
database; this is what it said at that moment, in a shape a person can read
and diff. Editing a file here changes nothing, and there is no import: an
export that could be re-imported is a backup, and a backup invites somebody to
edit one and load it, which is the editable record again by another name
(Proposal 0010, question 3).

What it holds:

| directory | what |
|---|---|
| `connections/` | how this workspace reaches a system, either direction |
| `datasets/` | one saved query each, and the connection it runs on |
| `profiles/` | how this workspace authenticates to an API |
| `secrets/` | credential references somebody wrote down. **Names, never values** |
| `projects/` | one investigation each, with its requests and plans |
| `corpus/` | the APIs somebody added through the interface |

The research corpus is deliberately not here. It is files in git, where it has
always been, and it is not this workspace's to export.

**No credential is in this export**, and that is structural rather than
careful: no model in this repository has a field a credential value could
occupy. What you will find is references — `env:SNOWFLAKE_PASSWORD`,
`aws:prod/lab/yardi#password` — which name where a value lives and are safe to
read, commit and log.
"""


@dataclass
class ExportReport:
    """What was written, in the terms somebody would ask about."""

    target: Path
    counts: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def record(self, name: str, n: int = 1) -> None:
        if n:
            self.counts[name] = self.counts.get(name, 0) + n

    @property
    def total(self) -> int:
        return sum(self.counts.values())


class ExportRefused(RuntimeError):
    """An export that must not be written where it was asked to go."""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def export_workspace(
    records: Records, target: Path, *, root: Path | None = None
) -> ExportReport:
    """Write everything this workspace owns under ``target``. Returns what it wrote.

    ``root`` is the workspace directory, and is only used to refuse writing
    into it. Passing ``None`` skips that check, which is for a caller that has
    already made a temporary directory and knows it is not the workspace.
    """
    target = Path(target).resolve()
    if root is not None and target == Path(root).resolve():
        raise ExportRefused(
            f"{target} is the workspace itself. An export written there would put "
            f"a workspace API beside the research corpus, where every reader that "
            f"tells them apart would stop being able to — choose a directory of "
            f"its own."
        )

    report = ExportReport(target=target)
    _write(target / "README.md", README.format(
        when=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    ))

    for connection in connections_mod.load_connections(records).connections:
        _write(
            target / connections_mod.CONNECTIONS_DIRNAME / f"{connection.id}.yaml",
            connections_mod.dump_connection(connection),
        )
        report.record("connections")

    for dataset in datasets_mod.load_datasets(records).datasets:
        _write(
            target / datasets_mod.DATASETS_DIRNAME / f"{dataset.id}.yaml",
            datasets_mod.dump_dataset(dataset),
        )
        report.record("datasets")

    for profile in profiles_mod.load_profiles(records).profiles:
        _write(
            target / profiles_mod.PROFILES_DIRNAME / f"{profile.id}.yaml",
            profiles_mod.dump_profile(profile),
        )
        report.record("profiles")

    for secret in secrets_mod.load_secrets(records).secrets:
        _write(
            target / secrets_mod.SECRETS_DIRNAME / f"{secret.id}.yaml",
            secrets_mod.dump_secret(secret),
        )
        report.record("declared secrets")

    for project_id in projects_mod.project_ids(records):
        projects_mod.export_project(records, target, project_id)
        report.record("projects")
        report.record(
            "saved requests",
            len(projects_mod.load_requests(records, project_id).requests),
        )
        report.record("plans", len(projects_mod.load_plans(records, project_id).plans))
        report.record(
            "ingestion plans",
            len(ingestion_mod.load_ingestion_plans(records, project_id).plans),
        )

    for record in apis_mod.load_apis(records).apis:
        # The same writer the runner uses, in its export wording and with no
        # digest file: a stamp is a cache detail, and this is not a cache.
        materialise_mod.write_record(
            record, target,
            header=materialise_mod.EXPORT_HEADER, stamped=False,
        )
        report.record("apis")
        report.record("endpoints", len(record.endpoints))

    return report


__all__ = ["README", "ExportRefused", "ExportReport", "export_workspace"]

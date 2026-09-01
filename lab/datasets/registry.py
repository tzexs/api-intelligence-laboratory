"""Reading and writing datasets. The filesystem is the registry.

``datasets/<id>.yaml``, beside ``connections/``. Same mechanism as everywhere
else — a directory scan, no index, whole-file writes — and the same reason for
the level: a dataset is workspace-level because a pipeline in any project will
want to read from it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from lab.datasets.model import Dataset, slugify

DATASETS_DIRNAME = "datasets"

MAX_ID_LENGTH = 64

HEADER = """\
# A dataset: one saved SQL query, and the connection it runs on.
#
# `connection_id` is a reference. No credential and no connection configuration
# is copied here — correcting the connection corrects every dataset on it.
"""


class DatasetError(RuntimeError):
    """A dataset operation that cannot be satisfied, stated readably."""


def datasets_dir(root: Path) -> Path:
    return root / DATASETS_DIRNAME


def _check_id(candidate: str) -> str:
    """Refuse an id that is not a plain slug. Ids arrive from URL paths."""
    if not candidate or candidate != slugify(candidate) or len(candidate) > MAX_ID_LENGTH:
        raise DatasetError(f"invalid dataset id {candidate!r}")
    return candidate


def _free_id(base: str, taken: set[str]) -> str:
    if base in taken:
        raise DatasetError(
            f"a dataset with id {base!r} already exists. Rename this one, or edit "
            f"the existing dataset — nothing here replaces one."
        )
    return base


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def dump_dataset(dataset: Dataset) -> str:
    body = yaml.safe_dump(
        _plain(dataset.model_dump(mode="python")),
        sort_keys=False, allow_unicode=True, default_flow_style=False,
    )
    return f"{HEADER}\n{body}"


@dataclass(frozen=True)
class LoadedDatasets:
    """Datasets, plus whichever files could not be read."""

    datasets: tuple[Dataset, ...] = ()
    errors: tuple[str, ...] = ()


def load_datasets(root: Path) -> LoadedDatasets:
    base = datasets_dir(root)
    if not base.exists():
        return LoadedDatasets()

    found: list[Dataset] = []
    errors: list[str] = []
    for path in sorted(base.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text("utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("did not parse to a mapping")
            dataset = Dataset.model_validate(raw)
        except Exception as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        if dataset.id != path.stem:
            errors.append(f"{path.name}: id {dataset.id!r} does not match the file name")
            continue
        found.append(dataset)
    found.sort(key=lambda d: (d.created_at, d.id))
    return LoadedDatasets(datasets=tuple(found), errors=tuple(errors))


def load_dataset(root: Path, dataset_id: str) -> Dataset:
    _check_id(dataset_id)
    for dataset in load_datasets(root).datasets:
        if dataset.id == dataset_id:
            return dataset
    raise DatasetError(f"no dataset {dataset_id!r}")


def datasets_on_connection(root: Path, connection_id: str) -> tuple[Dataset, ...]:
    """Every dataset that names ``connection_id``.

    The question the delete policy is built on. It is answered by scanning the
    datasets rather than by an index on the connection, because an index is a
    second place for the truth to live and this directory is small.
    """
    return tuple(
        d for d in load_datasets(root).datasets if d.connection_id == connection_id
    )


def create_dataset(root: Path, dataset: Dataset) -> Dataset:
    taken = {d.id for d in load_datasets(root).datasets}
    dataset_id = _check_id(_free_id(slugify(dataset.name)[:MAX_ID_LENGTH], taken))
    stored = dataset.model_copy(update={"id": dataset_id})
    path = datasets_dir(root) / f"{dataset_id}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_dataset(stored), encoding="utf-8")
    return stored


def update_dataset(root: Path, dataset: Dataset) -> Dataset:
    path = datasets_dir(root) / f"{_check_id(dataset.id)}.yaml"
    if not path.exists():
        raise DatasetError(f"no dataset {dataset.id!r}")
    path.write_text(dump_dataset(dataset), encoding="utf-8")
    return dataset


def delete_dataset(root: Path, dataset_id: str) -> None:
    path = datasets_dir(root) / f"{_check_id(dataset_id)}.yaml"
    if not path.exists():
        raise DatasetError(f"no dataset {dataset_id!r}")
    path.unlink()

"""The experiment registry.

A dict and two functions. Kept in its own module so that experiment modules can
import ``register`` without importing each other, which is what lets a new
experiment be a single new file.
"""

from __future__ import annotations

from lab.bench.experiments.base import Experiment

#: Insertion-ordered: registration order is execution order.
EXPERIMENTS: dict[str, Experiment] = {}


def register(experiment: Experiment) -> Experiment:
    if experiment.id in EXPERIMENTS:
        raise ValueError(f"experiment id {experiment.id!r} is already registered")
    EXPERIMENTS[experiment.id] = experiment
    return experiment


def get(experiment_id: str) -> Experiment:
    try:
        return EXPERIMENTS[experiment_id]
    except KeyError as exc:
        raise KeyError(
            f"unknown experiment {experiment_id!r}; known: {', '.join(EXPERIMENTS)}"
        ) from exc


def describe() -> list[tuple[str, str, bool]]:
    return [(e.id, e.title, e.requires_runtime) for e in EXPERIMENTS.values()]

"""Experiments: controlled variations on a request, and what came back.

The contract an experiment sees is deliberately narrow. It gets an
:class:`~lab.bench.experiments.base.Bench` -- an endpoint definition, a request
planner, a budgeted client, and somewhere to write -- and nothing else. It never
learns which API it is running against.

That is the whole coupling test from section 10 of the brief. If adding a fifth
API required editing an experiment, the experiment would be reading something
API-specific, and the right response is to say so rather than to add a branch.

Registration is by import: a module here defines an experiment and appends it to
:data:`EXPERIMENTS`. Adding one touches no other file.
"""

from __future__ import annotations

from importlib import import_module

from lab.bench.experiments.base import Bench, Experiment, ExperimentError
from lab.bench.experiments.registry import EXPERIMENTS, describe, get, register

#: Imported for the side effect of registration, in the order they should run
#: when no experiment is named: cheap and general first, so a run that reaches
#: its budget has still answered the broadest questions. Loaded by name rather
#: than with import statements so the ordering is explicit and survives an
#: import sorter, which would otherwise alphabetise the execution plan.
_EXPERIMENT_MODULES = (
    "basic",
    "auth",
    "shape",
    "schema",
    "errors",
    "pagination",
    "filtering",
    "window",
    "ordering",
    "incremental",
)

for _name in _EXPERIMENT_MODULES:
    import_module(f"{__name__}.{_name}")

__all__ = [
    "EXPERIMENTS",
    "Bench",
    "Experiment",
    "ExperimentError",
    "describe",
    "get",
    "register",
]

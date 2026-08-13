"""The Experimental API Workbench: a user interface over ``lab.bench``.

Strictly a consumer. Every fact it displays is read from the corpus, the
endpoint definitions or the evidence tree, and every request it sends goes
through ``lab.bench.runner.run_endpoints`` -- which means through the planner,
the budget, the host and method allowlists, the rate limiter, the recorder and
the redactor, exactly as the CLI does.

There is no HTTP client in this package. That is not a stylistic preference: an
interface that could send a request the laboratory's safety policy had not
approved would make every guarantee in ``lab/runtime`` conditional on the UI
being careful, and the whole point of enforcing those in code is that nothing
has to be careful.

The layering::

    browser
      -> lab/workbench/app.py       HTTP routes, JSON only
      -> lab/workbench/service.py   read model + two actions
      -> lab/bench                  planning, experiments, evidence
      -> lab/runtime                budget, allowlists, redaction, recording
      -> evidence/<api>/<run>/
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.1.0"

"""The experimental bench: investigate one API endpoint at a time.

This package is deliberately *not* the knowledge model. It sits one layer
below::

    DOCUMENTATION / CONFIGURATION -> REQUEST -> RUNTIME EVIDENCE -> OBSERVATION

and stops there. Nothing here resolves a conflict, scores a confidence, or
decides what an API "is". Those questions are what the evidence produced here is
meant to inform, and answering them now would be answering them from intuition.

The bench reuses the laboratory's safety layer wholesale -- ``lab.runtime`` for
budget, host and method allowlists, rate limiting and recording, and
``lab.core.redaction`` for secrets -- because the requirement that no credential
reaches an artifact is identical in both, and a second implementation of it
would be a second thing to get wrong.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.1.0"

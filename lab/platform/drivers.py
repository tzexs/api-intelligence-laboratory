"""Whether an optional driver can be imported without taking the process down.

``try: import x except ImportError`` is the defence this codebase had, and it
defends against one failure out of two. A wheel built for another architecture,
or one whose native extension meets a CPU without the instruction it wants,
does not raise: it raises a *signal*, and the process is gone before any
``except`` runs. Found on an arm64 build where ``import snowflake.connector``
died with SIGILL inside ``cryptography`` — and the web process serves every
request, so a customer with a configured warehouse pressing Test would have
taken the whole service with them.

So the import is tried somewhere it is allowed to die. A child process imports
the module and exits; the parent reads the exit status. If the child was killed
by a signal, that is the answer, and the answer arrives as a **sentence on a
screen** rather than as a dead server. It is the rule the rest of Forge API
follows -- a refusal is stated, never a crash -- applied to the one failure that
could not be stated before.

Three states, kept apart because they send somebody to three different places:

    usable     the module imports. Import it in this process freely.
    missing    the module is not installed. An extra to install, as before.
    unusable   it is installed and importing it kills a process. The build is
               wrong for this machine, and no configuration will fix it.

One subprocess per module per process, cached. ``find_spec`` stays where it is:
it answers "are the files there", which is the *missing* question and is free.
This answers the expensive one, and only when something is about to rely on it.
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from functools import cache

USABLE = "usable"
MISSING = "missing"
UNUSABLE = "unusable"

#: Long enough for a slow import on a cold filesystem, short enough that a
#: driver which hangs on import is reported rather than waited on forever.
PROBE_TIMEOUT_SECONDS = 60.0


@dataclass(frozen=True)
class DriverState:
    """What happened when a child process tried to import this module."""

    module: str
    status: str
    detail: str = ""

    @property
    def usable(self) -> bool:
        return self.status == USABLE

    def to_json(self) -> dict[str, str]:
        return {"module": self.module, "status": self.status, "detail": self.detail}


def _signal_name(number: int) -> str:
    try:
        import signal  # noqa: PLC0415

        return signal.Signals(number).name
    except (ImportError, ValueError):  # pragma: no cover - exotic platforms
        return f"signal {number}"


@cache
def driver_state(module: str) -> DriverState:
    """Import ``module`` in a child process and report what happened.

    Cached: the answer cannot change while this process lives, and the cost is
    one interpreter start per driver. Never raises -- a probe that cannot be run
    at all reports ``unusable`` with the reason, because "we could not find out"
    and "it works" are the two things this must not confuse.
    """
    try:
        done = subprocess.run(  # noqa: S603 - our own interpreter, a fixed argv
            [sys.executable, "-c", f"import {module}"],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return DriverState(
            module, UNUSABLE,
            f"importing {module} did not finish in {PROBE_TIMEOUT_SECONDS:.0f}s, so it "
            f"cannot be imported here without hanging whatever asked",
        )
    except OSError as exc:  # pragma: no cover - no interpreter to spawn
        return DriverState(module, UNUSABLE, f"the probe could not be run: {exc}")

    if done.returncode == 0:
        return DriverState(module, USABLE)

    if done.returncode < 0:
        # Killed by a signal. This is the case no `except` could have caught,
        # and the reason this module exists.
        name = _signal_name(-done.returncode)
        return DriverState(
            module, UNUSABLE,
            f"importing {module} killed the process with {name}. The driver is "
            f"installed and cannot run on this machine — typically a wheel built "
            f"for another architecture. No configuration fixes this; the build is "
            f"wrong for this CPU.",
        )

    last = (done.stderr or "").strip().splitlines()
    said = last[-1] if last else f"exit status {done.returncode}"
    if "ModuleNotFoundError" in said or "No module named" in said:
        return DriverState(module, MISSING, said)
    return DriverState(module, UNUSABLE, said)


__all__ = [
    "MISSING",
    "PROBE_TIMEOUT_SECONDS",
    "UNUSABLE",
    "USABLE",
    "DriverState",
    "driver_state",
]

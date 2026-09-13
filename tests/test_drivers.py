"""The probe itself: a module that dies on import is reported, not fatal."""

from __future__ import annotations

from lab.platform.drivers import (
    MISSING,
    UNUSABLE,
    USABLE,
    DriverState,
    driver_state,
)


def test_a_module_that_imports_is_usable():
    assert driver_state("json") == DriverState("json", USABLE)
    assert driver_state("json").usable is True


def test_a_module_that_is_not_there_is_missing_not_unusable():
    """Two different next actions: install an extra, or fix the build."""
    state = driver_state("no_such_module_anywhere_x9")
    assert state.status == MISSING
    assert "No module named" in state.detail
    assert state.usable is False


def test_a_module_that_kills_the_process_is_reported_by_signal():
    """The case no `except ImportError` could ever have caught.

    A module whose import aborts the interpreter is exactly what an
    architecture-wrong wheel does. The child dies; the parent says which
    signal, and says that no configuration will fix it.
    """
    import os
    import signal
    import tempfile
    from pathlib import Path

    name = "forge_probe_suicide"
    # The child runs with this process's environment, so a temporary directory
    # on PYTHONPATH is the portable way to put a module where it will find one.
    with tempfile.TemporaryDirectory() as scratch:
        Path(scratch, f"{name}.py").write_text(
            "import os, signal\nos.kill(os.getpid(), signal.SIGILL)\n"
        )
        before = os.environ.get("PYTHONPATH")
        os.environ["PYTHONPATH"] = (
            f"{scratch}{os.pathsep}{before}" if before else scratch
        )
        try:
            driver_state.cache_clear()
            state = driver_state(name)
        finally:
            if before is None:
                os.environ.pop("PYTHONPATH", None)
            else:
                os.environ["PYTHONPATH"] = before
            driver_state.cache_clear()

    assert state.status == UNUSABLE
    assert signal.Signals.SIGILL.name in state.detail
    assert "No configuration fixes this" in state.detail


def test_the_answer_is_cached_because_it_cannot_change():
    driver_state.cache_clear()
    first = driver_state("json")
    second = driver_state("json")
    assert first is second
    assert driver_state.cache_info().hits >= 1

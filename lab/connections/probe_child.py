"""The other end of the child-process probe. ``python -m lab.connections.probe_child``.

One JSON document in on stdin -- the connection, and the values behind every
reference it names -- one JSON document out on stdout: the
:class:`~lab.connections.probe.ConnectionTestResult`. Nothing else is printed
to stdout, so the parent can read the answer; a driver's own noise goes to
stderr, which the parent reads through a redactor.

This process needs no database, no vault and no key. If the driver hangs, the
parent stops this process; if the driver dies, only this process dies. That
is the whole reason it exists.
"""

from __future__ import annotations

import json
import sys


def main() -> int:
    from lab.connections.model import Connection  # noqa: PLC0415
    from lab.connections.probe import test_connection  # noqa: PLC0415

    payload = json.load(sys.stdin)
    connection = Connection.model_validate(payload["connection"])
    secrets: dict[str, str] = dict(payload.get("secrets") or {})
    result = test_connection(
        connection, resolve_secret=secrets.get, in_child=False,
    )
    json.dump(result.to_json(), sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())

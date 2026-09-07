"""APIs a workspace added, as rows -- and as a directory when something runs.

The corpus is research material and stays files in git (Proposal 0010 §2). An
API somebody adds through the interface is theirs, is attributed to them, and
is never a commit: since Proposal 0013 step 4 it is a row, and this package is
the two halves of that.

:mod:`lab.apis.registry`
    Writing and reading those rows. The ``api.yaml`` a person would have had
    is stored as JSON on the row, and each endpoint document beside it, so a
    row *is* the file the importer would have written.
:mod:`lab.apis.materialise`
    Writing them back out as a corpus-shaped directory, so the runner keeps
    one way to read an API (0010 §3). Everything that executes -- the planner,
    the budget, the recorder, ``lab`` and ``bench`` -- reads a directory, and
    turning a row into one at the edge is much smaller than teaching a dozen
    modules a second source.
"""

# `materialise` and `materialised` the *functions* are deliberately not
# re-exported here: they would shadow `lab.apis.materialise` the module, so
# `from lab.apis import materialise` would hand back one or the other
# depending on import order. They are imported from their module, where there
# is no ambiguity about which one you get -- the same rule
# `lab.datasets.__init__` follows for `preview`.
from lab.apis.registry import (
    CORPUS,
    ENTITY,
    WORKSPACE,
    ApiRecordError,
    LoadedApis,
    adopt_files,
    api_keys,
    create_api,
    delete_api,
    load_api_record,
    load_apis,
    origin_of,
    update_api,
)

__all__ = [
    "CORPUS",
    "ENTITY",
    "WORKSPACE",
    "ApiRecordError",
    "LoadedApis",
    "adopt_files",
    "api_keys",
    "create_api",
    "delete_api",
    "load_api_record",
    "load_apis",
    "origin_of",
    "update_api",
]

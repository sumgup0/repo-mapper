"""repo-mapper: a deterministic repository scan and the guide built from it.

Python 3.12 is the floor (design decision D8, raised from 3.9 on 2026-12-17).
From 3.12 the parser guards its own stack, so hostile source in a scanned
repository raises an error that can be caught; on 3.9 the same 400 KB file
overflowed the C stack and killed the process. Every entry point imports this
package first, so an older interpreter stops here with one clear message instead
of failing halfway through a scan.

Nothing in this file may need a newer Python than the ones it refuses.
"""

import sys

# The check ruff calls outdated is the point: it runs on the Pythons it refuses.
if sys.version_info < (3, 12):  # noqa: UP036
    _found = ".".join(str(part) for part in sys.version_info[:3])
    raise SystemExit(f"repo-mapper needs Python 3.12 or later; this is Python {_found}")

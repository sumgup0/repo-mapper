"""The one shape in which every scanner reports what it could not do."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class ScanWarning:
    """One degradation note, written into the map's ``warnings[]`` as ``str()`` of it.

    ``path`` is the scanned file the note is about, ``None`` for a note about
    the run as a whole. ``count`` is the number a counted message starts with
    ("3 imports left out ..."). They are fields, not text inside ``message``, so
    that notes many files share can be grouped and their counts added up
    without reading either back out of a string: a scanned repository chooses
    its own file names, and one may hold ``": "`` or digits.
    """

    message: str
    path: str | None = None
    count: int | None = field(default=None, kw_only=True)

    def __str__(self) -> str:
        text = self.message if self.count is None else f"{self.count} {self.message}"
        return text if self.path is None else f"{self.path}: {text}"

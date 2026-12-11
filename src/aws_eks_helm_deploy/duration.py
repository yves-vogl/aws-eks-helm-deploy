"""Parse the Go-duration subset accepted by TIMEOUT.

Kept free of package imports so both ``settings`` and ``helm.client`` can use it.
"""

from __future__ import annotations

import re
from typing import Final

__all__: list[str] = ["parse_duration"]

_DURATION_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"((?P<h>\d+)h)?((?P<m>\d+)m)?((?P<s>\d+)s)?", re.ASCII
)


def parse_duration(s: str) -> int:
    """Parse a Go-duration string into total seconds.

    Supported formats: ``"600s"``, ``"10m"``, ``"1h"``, ``"5m30s"``, ``"1h30m"``.

    Args:
        s: Go-duration string such as ``"600s"`` or ``"5m30s"``.

    Returns:
        Total seconds as an integer.

    Raises:
        ValueError: If the string does not match the pattern or adds up to zero.
    """
    m = _DURATION_PATTERN.fullmatch(s)
    if m is None or not any(m.group(k) for k in ("h", "m", "s")):
        raise ValueError(f"invalid timeout: {s!r}")
    total = int(m.group("h") or 0) * 3600 + int(m.group("m") or 0) * 60 + int(m.group("s") or 0)
    if total == 0:
        raise ValueError(f"invalid timeout: {s!r}")
    return total

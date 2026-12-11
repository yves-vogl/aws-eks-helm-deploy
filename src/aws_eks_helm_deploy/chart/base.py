"""ChartSource Protocol + ResolvedChart value object.

Uniform interface for LocalChart, RepoChart, OciChart.

LocalChart, RepoChart and OciChart implement this Protocol. ResolvedChart.name + .version
surface in the success message.

The ResolvedChart frozen dataclass lives here so all three ChartSource implementations can
share it.
"""

from __future__ import annotations

import contextlib
import dataclasses
import pathlib
from typing import Protocol, runtime_checkable

__all__: list[str] = ["ChartSource", "ResolvedChart"]


@dataclasses.dataclass(frozen=True)
class ResolvedChart:
    """Immutable resolved chart descriptor — shared by all chart sources."""

    name: str
    version: str
    source_path: pathlib.Path


@runtime_checkable
class ChartSource(Protocol):
    """Protocol satisfied by LocalChart, RepoChart, OciChart.

    .resolve() yields a ResolvedChart whose source_path is valid only inside
    the with-block. Implementations clean up tempdirs on context exit.
    LocalChart's resolve() is degenerate — yields the on-disk path; no cleanup.
    """

    def resolve(self) -> contextlib.AbstractContextManager[ResolvedChart]: ...

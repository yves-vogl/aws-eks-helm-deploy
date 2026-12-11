from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from typing import Final

# A named constant keeps release-please's python updater, which rewrites quoted
# `__version__ = "x.y.z"` assignments, away from this fallback.
_DEV_VERSION: Final[str] = "0.0.0-dev"

try:
    __version__: str = version("aws-eks-helm-deploy")
except PackageNotFoundError:
    __version__ = _DEV_VERSION

__all__ = ["__version__"]

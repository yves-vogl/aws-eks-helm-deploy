"""Final success or failure line of a pipe run.

Prints the same green check / red cross lines as bitbucket-pipes-toolkit, without
its side effects: the toolkit's ``fail()`` calls ``sys.exit(1)``, which would hide
the typed exit code that ``cli.main()`` returns.
"""

from __future__ import annotations

import sys
from typing import Final, TextIO

_GREEN: Final[str] = "\033[32m"
_RED: Final[str] = "\033[31m"
_RESET: Final[str] = "\033[0m"


class PipeIO:
    """Writes the final status line of a run to stdout.

    Args:
        stream: Where to write. Defaults to ``sys.stdout``, resolved at write time
            so pytest's ``capsys`` sees the output.
    """

    def __init__(self, stream: TextIO | None = None) -> None:
        self._stream = stream

    def _write(self, line: str) -> None:
        print(line, file=self._stream or sys.stdout, flush=True)

    def success(self, message: str) -> None:
        """Print a green ``✔ <message>`` line."""
        self._write(f"{_GREEN}✔ {message}{_RESET}")

    def fail(self, message: str) -> None:
        """Print a red ``✖ <message>`` line. Does not exit; the caller returns the code."""
        self._write(f"{_RED}✖ {message}{_RESET}")


__all__ = ["PipeIO"]

"""Pure-Python redactor for helm output streams.

Replaces ``data:`` and ``stringData:`` blocks of every ``kind: Secret`` YAML document
with the literal sentinel string ``<redacted>`` before the text is returned to any
caller (logs, PR comments, stdout).

Architecture:
    This module is pure Python (yaml + re only). NO subprocess is imported.
    The invariant of exactly 2 subprocess-importing files (helm/client.py
    and chart/oci.py) is preserved — this module adds no third import.

    This redactor is content-filter-only: it handles the raw text payload
    that flows into PR comments and stdout. structlog's ``bind_safe_context``
    handles structured-kwargs redaction at the logger
    boundary. Both layers remain independent — defense in depth.

helm-diff output:
    ``helm diff upgrade`` prints a unified diff, not YAML. Each resource starts
    with an unprefixed header line such as
    ``default, db-credentials, Secret (v1) has changed:`` (or ``has been added:``
    / ``has been removed:``), followed by content lines prefixed with ``+ ``,
    ``- `` or two spaces. Inside every block whose header names kind ``Secret``
    the lines under ``data:`` and ``stringData:`` are replaced by the sentinel at
    the same indentation (one line per diff marker, so a changed value still
    reads as removed plus added). Header and metadata lines are kept.

    Only Secret payloads are masked. Values in other resources, such as
    ConfigMaps, and Secret values that appear elsewhere (annotations, for
    example) pass through unchanged. helm-diff itself masks Secret values by
    default and only shows them with its ``--show-secrets`` flags, which the pipe
    never passes (there is no environment variable for them).

YAMLError passthrough contract:
    If ``yaml.safe_load_all()`` raises ``yaml.YAMLError`` (e.g., helm wrote a
    non-YAML progress message to stderr), the diff-block redaction above is
    applied; text without helm-diff Secret headers is returned unchanged. The
    redactor is a content filter, not a parser of last resort.
"""

from __future__ import annotations

import re
from typing import Any, Final

import yaml

# ---------------------------------------------------------------------------
# Module constants
# ---------------------------------------------------------------------------

REDACTED_SENTINEL: Final[str] = "<redacted>"

__all__: list[str] = ["redact_helm_output"]

# Header of a helm-diff resource block: "<namespace>, <name>, <Kind> (<apiVersion>) has ...".
# Header lines are never indented and never start with a diff marker.
_DIFF_HEADER: Final[re.Pattern[str]] = re.compile(
    r"^[^\s+\-].*, (?P<kind>\S+) \([^()]*\) "
    r"(?:has changed|has been added|has been removed|changed ownership)"
)
_PAYLOAD_KEY: Final[re.Pattern[str]] = re.compile(r"^(?P<key>data|stringData):(?P<rest>.*)$")
_DIFF_MARKERS: Final[str] = "+- "


# ---------------------------------------------------------------------------
# helm-diff (unified diff) handling
# ---------------------------------------------------------------------------


def _split_marker(line: str) -> tuple[str, str] | None:
    """Split a helm-diff content line into ``(marker, body)``, or None if unprefixed."""
    if len(line) >= 2 and line[0] in _DIFF_MARKERS and line[1] == " ":
        return line[0], line[2:]
    return None


def _mask_payload(
    lines: list[str], start: int, marker: str, key: re.Match[str]
) -> tuple[list[str], int]:
    """Mask the ``data:``/``stringData:`` block starting at ``lines[start]``.

    ``marker`` and ``key`` come from the key line itself. Returns the replacement
    lines and the index of the first line after the block.
    """
    inline = bool(key["rest"].strip())

    masked: list[str] = (
        [f"{marker} {key['key']}: {REDACTED_SENTINEL}"] if inline else [lines[start]]
    )
    indents: dict[str, str] = {}
    pending_blank: list[str] = []
    i = start + 1
    while i < len(lines):
        # Empty content lines are printed as "", "+ " or "- " (marker only).
        if lines[i].strip() in ("", "+", "-"):
            pending_blank.append(lines[i])
            i += 1
            continue
        nxt = _split_marker(lines[i])
        if nxt is None or not nxt[1].startswith(" "):
            break
        indents.setdefault(nxt[0], nxt[1][: len(nxt[1]) - len(nxt[1].lstrip(" "))])
        pending_blank = []
        i += 1
    if not inline:
        masked.extend(f"{m} {indent}{REDACTED_SENTINEL}" for m, indent in indents.items())
    masked.extend(pending_blank)
    return masked, i


def _redact_diff_secrets(text: str) -> str:
    """Mask Secret payloads in helm-diff output; other text is returned unchanged."""
    lines = text.split("\n")
    out: list[str] = []
    in_secret = False
    i = 0
    while i < len(lines):
        line = lines[i]
        header = _DIFF_HEADER.match(line)
        if header:
            in_secret = header["kind"] == "Secret"
        parsed = _split_marker(line) if in_secret else None
        key = _PAYLOAD_KEY.match(parsed[1]) if parsed else None
        if parsed is not None and key is not None:
            masked, i = _mask_payload(lines, i, parsed[0], key)
            out.extend(masked)
        else:
            out.append(line)
            i += 1
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def redact_helm_output(text: str) -> str:
    """Redact ``data:`` and ``stringData:`` blocks from ``kind: Secret`` YAML docs.

    Also masks Secret payloads in helm-diff output (see module docstring).

    Parses ``text`` as multi-document YAML via ``yaml.safe_load_all``.  For
    each document whose ``kind`` is ``"Secret"``, the ``data`` and
    ``stringData`` values are replaced with the literal sentinel string
    ``"<redacted>"``.  All other documents are passed through unchanged.

    Args:
        text: Raw stdout or stderr string captured from a helm subprocess.

    Returns:
        Re-serialised YAML string with Secret payloads replaced by the
        sentinel, or the original ``text`` verbatim if it cannot be parsed
        as YAML.
    """
    try:
        # SafeLoader rejects alias-expansion / billion-laughs attacks.
        docs: list[Any] = list(yaml.safe_load_all(text))
    except yaml.YAMLError:
        # Not YAML: helm-diff output is handled line by line, anything else
        # (e.g., progress messages on stderr) comes back unchanged.
        return _redact_diff_secrets(text)

    redacted = False
    for doc in docs:
        if isinstance(doc, dict) and doc.get("kind") == "Secret":
            if "data" in doc:
                doc["data"] = REDACTED_SENTINEL
                redacted = True
            if "stringData" in doc:
                doc["stringData"] = REDACTED_SENTINEL
                redacted = True

    if not redacted:
        # No Secret docs found — keep the original text to avoid YAML
        # re-serialization artefacts (e.g. appended '...\n' for scalar docs).
        # A helm-diff block can still parse as YAML, so run the diff pass too.
        return _redact_diff_secrets(text)

    return yaml.safe_dump_all(docs, sort_keys=False)

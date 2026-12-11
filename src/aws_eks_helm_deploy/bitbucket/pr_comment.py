"""Idempotent Bitbucket PR-comment poster for helm diff output.

Posts the redacted helm diff as a single, idempotent comment on the Bitbucket Cloud PR
when POST_DIFF_AS_COMMENT=true.

Architecture:
    HTTP is via stdlib ``urllib.request`` only. ``bitbucket-pipes-toolkit`` 6.2.0
    does NOT expose a PR-comments wrapper, and its ``HttpRequestsHandler`` calls
    ``fail()`` on HTTP errors — directly violating the required
    "4xx-tolerant, warning-only" contract. ``urllib.request`` gives full control over error
    handling with zero additional dependencies.

Invariant: NO ``subprocess`` import is present in this module. The token is
passed as a function-local ``str`` and placed in an HTTP ``Authorization: Bearer``
header inside ``_api_request``. It never touches subprocess argv.

Idempotency contract:
    1. GET  /2.0/repositories/{ws}/{repo}/pullrequests/{pr_id}/comments?pagelen=100
       and follow the ``next`` link (bounded by ``_MAX_COMMENT_PAGES``).
    2. Search each comment body for the marker ``<!-- aws-eks-helm-deploy:diff -->``.
    3. If found  → PUT  .../comments/{comment_id}   (replace existing body)
       If not    → POST .../comments                (create new comment)
    Non-2xx responses (including the status 0 used for network errors and
    timeouts) are logged as WARN (with token-scrubbed body) and the function
    returns — PR-comment posting is observability, not critical path.

Comment size:
    The Bitbucket Cloud REST API documents no maximum size for a comment body.
    The diff is therefore cut at ``_MAX_DIFF_CHARS`` (a conservative limit chosen
    here, not a documented one) and ends with a ``... (truncated)`` marker inside
    the code fence. The Markdown fence is always longer than the longest backtick
    run in the diff (CommonMark), so diff content cannot close it early.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any, Final

from aws_eks_helm_deploy.logging import get_logger

# ---------------------------------------------------------------------------
# Module constants
# ---------------------------------------------------------------------------

MARKER: Final[str] = "<!-- aws-eks-helm-deploy:diff -->"
BITBUCKET_API_BASE: Final[str] = "https://api.bitbucket.org/2.0"
_AUTH_HEADER_LINE: Final[re.Pattern[str]] = re.compile(r"^[Aa]uthorization:.*$", re.MULTILINE)
_HTTP_TIMEOUT_SECONDS: Final[int] = 10
_MAX_COMMENT_PAGES: Final[int] = 20  # 20 pages x 100 comments
_MAX_DIFF_CHARS: Final[int] = 30_000
_TRUNCATION_MARKER: Final[str] = "... (truncated)"
_BACKTICK_RUN: Final[re.Pattern[str]] = re.compile(r"`+")

__all__: list[str] = ["post_diff_comment"]

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _sanitize_response_body(body: str, token: str) -> str:
    """Strip token literal and Authorization header lines from a response body.

    Applied BEFORE any ``logger.warning(... body=...)`` call to prevent
    BITBUCKET_TOKEN values from appearing in logs.

    Args:
        body:  Raw HTTP response body string (may be empty).
        token: The literal token value to redact (may be empty).

    Returns:
        Scrubbed copy of ``body`` with token occurrences replaced by
        ``"<redacted-token>"`` and ``Authorization:`` lines replaced by
        ``"[Authorization: <redacted>]"``.
    """
    # Always strip Authorization header lines regardless of token value.
    scrubbed = _AUTH_HEADER_LINE.sub("[Authorization: <redacted>]", body)

    # Only replace token substring when token is truthy (non-empty).
    if token and token in scrubbed:
        scrubbed = scrubbed.replace(token, "<redacted-token>")

    return scrubbed


def _api_request(
    method: str,
    url: str,
    token: str,
    body: dict[str, Any] | None = None,
) -> tuple[int, str]:
    """Execute a single Bitbucket API request and return (status, response_body).

    Handles ``urllib.error.HTTPError`` (API-level errors, status >= 400),
    ``urllib.error.URLError`` (network-level errors) and ``TimeoutError``
    (``socket.timeout`` is an alias of it on Python 3.10+; urllib raises it
    unwrapped when a read times out) without raising — callers
    inspect the returned status code to decide how to log and whether to return
    early.

    Args:
        method: HTTP verb (``"GET"``, ``"POST"``, ``"PUT"``).
        url:    Full Bitbucket API URL.
        token:  Bearer token for the ``Authorization`` header.
        body:   Optional JSON-serialisable request body dict.

    Returns:
        Tuple of ``(http_status_code, response_body_string)``.
        On ``URLError`` or ``TimeoutError``, status is ``0`` and the body is the
        reason string.
    """
    headers: dict[str, str] = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    data: bytes | None = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)  # noqa: S310 — URL is constructed from BITBUCKET_API_BASE (static https) + path; no http:// schemes possible.

    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT_SECONDS) as resp:  # noqa: S310 — URL is constructed from BITBUCKET_API_BASE (static https) + caller-provided path segments; no http:// possible.
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")
    except urllib.error.URLError as exc:
        return 0, str(exc.reason)
    except TimeoutError as exc:
        return 0, f"timeout: {exc}"


def _is_success(status: int) -> bool:
    """Return True for a 2xx HTTP status (status 0 marks a network failure)."""
    return 200 <= status < 300


def _warn(phase: str, status: int, body: str, token: str) -> None:
    logger.warning(
        "bitbucket.pr_comment.api_error",
        phase=phase,
        status=status,
        body=_sanitize_response_body(body, token),
    )


def _find_marker_comment(comments_url: str, token: str) -> tuple[bool, int | None]:
    """Search the PR comments for the idempotency marker, following ``next`` links.

    Returns ``(ok, comment_id)``. ``ok`` is False when a request or parse step
    failed before the search could start; the caller then gives up. When the
    search ends early (page cap, foreign ``next`` URL) ``ok`` stays True and the
    id is None, so a new comment is created.
    """
    url: str = comments_url
    for _ in range(_MAX_COMMENT_PAGES):
        status, body = _api_request("GET", url, token)
        if not _is_success(status):
            _warn("get", status, body, token)
            return False, None
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            payload = None
        if not isinstance(payload, dict):
            _warn("get_parse", status, body, token)
            return False, None
        for comment in payload.get("values", []):
            if MARKER in comment.get("content", {}).get("raw", ""):
                return True, int(comment["id"])
        next_url = payload.get("next")
        if not isinstance(next_url, str):
            return True, None
        # The token goes into every request: never send it to a non-Bitbucket host.
        if not next_url.startswith(f"{BITBUCKET_API_BASE}/"):
            logger.warning("bitbucket.pr_comment.foreign_next_link", phase="get_next")
            return True, None
        url = next_url
    logger.warning("bitbucket.pr_comment.page_limit", pages=_MAX_COMMENT_PAGES)
    return True, None


def _fence_diff(diff_text: str) -> str:
    """Wrap ``diff_text`` in a ``diff`` code fence that the content cannot close.

    The fence is one backtick longer than the longest backtick run in the content
    (minimum three), as CommonMark requires.
    """
    longest = max((len(run) for run in _BACKTICK_RUN.findall(diff_text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}diff\n{diff_text}\n{fence}"


def _truncate_diff(diff_text: str) -> str:
    """Cut ``diff_text`` to ``_MAX_DIFF_CHARS`` and end it with a truncation marker."""
    if len(diff_text) <= _MAX_DIFF_CHARS:
        return diff_text
    logger.warning(
        "bitbucket.pr_comment.diff_truncated",
        length=len(diff_text),
        limit=_MAX_DIFF_CHARS,
    )
    keep = _MAX_DIFF_CHARS - len(_TRUNCATION_MARKER) - 1
    return f"{diff_text[:keep]}\n{_TRUNCATION_MARKER}"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def post_diff_comment(
    workspace: str,
    repo_slug: str,
    pr_id: str,
    diff_text: str,
    token: str,
    release: str,
    cluster: str,
) -> None:
    """Post (or update) the helm diff as a single idempotent Bitbucket PR comment.

    Implements the GET-then-POST-or-PUT idempotency algorithm. The function
    is fire-and-forget: all HTTP error paths emit a WARN log and return without
    raising — PR-comment posting is observability, not critical path.

    The ``diff_text`` MUST already be redacted before being passed to this
    function. The caller (``DiffAction.run``) is responsible for that invariant.

    Args:
        workspace: Bitbucket workspace slug (from ``BITBUCKET_WORKSPACE`` env var).
        repo_slug: Repository slug (from ``BITBUCKET_REPO_SLUG`` env var).
        pr_id:     Pull-request ID string (from ``BITBUCKET_PR_ID`` env var).
        diff_text: Redacted diff text to embed in the comment body.
        release:   Helm release name shown in the comment header.
        cluster:   Cluster name shown in the comment header.
        token:     Bitbucket App Password or access token (plain string after
                   SecretStr unwrap at the single call site in ``DiffAction``).
    """
    comments_url = (
        f"{BITBUCKET_API_BASE}/repositories/{workspace}/{repo_slug}"
        f"/pullrequests/{pr_id}/comments?pagelen=100"
    )

    # Steps 1-2: GET existing comments (all pages) and search for the marker.
    ok, existing_id = _find_marker_comment(comments_url, token)
    if not ok:
        return

    # Step 3: Build the comment body (marker on line 1).
    comment_payload: dict[str, Any] = {
        "content": {
            "raw": (
                f"{MARKER}\n## helm diff for `{release}` on `{cluster}`\n\n"
                f"{_fence_diff(_truncate_diff(diff_text))}"
            )
        }
    }

    # Step 4: POST (new) or PUT (update existing).
    if existing_id is None:
        status, body = _api_request("POST", comments_url, token, comment_payload)
    else:
        comment_url = (
            f"{BITBUCKET_API_BASE}/repositories/{workspace}/{repo_slug}"
            f"/pullrequests/{pr_id}/comments/{existing_id}"
        )
        status, body = _api_request("PUT", comment_url, token, comment_payload)

    # Step 5: Handle API errors on POST/PUT — warning-only, never raise.
    if not _is_success(status):
        _warn("post" if existing_id is None else "put", status, body, token)
        return

    # Step 6: Success log.
    logger.info(
        "bitbucket.pr_comment.posted",
        action="put" if existing_id else "post",
        pr_id=pr_id,
    )

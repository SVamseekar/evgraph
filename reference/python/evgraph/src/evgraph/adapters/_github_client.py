"""A small read-only GitHub client on the standard library.

It contacts api.github.com, and release-assets.githubusercontent.com for the content of
release files, which is read without the token. It contacts no other host. Every incomplete
or unexpected answer raises GitHubError, so a caller never works with part of the data.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit

API_HOST = "api.github.com"
API_URL = f"https://{API_HOST}"
FILES_HOST = "release-assets.githubusercontent.com"  # where GitHub redirects a read of a release file
TIMEOUT_SECONDS = 30
MAX_REDIRECTS = 5
PAGE_SIZE = 100
_MAX_ERROR_BYTES = 65_536  # of the answer that explains an error

_GITHUB_REMOTE = re.compile(
    r"(?:(?:https?|ssh|git)://(?:[^/@]*@)?(?:www\.|ssh\.)?github\.com(?::\d+)?/|(?:[^/@:]*@)?github\.com:)"
    r"/*([A-Za-z0-9._-]+/[A-Za-z0-9._-]+?)(?:\.git)?/*",
    re.IGNORECASE,
)
_NEXT_LINK = re.compile(r'<([^>]*)>\s*;[^,<]*\brel="next"')
# How GitHub begins its answer when the token lacks a permission.
_LACKS_PERMISSION = "Resource not accessible by "
# What GitHub says when it is the token of a workflow that lacks a permission.
_BY_INTEGRATION = f"{_LACKS_PERMISSION}integration"

FINE_GRAINED_MESSAGE = (
    "GitHub does not let fine-grained tokens read checks on a private repository, and offers no permission for it. "
    "Run evgraph in GitHub Actions, or use `gh auth login`."
)
WORKFLOW_MESSAGE = (
    "The workflow's token may not read everything evgraph needs. Add this to the job: `permissions:` with "
    "`contents: read`, `pull-requests: read`, `checks: read`, `statuses: read`."
)


class GitHubError(Exception):
    """GitHub could not be read completely. The message says what to do next."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        self.status = status
        super().__init__(message)


class GitHubRefused(GitHubError):
    """GitHub does not allow this token to read this. It is no rate limit or passing failure."""

    def __init__(
        self, message: str, *, status: int | None = None, said: str = "", fine_grained: bool = False
    ) -> None:
        self.said = said
        self.fine_grained = fine_grained
        super().__init__(message, status=status)

    @property
    def lacks_permission(self) -> bool:
        """True if every reason GitHub gave is a missing permission.

        `said` joins several reasons with "; ", so each part must be one.
        """
        return all(part.startswith(_LACKS_PERMISSION) for part in self.said.split("; "))


class GitHubNotFound(GitHubError):
    """A GraphQL query asked for something that the repository does not have."""


def required_read_message(refused: GitHubRefused, *, private: bool) -> str:
    """What to do when GitHub refuses a read that evgraph cannot work without."""
    if refused.lacks_permission and refused.fine_grained and private:
        return f"{FINE_GRAINED_MESSAGE} GitHub said: {refused.said}"
    if refused.said == _BY_INTEGRATION and os.environ.get("GITHUB_ACTIONS") == "true":
        return f"{WORKFLOW_MESSAGE} GitHub said: {refused.said}"
    return str(refused)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Leaves redirects to GitHubClient: urllib would send the token on to any host."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def build_opener(*handlers: urllib.request.BaseHandler) -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_NoRedirect, *handlers)


def find_token(explicit: str | None = None) -> str:
    """The first token of: explicit, GH_TOKEN, GITHUB_TOKEN, `gh auth token`."""
    for value in (explicit, os.environ.get("GH_TOKEN"), os.environ.get("GITHUB_TOKEN")):
        if value and value.strip():
            return value.strip()
    try:
        result = subprocess.run(
            ["gh", "auth", "token", "--hostname", "github.com"],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        result = None
    if result is not None and result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    raise GitHubError(
        "no GitHub token found. Set GH_TOKEN, or run `gh auth login`. Any GitHub token works for a public repository. "
        "For a private one, run evgraph in GitHub Actions or use `gh auth login`; fine-grained tokens do not work there."
    )


def repo_from_git_remote(cwd: Path | None = None) -> str:
    """OWNER/NAME of the `origin` remote. Errors never repeat its address, which can hold a password."""
    try:
        result = subprocess.run(
            ["git", "remote", "get-url", "origin"], cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT_SECONDS
        )
    except (OSError, subprocess.SubprocessError):
        result = None
    if result is None or result.returncode != 0:
        raise GitHubError("this folder has no git remote named origin. Name the repository with --repo OWNER/NAME.")
    match = _GITHUB_REMOTE.fullmatch(result.stdout.strip())
    if match is None:
        raise GitHubError("the origin remote is not on github.com. Name the repository with --repo OWNER/NAME.")
    return match.group(1)


def _is_on(url: str, host: str) -> bool:
    try:
        parts = urlsplit(url)
        return (
            parts.scheme == "https"
            and parts.hostname == host
            and parts.port in (None, 443)
            and parts.username is None
            and parts.password is None
        )
    except ValueError:
        return False


class GitHubClient:
    """Reads GitHub's REST and GraphQL APIs. `opener` needs only `.open(request, timeout=...)`."""

    def __init__(self, token: str, opener: Any = None) -> None:
        if not re.fullmatch(r"[!-~]+", token):
            raise GitHubError("the GitHub token contains characters that a token cannot have. Check its value.")
        self._token = token
        self._opener = opener if opener is not None else build_opener()

    def __repr__(self) -> str:
        return "GitHubClient()"

    def get(self, path: str, params: dict | None = None) -> Any:
        return self._request(self._url(path, params))[0]

    def get_all(self, path: str, params: dict | None = None, key: str | None = None) -> list:
        """Every item of every page. `key` selects the list inside an object response."""
        items: list = []
        stated: int | None = None
        url: str | None = self._url(path, {"per_page": PAGE_SIZE, **(params or {})})
        while url is not None:
            body, headers = self._request(url)
            if key is not None:
                if not isinstance(body, dict):
                    raise self._unexpected(url)
                stated = body.get("total_count", stated)
                body = body.get(key)
            if not isinstance(body, list):
                raise self._unexpected(url)
            items.extend(body)
            following = _NEXT_LINK.search(headers.get("Link") or "")
            url = following.group(1) if following else None
        if stated is not None and len(items) != stated:
            raise GitHubError(f"GitHub sent {len(items)} of {stated} items for {path}. Run the command again.")
        return items

    def graphql(self, query: str, variables: dict) -> dict:
        body, headers = self._request(f"{API_URL}/graphql", {"query": query, "variables": variables})
        if not isinstance(body, dict):
            raise self._unexpected("/graphql")
        errors = body.get("errors")
        if errors:
            if any(isinstance(e, dict) and e.get("type") == "RATE_LIMITED" for e in errors):
                raise GitHubError(_rate_limit_message(headers))
            messages = [str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in errors]
            message = (
                f"GitHub could not answer the query: {'; '.join(messages[:3])}. "
                "Check the token's access, or run the command again later."
            )
            missing = all(isinstance(e, dict) and e.get("type") == "NOT_FOUND" for e in errors)
            if missing and all(len(e.get("path") or ()) > 1 for e in errors):  # one part is the repository itself
                raise GitHubNotFound(self._safe(message))
            forbidden = all(isinstance(e, dict) and e.get("type") == "FORBIDDEN" for e in errors)
            if forbidden and not any("rate limit" in m.lower() for m in messages):
                raise self._refused(message, "; ".join(dict.fromkeys(messages)))
            raise GitHubError(self._safe(message))
        if not isinstance(body.get("data"), dict):
            raise self._unexpected("/graphql")
        return body["data"]

    def release_file(self, repo: str, asset_id: int, limit: int) -> bytes | None:
        """The content of a file of a release, or None if it is larger than `limit` bytes.

        GitHub redirects to an address with a signature. No error holds any part of it.
        """
        path = f"/repos/{repo}/releases/assets/{asset_id}"
        try:
            # One byte more shows that a file is too large.
            content = self._read(self._url(path, None), "application/octet-stream", limit=limit + 1, is_file=True)[0]
            return None if len(content) > limit else content
        except GitHubError as exc:
            failure = _without_address(exc, path)
        except Exception:  # whatever it is, its text can hold the address
            failure = self._unexpected(path)
        raise failure  # here and not above, where Python would add the first error as its context

    def _url(self, path: str, params: dict | None) -> str:
        return f"{API_URL}{path}" + (f"?{urlencode(params)}" if params else "")

    def _request(self, url: str, payload: dict | None = None) -> tuple[Any, Any]:
        raw, headers = self._read(url, "application/vnd.github+json", payload)
        try:
            return json.loads(raw.decode("utf-8")), headers
        except ValueError as exc:
            raise self._unexpected(url) from exc

    def _read(
        self, url: str, accept: str, payload: dict | None = None, limit: int | None = None, is_file: bool = False
    ) -> tuple[bytes, Any]:
        """At most `limit` bytes of an answer, and its headers. Only for a file is FILES_HOST followed."""
        hosts = (API_HOST, FILES_HOST) if is_file else (API_HOST,)
        for _ in range(MAX_REDIRECTS + 1):
            if not any(_is_on(url, host) for host in hosts):
                allowed = " and ".join(hosts)
                raise GitHubError(f"GitHub pointed to an address outside {allowed}, so it was not followed.")
            sent = {"Accept": accept, "User-Agent": "evgraph"}
            if _is_on(url, API_HOST):  # the token goes nowhere else
                sent |= {"Authorization": f"Bearer {self._token}", "X-GitHub-Api-Version": "2022-11-28"}
            data = None if payload is None else json.dumps(payload).encode("utf-8")
            request = urllib.request.Request(url, data=data, headers=sent)
            try:
                with self._opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                    return (response.read() if limit is None else response.read(limit)), response.headers
            except urllib.error.HTTPError as exc:
                location = exc.headers.get("Location") if exc.headers else None
                if exc.code in (301, 302, 303, 307, 308) and location and payload is None:
                    exc.close()
                    try:
                        url = urljoin(url, location)
                    except ValueError:
                        url = ""
                    continue
                raise self._http_error(exc, url) from exc
            except (OSError, HTTPException) as exc:
                reason = getattr(exc, "reason", None) or exc
                raise GitHubError(
                    self._safe(f"could not reach GitHub ({reason}). Check the network and run the command again.")
                ) from exc
        raise GitHubError("GitHub sent too many redirects. Run the command again later.")

    def _http_error(self, exc: urllib.error.HTTPError, url: str) -> GitHubError:
        code, headers = exc.code, exc.headers
        path = urlsplit(url).path
        try:
            detail = str(json.loads(exc.read(_MAX_ERROR_BYTES).decode("utf-8")).get("message") or "")
        except (OSError, HTTPException, ValueError, AttributeError):
            detail = ""
        said = f" GitHub said: {detail}" if detail else ""

        if code in (403, 429) and headers.get("x-ratelimit-remaining") == "0":
            message = _rate_limit_message(headers)
        elif code == 429 or (code == 403 and (headers.get("retry-after") or "rate limit" in detail.lower())):
            wait = headers.get("retry-after")
            when = f"in {wait} seconds" if wait and wait.isdecimal() else "in a few minutes"
            message = f"GitHub asked to slow down. Run the command again {when}."
        elif code == 401:
            message = "GitHub refused the token. It may be expired or mistyped. Set a valid GH_TOKEN, or run `gh auth login`."
        elif code == 403:
            needed = headers.get("x-accepted-github-permissions")
            hint = f" It needs the permission: {needed}." if needed else ""
            message = f"the token may not read {path}.{hint}{said}"
            return self._refused(message, detail, status=code)
        elif code == 404:
            message = f"{path} does not exist, or the token cannot see it. Check the name and the token's access."
        else:
            message = f"GitHub answered {code} for {path}.{said} Run the command again later."
        return GitHubError(self._safe(message), status=code)

    def _refused(self, message: str, said: str, *, status: int | None = None) -> GitHubRefused:
        return GitHubRefused(
            self._safe(message),
            status=status,
            said=self._safe(said),
            fine_grained=self._token.startswith("github_pat_"),
        )

    def _unexpected(self, where: str) -> GitHubError:
        return GitHubError(f"GitHub sent an unexpected answer for {urlsplit(where).path}. Run the command again later.")

    def _safe(self, text: str) -> str:
        """Text from GitHub, on one line, without control characters or the token."""
        return "".join(c if c.isprintable() else " " for c in text.replace(self._token, "[token]"))


def _without_address(exc: GitHubError, path: str) -> GitHubError:
    """The same failure in fixed words that name only `path`, without cause and context."""
    if isinstance(exc, GitHubRefused):
        return GitHubRefused(f"GitHub did not let evgraph read {path}.", status=exc.status)
    if exc.status in (403, 429) or exc.__cause__ is None:  # a rate limit, or a redirect that was not followed
        return GitHubError(str(exc), status=exc.status)
    if exc.status is None:
        return GitHubError("could not reach GitHub. Check the network and run the command again.")
    return GitHubError(f"GitHub answered {exc.status} for {path}. Run the command again later.", status=exc.status)


def _rate_limit_message(headers: Any) -> str:
    return f"GitHub's rate limit is used up. It resets at {_reset_time(headers)}. Run the command again then."


def _reset_time(headers: Any) -> str:
    try:
        moment = datetime.fromtimestamp(int(headers.get("x-ratelimit-reset")), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return "a time GitHub did not state"
    return moment.strftime("%Y-%m-%d %H:%M:%S UTC")

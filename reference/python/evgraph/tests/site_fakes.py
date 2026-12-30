"""Stand-ins for PyPI and npm, and builders for the answers that evgraph reads."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import urllib.error
from email.message import Message
from urllib.parse import quote

COMMIT, OTHER_COMMIT = "a" * 40, "b" * 40
_PUBLISH = "https://github.com/npm/attestation/tree/main/specs/publish/v0.1"


class SiteOpener:
    """Answers from `routes`, keyed by the whole address. An unknown one gets status 404.

    An answer is a JSON value, bytes, bytes with headers, or a number, which is an error status.
    """

    def __init__(self, routes: dict) -> None:
        self.routes = routes
        self.requests: list = []
        self.most_read = 0

    @property
    def urls(self) -> list[str]:
        return [request.full_url for request in self.requests]

    def open(self, request, timeout=None):
        self.requests.append(request)
        answer = self.routes.get(request.full_url, 404)
        if isinstance(answer, int):
            raise urllib.error.HTTPError(request.full_url, answer, "reason", Message(), io.BytesIO(b"{}"))
        content, headers = answer if isinstance(answer, tuple) else (answer, {})
        return _Response(self, content if isinstance(content, bytes) else json.dumps(content).encode(), headers)


class _Response(io.BytesIO):
    def __init__(self, opener: SiteOpener, content: bytes, headers: dict) -> None:
        super().__init__(content)
        self._opener = opener
        self.headers = Message()
        for name, value in headers.items():
            self.headers[name] = value

    def read(self, size=-1):
        content = super().read(size)
        self._opener.most_read = max(self._opener.most_read, len(content))
        return content


def _encoded(value) -> str:
    return base64.b64encode(json.dumps(value).encode()).decode()


def _sha256(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()


def _subject(name: str, kind: str, digest: str | None) -> list[dict]:
    return [{"name": name, **({} if digest is None else {"digest": {kind: digest}})}]


def github(repo: str) -> dict:
    """A publisher as PyPI shows it."""
    return {"kind": "GitHub", "repository": repo, "workflow": "publish.yml", "environment": None}


def pypi_provenance(file: str, *publishers, name: str | None = None, digest: str | None = "own") -> dict:
    """What PyPI lists for a file, with one attestation for each publisher."""
    subject = _subject(name or file, "sha256", _sha256(file) if digest == "own" else digest)
    signed = {"predicateType": "https://docs.pypi.org/attestations/publish/v1", "subject": subject, "predicate": None}
    attestations = [{"envelope": {"statement": _encoded(signed)}}]
    return {"attestation_bundles": [{"publisher": each, "attestations": attestations} for each in publishers]}


def encoded_subject(subject) -> dict:
    """What PyPI lists for a file published from o/r, with this value as the subject of the statement."""
    attestations = [{"envelope": {"statement": _encoded({"subject": subject})}}]
    return {"attestation_bundles": [{"publisher": github("o/r"), "attestations": attestations}]}


def pypi_routes(name: str, files: dict, version: str = "1.0.0") -> dict:
    """A package on PyPI. Each file has a publisher, no provenance (None), or an answer as SiteOpener takes it."""
    urls = [{"filename": file, "digests": {"sha256": _sha256(file)}} for file in files]
    routes = {f"https://pypi.org/pypi/{name}/{version}/json": {"info": {"name": name, "version": version}, "urls": urls}}
    for file, listed in files.items():
        if listed is None:
            continue
        is_answer = isinstance(listed, (bytes, int, float, str, list)) or isinstance(listed, dict) and (
            "attestation_bundles" in listed or not listed)
        routes[f"https://pypi.org/integrity/{name}/{version}/{file}/provenance"] = (
            listed if is_answer else pypi_provenance(file, listed))
    return routes


def statement(predicate_type: str, subject: list[dict], predicate: dict) -> dict:
    """One attestation as npm lists it."""
    signed = {"predicateType": predicate_type, "subject": subject, "predicate": predicate}
    return {"predicateType": predicate_type, "bundle": {"dsseEnvelope": {"payload": _encoded(signed)}}}


def _package_digest(name: str, version: str) -> bytes:
    return hashlib.sha512(f"{name}@{version}".encode()).digest()


def npm_provenance(
    name: str = "x", version: str = "1.0.0", *, address="https://github.com/o/r", commit=COMMIT, form="v1",
    subject: str | None = None, digest: str | None = "own", parts: list | None = None,
) -> dict:
    """The provenance that npm lists, in one of the two forms. `parts` replaces the list with the commit."""
    if form == "v1":
        if parts is None:
            parts = [] if commit is None else [{"uri": f"git+{address}@refs/tags/v1", "digest": {"gitCommit": commit}}]
        workflow = {"repository": address, "ref": "refs/tags/v1", "path": ".github/workflows/publish.yml"}
        build = {"externalParameters": {"workflow": workflow}, "resolvedDependencies": parts}
        predicate = {"buildDefinition": build}
    else:
        source = {"uri": address, **({} if commit is None else {"digest": {"sha1": commit}})}
        predicate = {"invocation": {"configSource": source}}
    about = subject or f"pkg:npm/{name.replace('@', '%40')}@{version}"
    of_package = _package_digest(name, version).hex() if digest == "own" else digest
    return statement(f"https://slsa.dev/provenance/{form}", _subject(about, "sha512", of_package), predicate)


def npm_routes(name: str, *listed, version: str = "1.0.0") -> dict:
    """A package on npm with these attestations beside npm's own.

    None means that npm lists no attestation at all. Any other single answer stands for the whole list.
    """
    package = quote(name, safe="@")
    integrity = f"sha512-{base64.b64encode(_package_digest(name, version)).decode()}"
    about = {"name": name, "version": version, "dist": {"integrity": integrity}}
    routes: dict = {f"https://registry.npmjs.org/{package}/{version}": about}
    if listed == (None,):
        return routes
    if len(listed) == 1 and not (isinstance(listed[0], dict) and "predicateType" in listed[0]):
        answer = listed[0]
    else:
        own = statement(_PUBLISH, _subject(f"pkg:npm/{name}@{version}", "sha512", "00"), {"name": name})
        answer = {"attestations": [own, *listed]}
    routes[f"https://registry.npmjs.org/-/npm/v1/attestations/{package}@{version}"] = answer
    return routes

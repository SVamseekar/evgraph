"""The rules about files of the project and files on the release.

A rule speaks only when the adapter recorded the listing that it rests on. A file of the repository is
called absent only when nothing stood in the way of seeing one.
"""

from __future__ import annotations

from evgraph_core import EvidenceGraph, EvidenceLevel, EvidenceNode, EvidenceStrength, Finding, Outcome, Reason

from evgraph_rules._release_graph import (
    PARTIAL_LISTING,
    ReleaseGraph,
    each_file,
    finding,
    listed,
    not_followed,
    not_opened,
    related_sentence,
)


def _in_state(files: list[EvidenceNode], state: str) -> list[EvidenceNode]:
    return [f for f in files if f.attributes["state"] == state]


def unseen_owner_place(listing: EvidenceNode, folders: tuple[str, ...] = (".github", "docs")) -> str | None:
    """Why a CODEOWNERS file in one of these folders may have been missed. `listing` is the lookup "files"."""
    if listing.attributes["result"] == "incomplete":
        return PARTIAL_LISTING
    places = [place for place in listing.attributes["unread_places"] if place.lower() in folders]
    return not_followed(places) if places else None


class _FileRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation."""

    id: str
    name: str
    kind: str
    place: str
    reasoning_class = EvidenceLevel.CONSISTENCY
    evidence_strength = EvidenceStrength.FOUND_ONLY

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        lookup = release.lookup(self.place)
        return [] if lookup is None else [self._judge(release, lookup)]

    def _judge(self, release: ReleaseGraph, lookup: EvidenceNode) -> Finding:
        raise NotImplementedError

    def _met(self, statement: str, cited: list[EvidenceNode]) -> Finding:
        return finding(self.id, Outcome.EXPECTATION_MET, statement, cited, None, self.reasoning_class)

    def _unknown(self, statement: str, cited: list[EvidenceNode]) -> Finding:
        return finding(self.id, Outcome.INCONCLUSIVE, statement, cited, Reason.DID_NOT_LOOK, self.reasoning_class)

    def _not_there(self, statement: str, cited: list[EvidenceNode]) -> Finding:
        return finding(
            self.id, Outcome.EXPECTATION_NOT_MET, statement, cited, Reason.NOT_THERE, self.reasoning_class
        )


class _RepositoryFileRule(_FileRule):
    """The base of the rules about one kind of file in the repository."""

    place = "files"
    label: str
    absent: str

    def _judge(self, release: ReleaseGraph, listing: EvidenceNode) -> Finding:
        files = release.files(self.kind)
        if found := _in_state(files, "found"):
            return self._met(self._found(release, found), found)
        if unopened := _in_state(files, "not-opened"):
            names = listed([release.file_name(f) for f in unopened])
            return self._unknown(f"{self.label}: {not_opened(names, len(unopened))}", unopened)

        looked = [release.target, listing]
        hidden = PARTIAL_LISTING if listing.attributes["result"] == "incomplete" else self._hidden(listing)
        if hidden:
            return self._unknown(f"{self.label}: could not tell, because {hidden}", looked)
        if beyond := self._beyond(listing):
            return self._unknown(beyond, looked)
        if empty := _in_state(files, "empty"):
            return self._not_there(self._empty(release, empty), empty)
        related = _in_state(files, "elsewhere")
        return self._not_there(self.absent + related_sentence(release, related), [*related, *looked])

    def _found(self, release: ReleaseGraph, files: list[EvidenceNode]) -> str:
        raise NotImplementedError

    def _empty(self, release: ReleaseGraph, files: list[EvidenceNode]) -> str:
        """For the kinds that the adapter can record as empty."""
        raise NotImplementedError

    def _hidden(self, listing: EvidenceNode) -> str | None:
        """What kept evgraph from seeing a file, apart from a part of the listing that did not come."""
        return None

    def _beyond(self, listing: EvidenceNode) -> str | None:
        """Why the rule has nothing to say about this repository."""
        return None


class CodeOwnersFileFoundRule(_RepositoryFileRule):
    """A CODEOWNERS file names at least one owner.

    Owners in lines that GitHub skips are not counted, such as a line whose pattern has a "[" without a backslash. So
    the number can be smaller than what a reader of the file counts.
    """

    id = "code-owners-file-found"
    name = "Code owners file found"
    kind = "code-owners"
    label = "Code owners file"
    absent = "No CODEOWNERS file in .github/, the top folder or docs/"

    def _found(self, release: ReleaseGraph, files: list[EvidenceNode]) -> str:
        # GitHub uses one file only, so the adapter records one.
        count = files[0].attributes["details"][0]
        return f"{release.file_name(files[0])} names {count} code owner{'' if count == '1' else 's'}"

    def _empty(self, release: ReleaseGraph, files: list[EvidenceNode]) -> str:
        return f"{release.file_name(files[0])} exists, but evgraph recognized no owner in it"

    def _hidden(self, listing: EvidenceNode) -> str | None:
        return unseen_owner_place(listing)


class LockfileFoundRule(_RepositoryFileRule):
    id = "lockfile-found"
    name = "Lockfile found"
    kind = "lockfile"
    label = "Lockfile"
    absent = "No lockfile that evgraph knows in the top folder"

    def _found(self, release: ReleaseGraph, files: list[EvidenceNode]) -> str:
        # The file is not opened, so nothing is said about what is in it.
        what = "Lockfile" if len(files) == 1 else "Lockfiles"
        return f"{what} in the top folder: {listed([release.file_name(f) for f in files])}"


class ExactBuildToolVersionFoundRule(_RepositoryFileRule):
    id = "exact-build-tool-version-found"
    name = "Exact version of a build tool found"
    kind = "version-file"
    label = "Version file"
    absent = "No exact version of a build tool in the files evgraph knows, in the top folder"

    def _found(self, release: ReleaseGraph, files: list[EvidenceNode]) -> str:
        parts = []
        for file in files:
            versions = file.attributes["details"]
            what = "an exact version" if len(versions) == 1 else "exact versions"
            parts.append(f"{release.file_name(file)} names {what}: {listed(versions)}")
        return each_file(parts)


class CompilerSafetyOptionFoundRule(_RepositoryFileRule):
    id = "compiler-safety-option-found"
    name = "Safety option of the compiler found"
    kind = "build-file"
    label = "Build file"
    absent = "No Makefile, CMakeLists.txt, meson.build or configure.ac in the top folder"
    reasoning_class = EvidenceLevel.HEURISTIC

    def _found(self, release: ReleaseGraph, files: list[EvidenceNode]) -> str:
        parts = []
        for file in files:
            options = file.attributes["details"]  # only known options, so the list stays short
            what = "a safety option" if len(options) == 1 else "safety options"
            parts.append(f"{release.file_name(file)} names {what} of the compiler: {', '.join(options)}")
        return each_file(parts)

    def _empty(self, release: ReleaseGraph, files: list[EvidenceNode]) -> str:
        *names, last = [release.file_name(f) for f in files]
        both = f"{', '.join(names)} or {last}" if names else last
        return f"No safety option that evgraph knows in {both}"

    def _beyond(self, listing: EvidenceNode) -> str | None:
        if listing.attributes["has_c_files"]:
            return None
        return "Evgraph knows safety options of the compiler only for C and C++, and the repository has no C or C++ file"


class _ReleaseFileRule(_FileRule):
    """The base of the rules about one kind of file on the release, known by its name."""

    place = "release-files"
    reasoning_class = EvidenceLevel.HEURISTIC
    one: str
    several: str

    def _judge(self, release: ReleaseGraph, lookup: EvidenceNode) -> Finding:
        files = release.files(self.kind)
        if found := _in_state(files, "found"):
            has = f"a file that is named like {self.one}"
            if len(found) > 1:
                has = f"files that are named like {self.several}"
            return self._met(f"The release has {has}: {listed([release.file_name(f) for f in found])}", found)
        if empty := _in_state(files, "empty"):
            verb = "is" if len(empty) == 1 else "are"
            return self._not_there(f"{listed([release.file_name(f) for f in empty])} {verb} empty", empty)
        count = lookup.attributes["count"]
        if count == 0:
            statement = "The release has no files"
        elif count == 1:
            statement = f"The 1 file on the release is not named like {self.one}"
        else:
            statement = f"None of the {count} files on the release is named like {self.one}"
        return self._not_there(statement, [release.target, lookup])


class ChecksumFileOnReleaseRule(_ReleaseFileRule):
    id = "checksum-file-on-release"
    name = "Checksum file on the release"
    kind = "checksum-file"
    one = "a checksum file"
    several = "checksum files"


class SignatureFileOnReleaseRule(_ReleaseFileRule):
    id = "signature-file-on-release"
    name = "Signature file on the release"
    kind = "signature-file"
    one = "a signature"
    several = "signatures"


class SbomFileOnReleaseRule(_ReleaseFileRule):
    id = "sbom-file-on-release"
    name = "SBOM file on the release"
    kind = "sbom-file"
    one = "an SBOM"
    several = "SBOMs"

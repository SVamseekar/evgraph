"""A stand-in for GitHubClient, and small builders for the GitHub answers the adapter reads."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from urllib.parse import quote

from evgraph.adapters._github_client import GitHubError, GitHubRefused

_ALIAS = re.compile(
    r'(\w+): (?:(object|pullRequest)\((?:oid|number): "?(\w+)"?\)'
    r'|(object|ref)\((?:expression|qualifiedName): ("(?:[^"\\]|\\.)*")\))'
)
PUBLISHED = "2026-01-10T00:00:00Z"
MERGED = "2026-01-05T00:00:00Z"
BY_INTEGRATION = "Resource not accessible by integration"
OWNER = "/repos/o/.github"  # the repository of o that holds files for all of its repositories


class FakeClient:
    """Answers from `routes`; a route that is an exception is raised, an unknown one fails the test.

    REST routes are keyed by path. GraphQL routes are keyed by "object:<sha>" or "pullRequest:<number>",
    with ":after:<cursor>" added for a later page. An object asked for by expression, such as
    "<sha>:docs/a.md", is keyed by "object:<expression>". The commits of one path have the key
    "/repos/o/r/commits?path=<path>", with "&sha=<sha>" added where that route is given. A branch or tag
    asked for by its full name has the key "ref:refs/heads/<branch>" or "ref:refs/tags/<tag>". A read that
    asks for one type of attestation has the key "<path>?predicate_type=<type>". A list that is asked for page
    by page is cut into pages, and ends at 1,000 entries as GitHub's lists of workflow runs do. The content of a
    release file has the key "asset:<id>".
    """

    def __init__(self, routes: dict) -> None:
        self.routes = routes
        self.requests: list[str] = []
        self.params: dict[str, dict | None] = {}  # of the last read, by path
        self.queries: list[str] = []

    def _answer(self, route: str):
        self.requests.append(route)
        if route not in self.routes:
            raise AssertionError(f"unexpected request: {route}")
        answer = self.routes[route]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def get(self, path, params=None):
        self.params[path] = params
        if "page" in (params or {}):
            start = (params["page"] - 1) * params["per_page"]
            end = min(start + params["per_page"], 1000)
            answer = self._answer(path)
            if not isinstance(answer, dict):
                return answer
            return {key: value[start:end] if isinstance(value, list) else value for key, value in answer.items()}
        if "path" not in (params or {}):
            return self._answer(path)
        route = f"{path}?path={params['path']}"
        from_commit = f"{route}&sha={params['sha']}"
        return self._answer(from_commit if from_commit in self.routes else route)

    def get_all(self, path, params=None, key=None):
        self.params[path] = params
        predicate = (params or {}).get("predicate_type")
        answer = self._answer(path if predicate is None else f"{path}?predicate_type={predicate}")
        return list(answer[key] if key is not None else answer)

    def graphql(self, query, variables):
        self.queries.append(query)
        suffix = f":after:{variables['after']}" if variables.get("after") else ""
        found = {
            alias: self._answer(f"{named}:{json.loads(text)}{suffix}" if named else f"{kind}:{name}{suffix}")
            for alias, kind, name, named, text in _ALIAS.findall(query)
        }
        assert found, "query asks for no known object"
        return {"repository": found}

    def release_file(self, repo, asset_id, limit):
        content = self._answer(f"asset:{asset_id}")
        return content if content is None or len(content) <= limit else None


def not_found() -> GitHubError:
    return GitHubError("missing", status=404)


def refused(said, fine_grained=False) -> GitHubRefused:
    return GitHubRefused("the usual message", status=403, said=said, fine_grained=fine_grained)


def sha(name) -> str:
    """A 40-character commit id that starts with something readable."""
    return str(name).encode().hex().ljust(40, "0")[:40]


def release(tag, published=PUBLISHED, *, prerelease=False, draft=False) -> dict:
    return {
        "id": 1,
        "tag_name": tag,
        "published_at": published,
        "prerelease": prerelease,
        "draft": draft,
        "immutable": False,
    }


def commit(name, subject=None, tree=None) -> dict:
    return {
        "sha": sha(name),
        "commit": {"tree": {"sha": sha(f"t{tree or name}")}, "message": subject or f"change {name}"},
    }


def page(nodes, *, total=None, cursor=None) -> dict:
    return {
        "totalCount": len(nodes) if total is None else total,
        "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
        "nodes": nodes,
    }


def actor(login, kind="User"):
    return None if login is None else {"login": login, "__typename": kind}


def review(number, login="bob", state="APPROVED", at="2026-01-04T00:00:00Z", *, on="head7", can_push=True, kind="User"):
    return {
        "fullDatabaseId": str(number),
        "state": state,
        "submittedAt": at,
        "authorCanPushToRepository": can_push,
        "author": actor(login, kind),
        "commit": None if on is None else {"oid": sha(on)},
    }


def pull_commit(name, *logins, parents=1) -> dict:
    """A commit of a pull request. The first login is the author, the others are co-authors."""
    users = [{"user": None if login is None else {"login": login}} for login in (logins or ("alice",))]
    return {"commit": {"oid": sha(name), "parents": {"totalCount": parents}, "author": users[0], "authors": page(users)}}


def merge_commit(name, *parents, first_through=None) -> dict:
    """The commit that a pull request was merged with. For one with a single parent, see land.

    `first_through` is the pull request that the first parent came through.
    """
    through = {"nodes": [] if first_through is None else [{"number": first_through}]}
    nodes = [{"oid": sha(parent), "associatedPullRequests": through} for parent in parents[:1]]
    return {"oid": sha(name), "parents": {"totalCount": len(parents), "nodes": nodes}}


def land(routes, number, *names, onto="base") -> None:
    """Merges a pull request as these commits, oldest first: one for a squash, or each for a rebase."""
    parents = ("earlier", onto, *names)
    through = (number + 1000, *[number] * len(names))
    history = [
        {
            "oid": sha(name),
            "parents": {"totalCount": 1, "nodes": [{"oid": sha(parent)}]},
            "associatedPullRequests": {"nodes": [{"number": by}]},
            "signature": None,
        }
        for name, parent, by in zip((onto, *names), parents, through)
    ]
    routes[f"pullRequest:{number}"].update(
        commits=page([pull_commit(name) for name in names]),
        mergeCommit=merge_commit(names[-1], (onto, *names)[-2], first_through=through[-2]),
    )
    routes[f"object:{sha(names[-1])}"]["history"] = {"nodes": history[::-1]}
    routes[f"/repos/o/r/compare/{sha(names[-1])}...{sha('new')}"] = {"status": "ahead"}


def pull(
    number, *, author="alice", kind="User", merged=MERGED, merged_by="alice", head=None, reviews=None, commits=None,
    files=(),
):
    head = head or f"head{number}"
    return {
        "number": number,
        "author": actor(author, kind),
        "mergedAt": merged,
        "mergedBy": actor(merged_by),
        "baseRefName": "main",
        "baseRefOid": sha("base"),
        "headRefOid": sha(head),
        "reviews": reviews if isinstance(reviews, dict) else page(reviews or []),
        "commits": commits if isinstance(commits, dict) else page(commits or [pull_commit(head)]),
        "mergeCommit": merge_commit("merge", "base", head),
        "files": {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": path} for path in files]},
    }


def association(number, merged=MERGED, repo="o/r") -> dict:
    return {"number": number, "mergedAt": merged, "baseRepository": {"nameWithOwner": repo}}


def check_run(number, name="test", conclusion="success", at="2026-01-04T00:00:00Z", *, suite=1, started=None) -> dict:
    return {
        "id": number,
        "name": name,
        "conclusion": conclusion,
        "started_at": started or at,
        "completed_at": at,
        "check_suite": {"id": suite},
    }


def add_checks(routes, name, runs=(), statuses=()) -> None:
    routes[f"/repos/o/r/commits/{sha(name)}/check-runs"] = {"total_count": len(runs), "check_runs": list(runs)}
    routes[f"/repos/o/r/commits/{sha(name)}/statuses"] = list(statuses)
    routes[f"/repos/o/r/commits/{sha(name)}/check-suites"] = {"total_count": len({r["check_suite"]["id"] for r in runs})}


def add_tag(routes, tag, name) -> None:
    routes[f"/repos/o/r/git/ref/tags/{tag}"] = {"object": {"type": "commit", "sha": sha(name)}}


def add_pull(routes, number, brought, *, runs=(), statuses=(), merged=MERGED, **details) -> None:
    """One merged pull request that `brought` in these commits, with the checks of its last commit."""
    for name in brought:
        routes[f"object:{sha(name)}"] = {
            "associatedPullRequests": page([association(number, merged)]),
            "signature": None,
        }
    routes[f"pullRequest:{number}"] = pull(number, merged=merged, **details)
    add_checks(routes, details.get("head") or f"head{number}", runs, statuses)


def blob_id(path: str) -> str:
    """sha(path), or a digest for a path that is too long to keep its id apart from others."""
    return sha(path) if len(path.encode()) <= 20 else hashlib.sha1(path.encode()).hexdigest()


def blob(text: str | bytes) -> dict:
    """The content of a file by its id. GitHub breaks it into lines."""
    content = text if isinstance(text, bytes) else text.encode()
    return {"content": base64.encodebytes(content).decode(), "encoding": "base64", "size": len(content)}


def tree_entry(path, *, size=10, mode="100644", kind="blob", blob=None) -> dict:
    entry = {"path": path, "mode": mode, "type": kind, "sha": blob or blob_id(path)}
    return entry if size is None else {**entry, "size": size}


def add_files(routes, files: dict[str, str], *, links: dict[str, str] | None = None, truncated=False, extra=()) -> None:
    """The files at the release tag, path -> text, and symbolic links, path -> target.

    `extra` takes entries of the listing as GitHub sends them. No file has a commit yet; see add_history.
    """
    links = links or {}
    folders = {path[:at] for path in (*files, *links) for at, char in enumerate(path) if char == "/"}
    tree = [
        *(tree_entry(path, mode="040000", kind="tree", size=None) for path in folders),
        *(tree_entry(path, size=len(text.encode())) for path, text in files.items()),
        *(tree_entry(path, size=len(target.encode()), mode="120000") for path, target in links.items()),
    ]
    routes[f"/repos/o/r/git/trees/{sha('new')}"] = {"tree": [*tree, *extra], "truncated": truncated}
    for path, text in (files | links).items():
        routes[f"object:{blob_id(path)}"] = {"text": text, "isTruncated": False}
        routes[f"/repos/o/r/git/blobs/{blob_id(path)}"] = blob(text)
        routes[f"/repos/o/r/commits?path={path}"] = []


def add_history(routes, path, *versions, parents=None, start=None) -> None:
    """The commits that changed a file, as (name, text), newest first.

    The first parent of each is the next older one, unless `parents` holds another as name -> (name, text).
    `start` is the commit they are asked for from, if not any. A text of None means that the file was
    not there. A dict is the answer as GitHub sends it.
    """
    following = [*versions[1:], None]
    listed = []
    for (name, text), older in zip(versions, following):
        parent = (parents or {}).get(name, older)
        listed.append({**commit(name), "parents": [] if parent is None else [{"sha": sha(parent[0])}]})
        for at, content in ((name, text), *([] if parent is None else [parent])):
            answer = {"text": content, "isTruncated": False} if isinstance(content, str) else content
            routes[f"object:{sha(at)}:{path}"] = answer
        routes.setdefault(f"object:{sha(name)}", {"associatedPullRequests": page([]), "signature": None})
    # What a pull request brings unless a test says otherwise: "merge" puts the newest text on "base".
    routes.setdefault(f"object:{sha('base')}:{path}", {"text": "before", "isTruncated": False})
    routes.setdefault(f"object:{sha('merge')}:{path}", routes[f"object:{sha(versions[0][0])}:{path}"])
    routes[f"/repos/o/r/commits?path={path}" + (f"&sha={sha(start)}" if start else "")] = listed


def add_workflow(routes, path, text) -> None:
    """A workflow file at the release tag, beside the files that are there already."""
    listing = routes[f"/repos/o/r/git/trees/{sha('new')}"]["tree"]
    listing.append(tree_entry(path, size=len(text.encode()), blob=hashlib.sha1(path.encode()).hexdigest()))
    routes[f"object:{listing[-1]['sha']}"] = {"text": text, "isTruncated": False}


def job(number, name, *steps, conclusion="success") -> dict:
    """GitHub's record of a job. A step is a name, or a pair of name and conclusion."""
    pairs = [(step, "success") if isinstance(step, str) else step for step in steps]
    if pairs:
        pairs = [("Set up job", "success"), *pairs, ("Complete job", "success")]
    return {
        "id": number,
        "name": name,
        "conclusion": conclusion,
        "started_at": "2026-01-09T00:01:00Z",
        "steps": [{"name": step, "conclusion": result} for step, result in pairs],
    }


def _run(routes, number, path, jobs, event, on, branch, at) -> dict:
    routes[f"/repos/o/r/actions/runs/{number}/jobs"] = {"total_count": len(jobs), "jobs": list(jobs)}
    return {
        "id": number,
        "path": path,
        "event": event,
        "head_sha": sha(on),
        "head_branch": branch,
        "created_at": at,
        "run_started_at": at,
    }


def add_run(
    routes, number, path, *jobs, event="push", on="new", branch="main", at="2026-01-09T00:00:00Z"
) -> None:
    """A run of a workflow for the released commit, with the record of its jobs."""
    listed = routes["/repos/o/r/actions/runs"]
    listed["workflow_runs"].append(_run(routes, number, path, jobs, event, on, branch, at))
    listed["total_count"] += 1


def scheduled_runs(path) -> str:
    """The route of the scheduled runs of a workflow file."""
    return f"/repos/o/r/actions/workflows/{quote(path.rpartition('/')[2], safe='')}/runs"


def add_scheduled_run(
    routes, number, path, text, *jobs, on="later", branch="main", at="2026-01-20T00:00:00Z"
) -> None:
    """The newest scheduled run of a workflow, with its jobs and the file at its commit."""
    run = _run(routes, number, path, jobs, "schedule", on, branch, at)
    routes[scheduled_runs(path)] = {"total_count": 9, "workflow_runs": [run]}
    routes[f"object:{sha(on)}:{path}"] = {"text": text, "isTruncated": False}


def add_release_files(routes, *names, size=10) -> None:
    """The files of the release. GitHub lists no attestation for any of them; see add_attestations."""
    routes["/repos/o/r/releases/1/assets"] = []
    for name in names:
        _add_asset(routes, name, b"x" * size, sha(name))


def add_release_texts(routes, texts: dict[str, str | bytes]) -> None:
    """Files of the release with these contents, beside those that are there already. The digests are true."""
    for name, text in texts.items():
        content = text if isinstance(text, bytes) else text.encode()
        _add_asset(routes, name, content, hashlib.sha256(content).hexdigest())


def _add_asset(routes, name, content, digest) -> None:
    listed = routes["/repos/o/r/releases/1/assets"]
    number = len(listed) + 1
    listed.append(
        {"id": number, "name": name, "size": len(content), "state": "uploaded", "digest": f"sha256:{digest}"}
    )
    routes[f"asset:{number}"] = content
    routes[f"/repos/o/r/attestations/sha256:{digest}"] = not_found()


_PREDICATES = {
    "provenance": "https://slsa.dev/provenance/v1",
    "sbom": "https://spdx.dev/Document/v2.3",
    "release": "https://in-toto.io/attestation/release/v0.2",
    "other": "https://example.org/other",
}


def attestation(kind, *, bundle=True) -> dict:
    """One attestation as GitHub lists it. Its bundle can be null, and then its type cannot be read."""
    if not bundle:
        return {"bundle": None}
    payload = base64.b64encode(json.dumps({"predicateType": _PREDICATES[kind]}).encode()).decode()
    return {"bundle": {"dsseEnvelope": {"payload": payload}}}


def add_attestations(routes, name, *types, bundles=True) -> None:
    """The attestations of one release file, one for each type. Without bundles GitHub tells types by filter only."""
    path = f"/repos/o/r/attestations/sha256:{sha(name)}"
    routes[path] = {"attestations": [attestation(kind, bundle=bundles) for kind in types]}
    if not bundles:
        for asked in ("provenance", "sbom", "release"):
            matching = [attestation(kind, bundle=False) for kind in types if kind == asked]
            routes[f"{path}?predicate_type={asked}"] = {"attestations": matching}


def signature(login="alice", github=False, valid=True, state="VALID") -> dict:
    signer = None if login is None else {"login": login}
    return {"isValid": valid, "state": state, "wasSignedByGitHub": github, "signer": signer}


def add_branch(routes, name, *, rules=(), protected=False, update_rule=None) -> None:
    """A branch with the rules of its rulesets, and its classic protection as REST and GraphQL show it."""
    quoted = quote(name, safe="")
    routes[f"/repos/o/r/rules/branches/{quoted}"] = list(rules)
    routes[f"/repos/o/r/branches/{quoted}"] = {"name": name, "protection": {"enabled": protected}}
    routes[f"ref:refs/heads/{name}"] = {"refUpdateRule": update_rule}


def owner_repo(tree, private=False, name="o/.github"):
    """A change to routes that gives the owner a .github repository with this listing."""

    def change(routes):
        routes[OWNER] = {"full_name": name, "private": private}
        routes[f"{OWNER}/git/trees/HEAD"] = tree
        routes[f"object:{sha('p')}"] = {"text": "Mail us.", "isTruncated": False}

    return change


def policy(*paths, truncated=False, **entry):
    """The listing of the owner's repository with these files, which all read "Mail us."."""
    return {"truncated": truncated, "tree": [tree_entry(path, blob=sha("p"), **entry) for path in paths]}


POLICY = policy("SECURITY.md")


def range_routes(new, old=(), *, status="ahead", tag="v1.1.0", previous="v1.0.0") -> dict:
    """Two releases of o/r with `new` commits between them, and `old` ones only in the previous."""
    routes = {
        "/repos/o/r": {"full_name": "o/r", "default_branch": "main"},
        "/repos/o/r/actions/runs": {"total_count": 0, "workflow_runs": []},
        "/repos/o/r/rulesets": [],
        "/repos/o/r/environments": {"total_count": 0, "environments": []},
        "/repos/o/r/private-vulnerability-reporting": {"enabled": False},
        "/repos/o/r/security-advisories": [],
        "/repos/o/r/dependabot/alerts": [],
        "/advisories": [],
        f"ref:refs/tags/{tag}": {"rules": page([])},
        "/repos/o/r/releases/latest": release(tag),
        "/repos/o/r/releases": [release(tag), release(previous, "2026-01-01T00:00:00Z")],
        f"/repos/o/r/releases/tags/{tag}": release(tag),
        f"/repos/o/r/compare/{sha('old')}...{sha('new')}": {
            "status": status,
            "total_commits": len(new),
            "commits": list(new),
        },
        f"/repos/o/r/compare/{sha('new')}...{sha('old')}": {
            "status": status,
            "total_commits": len(old),
            "commits": list(old),
        },
    }
    for name in ("new", "old"):  # see add_history
        routes[f"/repos/o/r/compare/{sha('merge')}...{sha(name)}"] = {"status": "ahead"}
    add_tag(routes, tag, "new")
    add_tag(routes, previous, "old")
    add_checks(routes, "new")
    add_branch(routes, "main")
    add_files(routes, {})
    add_release_files(routes)
    routes["/repos/o/.github"] = not_found()
    for item in new:
        routes.setdefault(f"object:{item['sha']}", {"associatedPullRequests": page([]), "signature": None})
    return routes


def small_routes() -> dict:
    """A release with an approved pull request, two without an approval, and a commit without a pull request."""
    routes = range_routes([commit("a"), commit("b"), commit("c"), commit("d", "chore: direct")])
    add_pull(routes, 7, ["a"], reviews=[review(1)], runs=[check_run(11)])
    add_pull(routes, 8, ["b"], runs=[check_run(12, "lint", "failure")])
    add_pull(routes, 9, ["c"], runs=[check_run(13)])
    add_checks(routes, "new", [check_run(14), check_run(15, "deploy", "skipped")])
    return routes

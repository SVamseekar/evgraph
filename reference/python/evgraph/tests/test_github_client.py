import io
import json
import subprocess
import urllib.error
import urllib.request
from email.message import Message
from http.client import IncompleteRead

import pytest

from evgraph.adapters import _github_client
from evgraph.adapters._github_client import GitHubClient, GitHubError, GitHubRefused, find_token

TOKEN = "ghp_secret123"


class Response:
    def __init__(self, body, headers=None):
        self._body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.headers = Message()
        for name, value in (headers or {}).items():
            self.headers[name] = value

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def http_error(code, body=None, headers=None):
    message = Message()
    for name, value in (headers or {}).items():
        message[name] = value
    data = io.BytesIO(json.dumps(body or {}).encode())
    return urllib.error.HTTPError("https://api.github.com/x", code, "reason", message, data)


class FakeOpener:
    """Answers each request with the next prepared item; exceptions are raised."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def client(*answers):
    opener = FakeOpener(*answers)
    return GitHubClient(TOKEN, opener=opener), opener


@pytest.fixture
def no_tokens(monkeypatch):
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    def missing(*args, **kwargs):
        raise FileNotFoundError("gh")

    monkeypatch.setattr(_github_client.subprocess, "run", missing)


def test_token_order(no_tokens, monkeypatch):
    calls = []

    def gh(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="from-gh\n", stderr="")

    monkeypatch.setattr(_github_client.subprocess, "run", gh)
    assert find_token() == "from-gh"
    assert calls == [["gh", "auth", "token", "--hostname", "github.com"]]
    monkeypatch.setenv("GITHUB_TOKEN", "from-github-token")
    assert find_token() == "from-github-token"
    monkeypatch.setenv("GH_TOKEN", "from-gh-token")
    assert find_token() == "from-gh-token"
    assert find_token("explicit") == "explicit"


def test_no_token_says_how_to_get_one(no_tokens):
    with pytest.raises(GitHubError) as error:
        find_token()
    assert str(error.value) == (
        "no GitHub token found. Set GH_TOKEN, or run `gh auth login`. Any GitHub token works for a public repository. "
        "For a private one, run evgraph in GitHub Actions or use `gh auth login`; fine-grained tokens do not work there.")


def test_unusable_token_is_refused_without_repeating_it():
    for bad in ("ghp_abc\nX-Other: 1", "ghp_abcé", "ghp abc"):
        with pytest.raises(GitHubError) as error:
            GitHubClient(bad, opener=FakeOpener())
        assert "ghp" not in str(error.value)


def test_get_all_reads_every_page():
    github, opener = client(
        Response(
            [{"n": i} for i in range(100)],
            {"Link": '<https://api.github.com/x?per_page=100&page=2>; rel="next", <https://api.github.com/x?page=2>; rel="last"'},
        ),
        Response([{"n": i} for i in range(3)], {"Link": '<https://api.github.com/x?page=1>; rel="prev"'}),
    )
    assert len(github.get_all("/x")) == 103
    assert "per_page=100" in opener.requests[0].full_url
    assert opener.requests[1].full_url == "https://api.github.com/x?per_page=100&page=2"


def test_get_all_reads_the_list_inside_an_object():
    github, _ = client(Response({"total_count": 1, "check_runs": [{"id": 1}]}))
    assert github.get_all("/x", key="check_runs") == [{"id": 1}]


def test_get_all_raises_when_fewer_items_arrive_than_github_states():
    github, _ = client(Response({"total_count": 2, "check_runs": [{"id": 1}]}))
    with pytest.raises(GitHubError, match="1 of 2"):
        github.get_all("/x", key="check_runs")


def test_get_all_raises_on_an_unexpected_shape():
    for body in ({"message": "odd"}, [], "text"):
        github, _ = client(Response(body))
        with pytest.raises(GitHubError):
            github.get_all("/x", key="check_runs")
    github, _ = client(Response({"message": "odd"}))
    with pytest.raises(GitHubError):
        github.get_all("/x")


def test_next_page_on_another_host_is_refused():
    github, opener = client(Response([1], {"Link": '<https://example.com/x?page=2>; rel="next"'}))
    with pytest.raises(GitHubError):
        github.get_all("/x")
    assert len(opener.requests) == 1


def test_404_mentions_access():
    github, _ = client(http_error(404, {"message": "Not Found"}))
    with pytest.raises(GitHubError) as error:
        github.get("/repos/o/r")
    assert "does not exist" in str(error.value)
    assert "token cannot see it" in str(error.value)
    assert error.value.status == 404


def test_401_says_the_token_was_refused():
    github, _ = client(http_error(401, {"message": "Bad credentials"}))
    with pytest.raises(GitHubError, match="token"):
        github.get("/x")


def test_rate_limit_names_reset_time():
    github, _ = client(http_error(403, {}, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1790000000"}))
    with pytest.raises(GitHubError) as error:
        github.get("/x")
    assert "2026-09-21 14:13:20 UTC" in str(error.value)


def test_secondary_rate_limit_names_the_wait():
    for code in (403, 429):
        github, _ = client(http_error(code, {"message": "slow down"}, {"retry-after": "60"}))
        with pytest.raises(GitHubError, match="60 seconds"):
            github.get("/x")


def test_a_wait_that_is_no_number_is_not_repeated():
    github, _ = client(http_error(429, {}, {"retry-after": "Wed, 21 Oct 2026 07:28:00 GMT"}))
    with pytest.raises(GitHubError, match="slow down.*in a few minutes"):
        github.get("/x")


def test_403_names_missing_permission():
    github, _ = client(
        http_error(403, {"message": "Resource not accessible"}, {"x-accepted-github-permissions": "checks=read"})
    )
    with pytest.raises(GitHubError) as error:
        github.get("/x")
    assert "checks=read" in str(error.value)
    assert "Resource not accessible" in str(error.value)


def test_graphql_returns_data():
    github, opener = client(Response({"data": {"a": 1}}))
    assert github.graphql("query", {"v": 2}) == {"a": 1}
    assert json.loads(opener.requests[0].data) == {"query": "query", "variables": {"v": 2}}
    assert opener.requests[0].full_url == "https://api.github.com/graphql"


def test_graphql_errors_raise():
    github, _ = client(Response({"data": {"a": 1}, "errors": [{"message": "field failed"}]}))
    with pytest.raises(GitHubError, match="field failed"):
        github.graphql("query", {})


def test_graphql_without_data_raises():
    github, _ = client(Response({"data": None}))
    with pytest.raises(GitHubError):
        github.graphql("query", {})


@pytest.mark.parametrize(
    "answer",
    [
        urllib.error.URLError("no route"),
        TimeoutError("timed out"),
        IncompleteRead(b"par"),
        Response(b"<html>"),
        Response(b"\xff\xfe"),
    ],
    ids=["url-error", "timeout", "incomplete", "not-json", "not-utf8"],
)
def test_network_failure_and_bad_json_raise(answer):
    github, _ = client(answer)
    with pytest.raises(GitHubError):
        github.get("/x")


def test_redirect_same_host_followed():
    github, opener = client(
        http_error(301, {}, {"Location": "https://api.github.com/repositories/1"}), Response({"id": 1})
    )
    assert github.get("/repos/o/old") == {"id": 1}
    assert opener.requests[1].full_url == "https://api.github.com/repositories/1"


@pytest.mark.parametrize(
    "location",
    [
        "https://example.com/",
        "http://api.github.com/x",
        "https://api.github.com.example.com/",
        "https://api.github.com:8443/x",
        "https://api.github.com@example.com/",
        "//example.com/x",
        "file:///etc/passwd",
        "https://api.github.com:bad/x",
    ],
)
def test_redirect_other_host_refused(location):
    github, opener = client(http_error(301, {}, {"Location": location}), Response({"id": 1}))
    with pytest.raises(GitHubError):
        github.get("/x")
    assert len(opener.requests) == 1


def test_endless_redirects_raise():
    github, opener = client(*[http_error(302, {}, {"Location": "/x"}) for _ in range(20)])
    with pytest.raises(GitHubError, match="redirect"):
        github.get("/x")
    assert len(opener.requests) < 20


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_default_opener_does_not_follow_redirects_itself(code):
    """The standard opener would resend Authorization to the new host."""
    seen = []

    class Transport(urllib.request.HTTPSHandler):
        def https_open(self, request):
            seen.append(request.full_url)
            headers = Message()
            headers["Location"] = "https://example.com/"
            response = urllib.response.addinfourl(io.BytesIO(b"{}"), headers, request.full_url, code)
            response.msg = "redirect"
            return response

    github = GitHubClient(TOKEN, opener=_github_client.build_opener(Transport()))
    with pytest.raises(GitHubError):
        github.get("/x")
    assert seen == ["https://api.github.com/x"]


def test_token_never_in_error_or_repr():
    github, opener = client(http_error(500, {"message": f"echo {TOKEN}"}))
    with pytest.raises(GitHubError) as error:
        github.get("/x")
    assert opener.requests[0].get_header("Authorization") == f"Bearer {TOKEN}"
    assert TOKEN not in str(error.value)
    assert TOKEN not in repr(error.value)
    assert TOKEN not in repr(github)


def test_control_characters_from_github_are_removed_from_errors():
    github, _ = client(http_error(500, {"message": "bad\x1b[31m\nthing"}))
    with pytest.raises(GitHubError) as error:
        github.get("/x")
    assert "\x1b" not in str(error.value) and "\n" not in str(error.value)


def test_graphql_rate_limit_names_reset_time():
    body = {"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]}
    github, _ = client(Response(body, {"x-ratelimit-reset": "1790000000"}))
    with pytest.raises(GitHubError, match="2026-09-21 14:13:20 UTC"):
        github.graphql("query", {})


def test_graphql_errors_say_what_to_do_next():
    github, _ = client(Response({"errors": [{"message": "Something went wrong"}]}))
    with pytest.raises(GitHubError, match="Check the token's access"):
        github.graphql("query", {})


REFUSED = "Resource not accessible by integration"
SAML = "Resource protected by organization SAML enforcement."


def test_403_is_a_refusal():
    github, _ = client(http_error(403, {"message": REFUSED}, {"x-accepted-github-permissions": "checks=read"}))
    with pytest.raises(GitHubRefused) as error:
        github.get("/x")
    assert (error.value.status, error.value.said) == (403, REFUSED)
    assert error.value.lacks_permission and not error.value.fine_grained
    assert "It needs the permission: checks=read" in str(error.value)


def test_403_for_another_reason_names_no_lack():
    github, _ = client(http_error(403, {"message": "Upgrade to GitHub Pro"}))
    with pytest.raises(GitHubRefused) as error:
        github.get("/x")
    assert not error.value.lacks_permission


@pytest.mark.parametrize(
    "answer",
    [
        http_error(403, {"message": "You have exceeded a secondary rate limit."}),
        http_error(403, {"message": "slow down"}, {"retry-after": "60"}),
        http_error(403, {}, {"x-ratelimit-remaining": "0"}),
        http_error(429, {}),
        http_error(401, {}),
        http_error(404, {}),
        http_error(500, {}),
        urllib.error.URLError("no route"),
    ],
    ids=["rate-limit-words", "retry-after", "limit-used-up", "429", "401", "404", "500", "url-error"],
)
def test_other_errors_are_no_refusal(answer):
    github, _ = client(answer)
    with pytest.raises(GitHubError) as error:
        github.get("/x")
    assert not isinstance(error.value, GitHubRefused)


def test_secondary_rate_limit_without_a_header():
    github, _ = client(http_error(403, {"message": "You have exceeded a secondary Rate Limit."}))
    with pytest.raises(GitHubError, match="slow down.*in a few minutes"):
        github.get("/x")


def graphql_error(*errors):
    github, _ = client(Response({"data": None, "errors": list(errors)}))
    with pytest.raises(GitHubError) as error:
        github.graphql("query", {})
    return error.value


def test_graphql_refusal():
    forbidden = {"type": "FORBIDDEN", "message": REFUSED}
    found = graphql_error(forbidden, forbidden)
    assert isinstance(found, GitHubRefused) and found.said == REFUSED
    assert found.status is None and found.lacks_permission
    assert str(found) == (
        f"GitHub could not answer the query: {REFUSED}; {REFUSED}. "
        "Check the token's access, or run the command again later."
    )
    assert not isinstance(graphql_error(forbidden, {"message": "timeout"}), GitHubRefused)


@pytest.mark.parametrize("messages", [(REFUSED, SAML), (SAML, REFUSED), (REFUSED, REFUSED, REFUSED, SAML)])
def test_graphql_refusal_for_mixed_reasons_names_no_lack(messages):
    found = graphql_error(*({"type": "FORBIDDEN", "message": message} for message in messages))
    assert isinstance(found, GitHubRefused)
    assert found.said == "; ".join(dict.fromkeys(messages))
    assert not found.lacks_permission


def test_graphql_refusal_with_two_lacks():
    other = "Resource not accessible by personal access token"
    found = graphql_error({"type": "FORBIDDEN", "message": REFUSED}, {"type": "FORBIDDEN", "message": other})
    assert found.said == f"{REFUSED}; {other}" and found.lacks_permission


def test_refusal_of_a_fine_grained_token_never_holds_it():
    token = "github_pat_secret123"
    for answer in (
        http_error(403, {"message": f"echo {token}"}),
        Response({"errors": [{"type": "FORBIDDEN", "message": f"echo {token}"}]}),
    ):
        github = GitHubClient(token, opener=FakeOpener(answer))
        with pytest.raises(GitHubRefused) as error:
            github.graphql("query", {})
        assert error.value.fine_grained and error.value.said == "echo [token]"
        assert token not in f"{error.value} {error.value!r} {error.value.said} {vars(error.value)}"


@pytest.mark.parametrize("message", ["API rate limit exceeded", "You have exceeded a secondary Rate Limit."])
def test_graphql_rate_limit_marked_forbidden_is_no_refusal(message):
    found = graphql_error({"type": "FORBIDDEN", "message": REFUSED}, {"type": "FORBIDDEN", "message": message})
    assert not isinstance(found, GitHubRefused)
    assert str(found) == (
        f"GitHub could not answer the query: {REFUSED}; {message}. "
        "Check the token's access, or run the command again later."
    )


@pytest.mark.parametrize("body", [b"", b"<html>"], ids=["empty", "not-json"])
def test_403_without_a_readable_reason(body):
    url = "https://api.github.com/x"
    github, _ = client(urllib.error.HTTPError(url, 403, "reason", Message(), io.BytesIO(body)))
    with pytest.raises(GitHubRefused) as error:
        github.get("/x")
    assert error.value.said == "" and not error.value.lacks_permission

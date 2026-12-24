# Release Story Validation Findings

**Status:** Research note recording how `evgraph release` was checked against real GitHub releases on 2026-12-23. Implementation: `reference/python/evgraph/src/evgraph/adapters/github_release.py` and the six release rules in `reference/python/evgraph-rules/`.

The results describe what GitHub showed on that day. They say nothing about the quality of any project named here, and projects have good reasons to work in different ways.

---

## 1. Known example: evgraph v0.1.3

The expected values were worked out from GitHub's records before the example test was written. The recorded answers are in `reference/python/evgraph/tests/fixtures/evgraph-v0.1.3.json`, reduced to the fields the adapter reads and without email addresses. Co-author logins are replaced by neutral ones.

- 9 changes: 8 pull requests and one commit without one (`93354c2`).
- No pull request has an approval from a second person. The project has one maintainer.
- v0.1.2 is not in the history of v0.1.3. Five commits have the same content under new ids.
- For all 8 pull requests, the four recorded checks had passed before the merge.
- On the released commit, 13 checks had passed and 1 was skipped when the release was published. Three more finished later and do not count: the job that published the release itself, and two Dependabot runs from the following days.

## 2. Unfamiliar projects

The command ran read-only on releases of projects that merge in different ways.

| Release | Compared with | Way of working | Changes |
| --- | --- | --- | --- |
| `pallets/flask` 3.1.3 | 3.1.2 | merge commits and direct commits | 17 |
| `changesets/changesets` `@changesets/cli@3.2.0` | `@changesets/cli@3.1.0` | squash merges, several packages in one repository | 9 |
| `encode/httpx` 0.29.0 | 0.28.1 | squash merges | 29 |
| `fastify/fastify` v5.12.10 | v5.12.9 | squash merges and backports opened by a bot | 15 |
| `jestjs/jest` v30.5.2 | v30.5.1 | squash merges, over a thousand checks on one commit | 8 |

Every finding was compared with GitHub's records by a separate script. The script shares no code with evgraph and reads different API endpoints (`/commits/{sha}/pulls`, `/pulls/{number}/reviews`, `/pulls/{number}/commits`). It did not open GitHub's web pages. It compared the outcome of each finding, not the numbers inside the text. For flask, changesets and jest every outcome agreed. For fastify and httpx, each difference was looked up by hand; section 3 lists the causes.

A second reviewer then ran the command on releases of `client_python`, `pytest`, `kind`, `kustomize`, `cosign`, `undici`, `opentelemetry-python`, `swr`, `prometheus`, `pre-commit`, `helm`, `poetry`, `requests`, `attrs`, `urllib3`, `vite`, `black`, `goreleaser`, `tox` and `scorecard`, again comparing with a separate script.

`BurntSushi/ripgrep`, `curl/curl` and `django-crispy-forms` were also run, to look for unusual cases, without comparing every finding.

## 3. What the trial changed or confirmed

- **Wrong, now fixed: updating a branch is not writing a change.** GitHub's "Update branch" button makes a merge commit in the name of the person who presses it. Reviewers often press it. The first version called them authors and reported that no second person had approved. GitHub does not show whether a merge commit also holds changes made by hand, so the result is now inconclusive and says why. Tests: `test_who_only_made_merge_commits_is_kept_apart`, `test_approver_who_only_merged_another_branch_into_it_inconclusive`.
- **Wrong, now fixed: jobs copied into a new attempt.** Re-running only some jobs makes GitHub copy the others into the new attempt with a new id and unchanged times. The first version took the copies for separate jobs. For `sigstore/cosign` v2.6.6 it said that two checks had not passed before a merge, although both had passed on their third attempt. It also counted too many passed checks. Test: `test_jobs_copied_into_a_later_attempt_are_one_run`.
- **Wrong, now fixed: replaced "pending" records.** Some services post a "pending" status and then the result as a separate record. The first version called the old record a check that had not finished, for example in `pre-commit/pre-commit` v4.7.0. The same happened with check runs that an app left "in progress" when it started a newer one, as in `goreleaser/goreleaser` v2.20.7. Tests: `test_a_pending_status_that_was_replaced_is_left_out`, `test_an_unfinished_run_that_was_replaced_is_not_mentioned`.
- **Wrong, now fixed: "no earlier release was found".** An earlier release can exist under another tag style, or be a pre-release. The report now says that it did not compare with one, and how to choose one.
- **Wording: push access.** Two httpx reviewers who approved have no push access today. The report now says "has no push access now", because GitHub does not show what access they had at the time (assumption `GHR-001`).
- **Confirmed: co-authors are authors.** In fastify, several approvals came from a person named in a `Co-authored-by` line of the same pull request. GitHub lists that person as an author, so the approval does not count as a second person's.
- **Confirmed: GitHub's answer about push access is the better source.** The public `author_association` field shows "contributor" for team members whose membership is private. The adapter uses `authorCanPushToRepository`, which does not have this gap.
- **Confirmed: missing check records are not missing checks.** GitHub removes check records after some time. Many older pull requests in httpx and all in flask show none. The report says that GitHub shows no check, and gives an inconclusive result.

## 4. Known limits

- A project that lands pull requests by pushing the commits by hand, as curl does, shows most changes as commits without a pull request, because GitHub does not link them.
- An unlinked co-author is not considered (`GHR-003`).
- Two jobs in one workflow run that share a name and run one after the other are read as a re-run.
- A failed workflow run and a separate later run that passed are two checks, so the first still counts as failed.
- A job that was cancelled or failed and then skipped in a later run still counts as not passed, although GitHub shows only the skipped run. A skip does not show that the check passed.
- A letter release such as `1.1.1a` sorts before `1.1.1`, because many projects mark early versions that way. `--since` overrides the choice.
- A failed check list names the first five checks and counts the rest. JSON output cites them all.
- A release with more than 1,000 commits, or a commit with more than 1,000 check suites, gives an error instead of a partial report.

## 5. Did EGS, RES or APS need to change?

No structural change. EGS gained one term, *change* (EGS §2), so that counts have one meaning.

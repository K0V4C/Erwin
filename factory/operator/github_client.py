"""Strictly read-only owner-local canonical GitHub client and read-only Git claim observer."""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

OID_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
_CLAIM_REF_RE = re.compile(r"^refs/heads/factory-claims/issue-(\d+)$")


class CanonicalReadError(RuntimeError):
    """Raised when canonical reads fail, exhaust budgets, paginate invalidly, or drift mid-read."""


@dataclass(frozen=True)
class CommentRecord:
    id: str
    database_id: int | None
    author: str
    body: str
    created_at: str


@dataclass(frozen=True)
class ReviewRecord:
    id: str
    author: str
    state: str
    body: str
    commit_id: str | None
    submitted_at: str


@dataclass(frozen=True)
class ReviewThreadComment:
    id: str
    database_id: int
    author: str
    body: str
    created_at: str


@dataclass(frozen=True)
class ReviewThreadRecord:
    id: str
    is_resolved: bool
    is_outdated: bool
    path: str
    line: int | None
    comments: tuple[ReviewThreadComment, ...]


@dataclass(frozen=True)
class CheckRecord:
    name: str
    kind: str  # "check_run" | "status_context"
    status: str
    conclusion: str | None
    head_sha: str
    completed_at: str | None = None


@dataclass(frozen=True)
class CommitAuthorRecord:
    sha: str
    author_login: str | None
    committer_login: str | None
    message: str = ""


@dataclass(frozen=True)
class IssueRecord:
    number: int
    title: str
    author: str | None
    state: str
    labels: tuple[str, ...]
    created_at: str
    is_pull_request: bool = False


@dataclass(frozen=True)
class PrBundle:
    number: int
    title: str
    body: str
    author: str | None
    state: str
    is_draft: bool
    is_cross_repository: bool
    head_repository_owner: str | None
    base_ref: str
    base_sha: str
    head_ref: str
    head_sha: str
    mergeable: str
    merge_state_status: str
    created_at: str
    labels: tuple[str, ...] = ()
    comments: tuple[CommentRecord, ...] = ()
    reviews: tuple[ReviewRecord, ...] = ()
    review_threads: tuple[ReviewThreadRecord, ...] = ()
    checks: tuple[CheckRecord, ...] = ()
    commits: tuple[CommitAuthorRecord, ...] = ()
    linked_issue_numbers: tuple[int, ...] = ()
    linked_issue_authors: dict[int, str | None] = field(default_factory=dict)
    changed_files: tuple[str, ...] = ()
    review_decision: str | None = None
    required_check_names: tuple[str, ...] = ()
    required_checks_status: str = "verified"  # "verified" | "unprotected" | "unverified_non_admin"
    merged: bool = False
    merge_commit_sha: str | None = None


class GitHubReadClient(Protocol):
    @property
    def requests_used(self) -> int: ...
    def reset_tick_budget(self) -> None: ...
    def get_authenticated_login(self) -> str: ...
    def list_open_prs(self) -> list[int]: ...
    def list_prs_for_commit(self, head_sha: str) -> list[int]: ...
    def get_pr_bundle(self, pr_number: int) -> PrBundle: ...
    def list_open_issues(self) -> list[IssueRecord]: ...
    def get_issue(self, issue_number: int) -> IssueRecord: ...


def read_remote_claims(
    repo_root: Path,
    *,
    remote: str = "origin",
    git_executable: str = "git",
    timeout_seconds: float = 30.0,
) -> dict[int, str]:
    """Strictly read-only claim lookup via git ls-remote (zero git fetch/push/FETCH_HEAD writes)."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        res = subprocess.run(
            [git_executable, "-C", str(Path(repo_root).resolve()), "ls-remote", "--refs", remote, "refs/heads/factory-claims/issue-*"],
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            timeout=timeout_seconds,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CanonicalReadError(f"git ls-remote failed: {exc}") from exc
    if res.returncode != 0:
        raise CanonicalReadError(f"Remote claim lookup failed: {res.stderr.strip() or res.returncode}")

    claims: dict[int, str] = {}
    for line in res.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != 2 or not OID_RE.fullmatch(parts[0]):
            raise CanonicalReadError(f"Malformed claim ls-remote line: {line!r}")
        m = _CLAIM_REF_RE.fullmatch(parts[1])
        if m:
            claims[int(m.group(1))] = parts[0]
    return claims


class SubprocessGitHubReadClient:
    """Strictly read-only, budget-bounded paginated gh CLI adapter (zero write methods)."""

    def __init__(
        self,
        repo: str,
        *,
        gh_executable: str = "gh",
        max_pages_per_query: int = 10,
        max_requests_per_pr: int = 30,
        max_requests_per_tick: int = 120,
        timeout_seconds: float = 30.0,
    ) -> None:
        if "/" not in repo:
            raise ValueError(f"Invalid repo slug: {repo!r}")
        self.repo = repo
        self.owner, self.name = repo.split("/", 1)
        self.gh_executable = gh_executable
        self.max_pages_per_query = max_pages_per_query
        self.max_requests_per_pr = max_requests_per_pr
        self.max_requests_per_tick = max_requests_per_tick
        self.timeout_seconds = timeout_seconds
        self._tick_requests = 0
        self._pr_requests: int | None = None

    @property
    def requests_used(self) -> int:
        return self._tick_requests

    def reset_tick_budget(self) -> None:
        self._tick_requests = 0
        self._pr_requests = None

    def _consume_request(self) -> None:
        if self._tick_requests >= self.max_requests_per_tick:
            raise CanonicalReadError(
                f"Exceeded max_requests_per_tick budget ({self.max_requests_per_tick})"
            )
        if self._pr_requests is not None and self._pr_requests >= self.max_requests_per_pr:
            raise CanonicalReadError(
                f"Exceeded max_requests_per_pr budget ({self.max_requests_per_pr})"
            )
        self._tick_requests += 1
        if self._pr_requests is not None:
            self._pr_requests += 1

    def _run_gh_read(self, args: list[str]) -> tuple[int, str, str]:
        self._consume_request()
        try:
            proc = subprocess.run(
                [self.gh_executable, *args],
                text=True,
                encoding="utf-8",
                capture_output=True,
                timeout=self.timeout_seconds,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CanonicalReadError(f"gh invocation failed: {exc}") from exc
        return (proc.returncode, proc.stdout, proc.stderr)

    def _run_gh_json(self, args: list[str]) -> Any:
        code, stdout, stderr = self._run_gh_read(args)
        if code != 0:
            raise CanonicalReadError(f"gh read command failed (exit {code})")
        try:
            return json.loads(stdout) if stdout.strip() else {}
        except ValueError as exc:
            raise CanonicalReadError("Malformed JSON from gh") from exc

    def _graphql(self, query: str, **variables: Any) -> dict[str, Any]:
        args = ["api", "graphql", "-f", f"query={query}"]
        for key, value in variables.items():
            if value is None:
                continue
            flag = "-F" if type(value) is int else "-f"
            args.extend([flag, f"{key}={value}"])
        data = self._run_gh_json(args)
        if not isinstance(data, dict) or data.get("errors"):
            err_count = len(data.get("errors") or []) if isinstance(data, dict) else 1
            raise CanonicalReadError(f"GraphQL read returned {err_count} error(s)")
        payload = data.get("data")
        if not isinstance(payload, dict):
            raise CanonicalReadError("Missing GraphQL data object")
        return payload

    def _paginate_graphql(self, query: str, extractor, **base_vars: Any) -> list[dict[str, Any]]:
        nodes: list[dict[str, Any]] = []
        seen_cursors: set[str] = set()
        cursor: str | None = None
        for _ in range(self.max_pages_per_query):
            data = self._graphql(query, c=cursor, **base_vars)
            conn = extractor(data)
            if not isinstance(conn, dict):
                raise CanonicalReadError("Missing connection object in paginated GraphQL response")
            page_nodes = conn.get("nodes")
            page_info = conn.get("pageInfo")
            if not isinstance(page_nodes, list) or not isinstance(page_info, dict):
                raise CanonicalReadError("Malformed pageInfo or nodes in GraphQL response")
            has_next = page_info.get("hasNextPage")
            if type(has_next) is not bool:
                raise CanonicalReadError(f"pageInfo.hasNextPage must be boolean, got {has_next!r}")
            for entry in page_nodes:
                if not isinstance(entry, dict):
                    raise CanonicalReadError(f"Non-object row in GraphQL nodes: {entry!r}")
                nodes.append(entry)
            if not has_next:
                return nodes
            next_cursor = page_info.get("endCursor")
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
                raise CanonicalReadError("Stalled or duplicate GraphQL pagination cursor")
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        raise CanonicalReadError(f"Exceeded max_pages_per_query ({self.max_pages_per_query})")

    def _paginate_rest_list(self, base_endpoint: str, *, extra_query: tuple[tuple[str, str], ...] = ()) -> list[dict[str, Any]]:
        """Bounded page-by-page REST list fetch (never unbounded --paginate)."""
        items: list[dict[str, Any]] = []
        for page in range(1, self.max_pages_per_query + 1):
            args = ["api", base_endpoint, "-X", "GET", "-F", "per_page=100", "-F", f"page={page}"]
            for k, v in extra_query:
                args.extend(["-f", f"{k}={v}"])
            payload = self._run_gh_json(args)
            if not isinstance(payload, list):
                raise CanonicalReadError(f"Expected JSON list from REST endpoint {base_endpoint}")
            for row in payload:
                if not isinstance(row, dict):
                    raise CanonicalReadError(f"Non-object row in REST list {base_endpoint}")
                items.append(row)
            if len(payload) < 100:
                return items
        raise CanonicalReadError(f"Exceeded max_pages_per_query ({self.max_pages_per_query}) on {base_endpoint}")

    def get_authenticated_login(self) -> str:
        data = self._run_gh_json(["api", "user"])
        login = data.get("login") if isinstance(data, dict) else None
        if not isinstance(login, str) or not login.strip():
            raise CanonicalReadError("Unable to verify authenticated GitHub login via 'gh api user'")
        return login.strip()

    def list_open_prs(self) -> list[int]:
        rows = self._paginate_rest_list(f"repos/{self.repo}/pulls", extra_query=(("state", "open"),))
        numbers: list[int] = []
        for item in rows:
            num = item.get("number")
            if type(num) is not int or num < 1:
                raise CanonicalReadError(f"Malformed PR number in pulls list: {num!r}")
            numbers.append(num)
        return numbers

    def list_prs_for_commit(self, head_sha: str) -> list[int]:
        rows = self._paginate_rest_list(f"repos/{self.repo}/commits/{head_sha}/pulls")
        numbers: list[int] = []
        for item in rows:
            num = item.get("number")
            if type(num) is not int or num < 1:
                raise CanonicalReadError(f"Malformed PR number in commit pulls list: {num!r}")
            if str(item.get("state") or "").lower() == "open":
                numbers.append(num)
        return numbers

    def list_open_issues(self) -> list[IssueRecord]:
        rows = self._paginate_rest_list(f"repos/{self.repo}/issues", extra_query=(("state", "open"),))
        return [self._parse_issue_row(item) for item in rows]

    def get_issue(self, issue_number: int) -> IssueRecord:
        item = self._run_gh_json(["api", f"repos/{self.repo}/issues/{issue_number}"])
        if not isinstance(item, dict) or item.get("number") != issue_number:
            raise CanonicalReadError(f"Malformed issue #{issue_number}")
        return self._parse_issue_row(item)

    def _parse_issue_row(self, item: dict[str, Any]) -> IssueRecord:
        num = item.get("number")
        if type(num) is not int or num < 1:
            raise CanonicalReadError("Malformed issue number")
        user = item.get("user") if isinstance(item.get("user"), dict) else {}
        raw_labels = item.get("labels")
        if raw_labels is not None and not isinstance(raw_labels, list):
            raise CanonicalReadError(f"Malformed labels on issue #{num}")
        labels = tuple(
            str(lbl["name"])
            for lbl in (raw_labels or [])
            if isinstance(lbl, dict) and isinstance(lbl.get("name"), str) and lbl["name"]
        )
        return IssueRecord(
            number=num,
            title=str(item.get("title") or ""),
            author=user.get("login") if isinstance(user.get("login"), str) else None,
            state=str(item.get("state") or "open").upper(),
            labels=labels,
            created_at=str(item.get("created_at") or ""),
            is_pull_request="pull_request" in item,
        )

    def _fetch_pr_meta(self, pr_number: int) -> dict[str, Any]:
        query = (
            "query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){"
            "pullRequest(number:$n){number title body state isDraft isCrossRepository "
            "baseRefName baseRefOid headRefName headRefOid mergeable mergeStateStatus "
            "reviewDecision createdAt merged mergeCommit{oid} author{login} "
            "headRepositoryOwner{login}}}}"
        )
        data = self._graphql(query, o=self.owner, r=self.name, n=pr_number)
        pr = data.get("repository", {}).get("pullRequest")
        if not isinstance(pr, dict) or not pr.get("headRefOid") or not pr.get("baseRefOid"):
            raise CanonicalReadError(f"Incomplete PR metadata for #{pr_number}")
        head_owner = (pr.get("headRepositoryOwner") or {}).get("login")
        if not isinstance(head_owner, str) or not head_owner.strip():
            raise CanonicalReadError(f"Missing headRepositoryOwner on PR #{pr_number}")
        return pr

    def _fetch_pr_labels(self, pr_number: int) -> tuple[str, ...]:
        labels_query = (
            "query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){"
            "pullRequest(number:$n){labels(first:100,after:$c){pageInfo{hasNextPage endCursor}nodes{name}}}}}"
        )
        raw_labels = self._paginate_graphql(
            labels_query,
            lambda d: d.get("repository", {}).get("pullRequest", {}).get("labels"),
            o=self.owner,
            r=self.name,
            n=pr_number,
        )
        names = [str(n["name"]) for n in raw_labels if isinstance(n.get("name"), str) and n["name"]]
        return tuple(sorted(set(names)))

    def _fetch_required_checks(self, base_ref: str) -> tuple[tuple[str, ...], str]:
        code, stdout, stderr = self._run_gh_read(
            ["api", f"repos/{self.repo}/branches/{base_ref}/protection/required_status_checks"]
        )
        if code != 0:
            err = (stderr or "") + (stdout or "")
            if "Branch not protected" in err or "Branch protection not enabled" in err:
                return ((), "unprotected")
            if "403" in err or "Must have admin rights" in err or "Resource not accessible" in err:
                return ((), "unverified_non_admin")
            raise CanonicalReadError(f"Required status checks inaccessible for {base_ref!r} (exit {code})")
        try:
            payload = json.loads(stdout) if stdout.strip() else {}
        except ValueError as exc:
            raise CanonicalReadError("Malformed JSON from required_status_checks") from exc
        names: list[str] = []
        if isinstance(payload, dict):
            for c in payload.get("contexts") or []:
                if isinstance(c, str) and c.strip():
                    names.append(c.strip())
            for ch in payload.get("checks") or []:
                if isinstance(ch, dict) and isinstance(ch.get("context"), str) and ch["context"].strip():
                    names.append(ch["context"].strip())
        return (tuple(sorted(set(names))), "verified")

    @staticmethod
    def _safety_snapshot(meta: dict[str, Any], labels: tuple[str, ...]) -> tuple[Any, ...]:
        return (
            meta.get("headRefOid"),
            meta.get("baseRefOid"),
            meta.get("baseRefName"),
            str(meta.get("state") or "").upper(),
            bool(meta.get("isDraft")),
            bool(meta.get("isCrossRepository")),
            (meta.get("headRepositoryOwner") or {}).get("login"),
            (meta.get("author") or {}).get("login"),
            meta.get("reviewDecision"),
            labels,
        )

    def get_pr_bundle(self, pr_number: int) -> PrBundle:
        self._pr_requests = 0
        try:
            meta_before = self._fetch_pr_meta(pr_number)
            labels_before = self._fetch_pr_labels(pr_number)
            head_sha = str(meta_before["headRefOid"])
            base_sha = str(meta_before["baseRefOid"])
            base_ref = str(meta_before.get("baseRefName") or "main")

            comments_query = (
                "query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){"
                "pullRequest(number:$n){comments(first:100,after:$c){pageInfo{hasNextPage endCursor}"
                "nodes{id databaseId body createdAt author{login}}}}}}"
            )
            raw_comments = self._paginate_graphql(
                comments_query,
                lambda d: d.get("repository", {}).get("pullRequest", {}).get("comments"),
                o=self.owner,
                r=self.name,
                n=pr_number,
            )
            comments = []
            for c in raw_comments:
                author = (c.get("author") or {}).get("login")
                if not isinstance(author, str) or not author:
                    raise CanonicalReadError(f"Missing author on PR #{pr_number} comment {c.get('id')}")
                comments.append(
                    CommentRecord(
                        id=str(c["id"]),
                        database_id=c.get("databaseId"),
                        author=author,
                        body=str(c.get("body") or ""),
                        created_at=str(c.get("createdAt") or ""),
                    )
                )

            reviews_query = (
                "query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){"
                "pullRequest(number:$n){reviews(first:100,after:$c){pageInfo{hasNextPage endCursor}"
                "nodes{id state body submittedAt commit{oid} author{login}}}}}}"
            )
            raw_reviews = self._paginate_graphql(
                reviews_query,
                lambda d: d.get("repository", {}).get("pullRequest", {}).get("reviews"),
                o=self.owner,
                r=self.name,
                n=pr_number,
            )
            reviews = []
            for r in raw_reviews:
                author = (r.get("author") or {}).get("login")
                if not isinstance(author, str) or not author:
                    raise CanonicalReadError(f"Missing author on PR #{pr_number} review {r.get('id')}")
                reviews.append(
                    ReviewRecord(
                        id=str(r["id"]),
                        author=author,
                        state=str(r.get("state") or ""),
                        body=str(r.get("body") or ""),
                        commit_id=(r.get("commit") or {}).get("oid"),
                        submitted_at=str(r.get("submittedAt") or ""),
                    )
                )

            threads_query = (
                "query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){"
                "pullRequest(number:$n){reviewThreads(first:100,after:$c){pageInfo{hasNextPage endCursor}"
                "nodes{id isResolved isOutdated path line comments(first:100){pageInfo{hasNextPage endCursor}"
                "nodes{id databaseId body createdAt author{login}}}}}}}}"
            )
            thread_comments_query = (
                "query($tid:ID!,$c:String){node(id:$tid){... on PullRequestReviewThread{"
                "comments(first:100,after:$c){pageInfo{hasNextPage endCursor}"
                "nodes{id databaseId body createdAt author{login}}}}}}"
            )
            raw_threads = self._paginate_graphql(
                threads_query,
                lambda d: d.get("repository", {}).get("pullRequest", {}).get("reviewThreads"),
                o=self.owner,
                r=self.name,
                n=pr_number,
            )
            review_threads: list[ReviewThreadRecord] = []
            for t in raw_threads:
                tid = str(t.get("id") or "")
                c_conn = t.get("comments") if isinstance(t.get("comments"), dict) else {}
                c_nodes = list(c_conn.get("nodes") or [])
                c_page = c_conn.get("pageInfo") if isinstance(c_conn.get("pageInfo"), dict) else {}
                c_has_next = c_page.get("hasNextPage")
                if c_has_next is not None and type(c_has_next) is not bool:
                    raise CanonicalReadError(f"Malformed thread comments hasNextPage on PR #{pr_number}")
                if c_has_next:
                    c_nodes = self._paginate_graphql(
                        thread_comments_query,
                        lambda d: d.get("node", {}).get("comments"),
                        tid=tid,
                    )
                parsed_tc: list[ReviewThreadComment] = []
                for tc in c_nodes:
                    if not isinstance(tc, dict):
                        raise CanonicalReadError(f"Non-object thread comment on PR #{pr_number}")
                    tc_author = (tc.get("author") or {}).get("login")
                    db_id = tc.get("databaseId")
                    if not isinstance(tc_author, str) or not tc_author or type(db_id) is not int:
                        raise CanonicalReadError(f"Missing author/databaseId on PR #{pr_number} thread {tid}")
                    parsed_tc.append(
                        ReviewThreadComment(
                            id=str(tc["id"]),
                            database_id=db_id,
                            author=tc_author,
                            body=str(tc.get("body") or ""),
                            created_at=str(tc.get("createdAt") or ""),
                        )
                    )
                review_threads.append(
                    ReviewThreadRecord(
                        id=tid,
                        is_resolved=bool(t.get("isResolved")),
                        is_outdated=bool(t.get("isOutdated")),
                        path=str(t.get("path") or ""),
                        line=t.get("line") if type(t.get("line")) is int else None,
                        comments=tuple(parsed_tc),
                    )
                )

            commits_query = (
                "query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){"
                "pullRequest(number:$n){commits(first:100,after:$c){pageInfo{hasNextPage endCursor}"
                "nodes{commit{oid message author{user{login}} committer{user{login}}}}}}}}"
            )
            raw_commits = self._paginate_graphql(
                commits_query,
                lambda d: d.get("repository", {}).get("pullRequest", {}).get("commits"),
                o=self.owner,
                r=self.name,
                n=pr_number,
            )
            if not raw_commits:
                raise CanonicalReadError(f"PR #{pr_number} returned empty commits list; failing closed")
            commits: list[CommitAuthorRecord] = []
            for entry in raw_commits:
                c_obj = entry.get("commit") if isinstance(entry.get("commit"), dict) else {}
                oid = c_obj.get("oid")
                if not isinstance(oid, str) or not oid:
                    raise CanonicalReadError(f"Malformed commit entry on PR #{pr_number}")
                a_user = (c_obj.get("author") or {}).get("user") or {}
                cm_user = (c_obj.get("committer") or {}).get("user") or {}
                commits.append(
                    CommitAuthorRecord(
                        sha=oid,
                        author_login=a_user.get("login") if isinstance(a_user.get("login"), str) else None,
                        committer_login=cm_user.get("login") if isinstance(cm_user.get("login"), str) else None,
                        message=str(c_obj.get("message") or ""),
                    )
                )

            closing_query = (
                "query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){"
                "pullRequest(number:$n){closingIssuesReferences(first:100,after:$c){"
                "pageInfo{hasNextPage endCursor}nodes{number author{login}}}}}}"
            )
            raw_closing = self._paginate_graphql(
                closing_query,
                lambda d: d.get("repository", {}).get("pullRequest", {}).get("closingIssuesReferences"),
                o=self.owner,
                r=self.name,
                n=pr_number,
            )
            linked_nums: list[int] = []
            linked_authors: dict[int, str | None] = {}
            for ref in raw_closing:
                num = ref.get("number")
                if type(num) is not int:
                    raise CanonicalReadError(f"Malformed closingIssuesReferences on PR #{pr_number}")
                linked_nums.append(num)
                linked_authors[num] = (ref.get("author") or {}).get("login")

            # statusCheckRollup may legitimately be null when no checks have run on the commit.
            checks_query = (
                "query($o:String!,$r:String!,$oid:GitObjectID!,$c:String){repository(owner:$o,name:$r){"
                "object(oid:$oid){... on Commit{oid statusCheckRollup{contexts(first:100,after:$c){"
                "pageInfo{hasNextPage endCursor}nodes{__typename ... on CheckRun{name status conclusion completedAt}"
                "... on StatusContext{context state createdAt}}}}}}}}"
            )

            def _extract_checks_conn(d: dict[str, Any]) -> dict[str, Any] | None:
                obj = d.get("repository", {}).get("object")
                if not isinstance(obj, dict) or obj.get("oid") != head_sha:
                    return None
                rollup = obj.get("statusCheckRollup")
                if rollup is None:
                    return {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}
                return rollup.get("contexts") if isinstance(rollup, dict) else None

            raw_checks = self._paginate_graphql(
                checks_query,
                _extract_checks_conn,
                o=self.owner,
                r=self.name,
                oid=head_sha,
            )
            checks = []
            for ch in raw_checks:
                if ch.get("__typename") == "StatusContext":
                    checks.append(
                        CheckRecord(
                            name=str(ch.get("context") or ""),
                            kind="status_context",
                            status="COMPLETED",
                            conclusion=str(ch.get("state") or "").upper(),
                            head_sha=head_sha,
                            completed_at=ch.get("createdAt"),
                        )
                    )
                else:
                    checks.append(
                        CheckRecord(
                            name=str(ch.get("name") or ""),
                            kind="check_run",
                            status=str(ch.get("status") or "").upper(),
                            conclusion=(str(ch["conclusion"]).upper() if ch.get("conclusion") else None),
                            head_sha=head_sha,
                            completed_at=ch.get("completedAt"),
                        )
                    )

            files_query = (
                "query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){"
                "pullRequest(number:$n){files(first:100,after:$c){pageInfo{hasNextPage endCursor}nodes{path}}}}}"
            )
            raw_files = self._paginate_graphql(
                files_query,
                lambda d: d.get("repository", {}).get("pullRequest", {}).get("files"),
                o=self.owner,
                r=self.name,
                n=pr_number,
            )
            changed_files = tuple(
                str(f["path"]) for f in raw_files if isinstance(f.get("path"), str) and f["path"]
            )

            required_check_names, required_checks_status = self._fetch_required_checks(base_ref)

            # Re-read metadata + labels to verify zero drift across ALL safety-relevant fields!
            meta_after = self._fetch_pr_meta(pr_number)
            labels_after = self._fetch_pr_labels(pr_number)
            if self._safety_snapshot(meta_before, labels_before) != self._safety_snapshot(meta_after, labels_after):
                raise CanonicalReadError(f"PR #{pr_number} safety-relevant metadata drifted mid-read")

            raw_decision = meta_before.get("reviewDecision")
            return PrBundle(
                number=pr_number,
                title=str(meta_before.get("title") or ""),
                body=str(meta_before.get("body") or ""),
                author=(meta_before.get("author") or {}).get("login"),
                state=str(meta_before.get("state") or "OPEN").upper(),
                is_draft=bool(meta_before.get("isDraft")),
                is_cross_repository=bool(meta_before.get("isCrossRepository")),
                head_repository_owner=(meta_before.get("headRepositoryOwner") or {}).get("login"),
                base_ref=base_ref,
                base_sha=base_sha,
                head_ref=str(meta_before.get("headRefName") or ""),
                head_sha=head_sha,
                mergeable=str(meta_before.get("mergeable") or "UNKNOWN"),
                merge_state_status=str(meta_before.get("mergeStateStatus") or "UNKNOWN"),
                created_at=str(meta_before.get("createdAt") or ""),
                labels=labels_before,
                comments=tuple(comments),
                reviews=tuple(reviews),
                review_threads=tuple(review_threads),
                checks=tuple(checks),
                commits=tuple(commits),
                linked_issue_numbers=tuple(linked_nums),
                linked_issue_authors=linked_authors,
                changed_files=changed_files,
                review_decision=str(raw_decision) if isinstance(raw_decision, str) and raw_decision else None,
                required_check_names=required_check_names,
                required_checks_status=required_checks_status,
                merged=bool(meta_before.get("merged")),
                merge_commit_sha=(meta_before.get("mergeCommit") or {}).get("oid"),
            )
        finally:
            self._pr_requests = None

"""Owner-side canonical GitHub client protocol, dataclasses, shadow wrapper, and gh adapter."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from typing import Any, Protocol


class CanonicalReadError(RuntimeError):
    """Raised when canonical GitHub reads fail, paginate incompletely, or drift mid-read."""


class WriteBlockedError(PermissionError):
    """Raised when any write method is invoked in disabled or shadow mode."""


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
    state: str  # APPROVED | CHANGES_REQUESTED | COMMENTED | DISMISSED | PENDING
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
    status: str  # COMPLETED | IN_PROGRESS | QUEUED | etc.
    conclusion: str | None  # SUCCESS | FAILURE | NEUTRAL | SKIPPED | CANCELLED | TIMED_OUT | None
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
    required_checks_inaccessible: bool = False
    merged: bool = False
    merge_commit_sha: str | None = None


class GitHubClient(Protocol):
    def get_authenticated_login(self) -> str: ...
    def list_open_prs(self) -> list[int]: ...
    def list_prs_for_commit(self, head_sha: str) -> list[int]: ...
    def get_pr_bundle(self, pr_number: int) -> PrBundle: ...
    def list_open_issues(self) -> list[IssueRecord]: ...
    def get_issue(self, issue_number: int) -> IssueRecord: ...
    def post_pr_comment(self, pr_number: int, body: str) -> dict[str, Any]: ...
    def reply_review_thread(self, pr_number: int, root_comment_database_id: int, body: str) -> dict[str, Any]: ...
    def submit_pr_review(self, pr_number: int, head_sha: str, event: str, body: str) -> dict[str, Any]: ...
    def add_labels(self, number: int, labels: list[str]) -> dict[str, Any]: ...
    def remove_label(self, number: int, label: str) -> dict[str, Any]: ...
    def merge_pr(self, pr_number: int, head_sha: str, method: str = "merge") -> dict[str, Any]: ...
    def close_issue(self, issue_number: int) -> dict[str, Any]: ...


class ShadowGitHubClient:
    """Read-only wrapper that delegates reads and blocks every write with WriteBlockedError."""

    def __init__(
        self,
        read_client: GitHubClient,
        audit_sink: list[dict[str, Any]] | None = None,
    ) -> None:
        self._read_client = read_client
        self.audit_sink: list[dict[str, Any]] = audit_sink if audit_sink is not None else []
        self.blocked_writes: list[dict[str, Any]] = []

    def get_authenticated_login(self) -> str:
        return self._read_client.get_authenticated_login()

    def list_open_prs(self) -> list[int]:
        return self._read_client.list_open_prs()

    def list_prs_for_commit(self, head_sha: str) -> list[int]:
        return self._read_client.list_prs_for_commit(head_sha)

    def get_pr_bundle(self, pr_number: int) -> PrBundle:
        return self._read_client.get_pr_bundle(pr_number)

    def list_open_issues(self) -> list[IssueRecord]:
        return self._read_client.list_open_issues()

    def get_issue(self, issue_number: int) -> IssueRecord:
        return self._read_client.get_issue(issue_number)

    def _block(self, method: str, payload: dict[str, Any]) -> None:
        entry = {"blocked_method": method, "payload": payload}
        self.blocked_writes.append(entry)
        self.audit_sink.append(entry)
        raise WriteBlockedError(f"Write method {method!r} is blocked in read-only shadow/disabled mode.")

    def post_pr_comment(self, pr_number: int, body: str) -> dict[str, Any]:
        self._block("post_pr_comment", {"pr_number": pr_number, "body_len": len(body)})
        return {}

    def reply_review_thread(self, pr_number: int, root_comment_database_id: int, body: str) -> dict[str, Any]:
        self._block(
            "reply_review_thread",
            {"pr_number": pr_number, "root_comment_database_id": root_comment_database_id},
        )
        return {}

    def submit_pr_review(self, pr_number: int, head_sha: str, event: str, body: str) -> dict[str, Any]:
        self._block("submit_pr_review", {"pr_number": pr_number, "head_sha": head_sha, "event": event})
        return {}

    def add_labels(self, number: int, labels: list[str]) -> dict[str, Any]:
        self._block("add_labels", {"number": number, "labels": list(labels)})
        return {}

    def remove_label(self, number: int, label: str) -> dict[str, Any]:
        self._block("remove_label", {"number": number, "label": label})
        return {}

    def merge_pr(self, pr_number: int, head_sha: str, method: str = "merge") -> dict[str, Any]:
        self._block("merge_pr", {"pr_number": pr_number, "head_sha": head_sha, "method": method})
        return {}

    def close_issue(self, issue_number: int) -> dict[str, Any]:
        self._block("close_issue", {"issue_number": issue_number})
        return {}


class SubprocessGitHubClient:
    """Fail-closed paginated gh CLI adapter for owner-local canonical reads/writes."""

    def __init__(
        self,
        repo: str,
        *,
        gh_executable: str = "gh",
        max_pages: int = 25,
        timeout_seconds: float = 30.0,
    ) -> None:
        if "/" not in repo:
            raise ValueError(f"Invalid repo slug: {repo!r}")
        self.repo = repo
        self.owner, self.name = repo.split("/", 1)
        self.gh_executable = gh_executable
        self.max_pages = max_pages
        self.timeout_seconds = timeout_seconds

    def _run_gh(self, args: list[str]) -> Any:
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
        if proc.returncode != 0:
            raise CanonicalReadError(proc.stderr.strip() or f"gh exited {proc.returncode}")
        try:
            return json.loads(proc.stdout) if proc.stdout.strip() else {}
        except ValueError as exc:
            raise CanonicalReadError("Malformed JSON from gh") from exc

    def _graphql(self, query: str, **variables: Any) -> dict[str, Any]:
        args = ["api", "graphql", "-f", f"query={query}"]
        for key, value in variables.items():
            if value is None:
                continue
            flag = "-F" if type(value) is int else "-f"
            args.extend([flag, f"{key}={value}"])
        data = self._run_gh(args)
        if not isinstance(data, dict) or data.get("errors"):
            raise CanonicalReadError(f"GraphQL error: {data.get('errors') if isinstance(data, dict) else data}")
        payload = data.get("data")
        if not isinstance(payload, dict):
            raise CanonicalReadError("Missing GraphQL data object")
        return payload

    def _paginate_graphql(
        self,
        query: str,
        extractor,
        **base_vars: Any,
    ) -> list[dict[str, Any]]:
        nodes: list[dict[str, Any]] = []
        seen_cursors: set[str] = set()
        cursor: str | None = None
        for _ in range(self.max_pages):
            data = self._graphql(query, c=cursor, **base_vars)
            conn = extractor(data)
            if not isinstance(conn, dict):
                raise CanonicalReadError("Missing connection object in paginated GraphQL response")
            page_nodes = conn.get("nodes")
            page_info = conn.get("pageInfo")
            if not isinstance(page_nodes, list) or not isinstance(page_info, dict):
                raise CanonicalReadError("Malformed pageInfo or nodes in GraphQL response")
            nodes.extend(n for n in page_nodes if isinstance(n, dict))
            if not page_info.get("hasNextPage"):
                return nodes
            next_cursor = page_info.get("endCursor")
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
                raise CanonicalReadError("Stalled or duplicate GraphQL pagination cursor")
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        raise CanonicalReadError(f"Exceeded pagination page cap ({self.max_pages})")

    def get_authenticated_login(self) -> str:
        data = self._run_gh(["api", "user"])
        login = data.get("login") if isinstance(data, dict) else None
        if not isinstance(login, str) or not login.strip():
            raise CanonicalReadError("Unable to verify authenticated GitHub login via 'gh api user'")
        return login.strip()

    def list_open_prs(self) -> list[int]:
        pages = self._run_gh(
            ["api", "--paginate", "--slurp", f"repos/{self.repo}/pulls?state=open&per_page=100"]
        )
        if not isinstance(pages, list):
            raise CanonicalReadError("Unexpected REST pulls response")
        numbers: list[int] = []
        for page in pages:
            if not isinstance(page, list):
                raise CanonicalReadError("Unexpected REST pulls page")
            for item in page:
                if isinstance(item, dict) and type(item.get("number")) is int:
                    numbers.append(item["number"])
        return numbers

    def list_prs_for_commit(self, head_sha: str) -> list[int]:
        pages = self._run_gh(
            ["api", "--paginate", "--slurp", f"repos/{self.repo}/commits/{head_sha}/pulls?per_page=100"]
        )
        if not isinstance(pages, list):
            raise CanonicalReadError("Unexpected REST commit pulls response")
        numbers: list[int] = []
        for page in pages:
            if not isinstance(page, list):
                raise CanonicalReadError("Unexpected REST commit pulls page")
            for item in page:
                if isinstance(item, dict) and type(item.get("number")) is int and item.get("state") == "open":
                    numbers.append(item["number"])
        return numbers

    def list_open_issues(self) -> list[IssueRecord]:
        pages = self._run_gh(
            ["api", "--paginate", "--slurp", f"repos/{self.repo}/issues?state=open&per_page=100"]
        )
        if not isinstance(pages, list):
            raise CanonicalReadError("Unexpected REST issues response")
        issues: list[IssueRecord] = []
        for page in pages:
            if not isinstance(page, list):
                raise CanonicalReadError("Unexpected REST issues page")
            for item in page:
                if not isinstance(item, dict) or type(item.get("number")) is not int:
                    raise CanonicalReadError("Malformed issue entry")
                user = item.get("user") if isinstance(item.get("user"), dict) else {}
                labels = tuple(
                    str(lbl["name"])
                    for lbl in (item.get("labels") or [])
                    if isinstance(lbl, dict) and lbl.get("name")
                )
                issues.append(
                    IssueRecord(
                        number=item["number"],
                        title=str(item.get("title") or ""),
                        author=user.get("login") if isinstance(user.get("login"), str) else None,
                        state=str(item.get("state") or "open").upper(),
                        labels=labels,
                        created_at=str(item.get("created_at") or ""),
                        is_pull_request="pull_request" in item,
                    )
                )
        return issues

    def get_issue(self, issue_number: int) -> IssueRecord:
        item = self._run_gh(["api", f"repos/{self.repo}/issues/{issue_number}"])
        if not isinstance(item, dict) or item.get("number") != issue_number:
            raise CanonicalReadError(f"Malformed issue #{issue_number}")
        user = item.get("user") if isinstance(item.get("user"), dict) else {}
        labels = tuple(
            str(lbl["name"])
            for lbl in (item.get("labels") or [])
            if isinstance(lbl, dict) and lbl.get("name")
        )
        return IssueRecord(
            number=issue_number,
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
            "headRepositoryOwner{login} labels(first:50){nodes{name}}}}}"
        )
        data = self._graphql(query, o=self.owner, r=self.name, n=pr_number)
        pr = data.get("repository", {}).get("pullRequest")
        if not isinstance(pr, dict) or not pr.get("headRefOid") or not pr.get("baseRefOid"):
            raise CanonicalReadError(f"Incomplete PR metadata for #{pr_number}")
        return pr

    def _fetch_required_checks(self, base_ref: str) -> tuple[str, ...]:
        proc = subprocess.run(
            [
                self.gh_executable,
                "api",
                f"repos/{self.repo}/branches/{base_ref}/protection/required_status_checks",
            ],
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=self.timeout_seconds,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or "") + (proc.stdout or "")
            # Only explicit "Branch not protected" 404 means no classic required checks; inaccessible/403/5xx fails closed!
            if "Branch not protected" in err or "Branch protection not enabled" in err:
                return ()
            raise CanonicalReadError(f"Required status checks inaccessible for {base_ref!r}: {err.strip()}")
        try:
            payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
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
        return tuple(sorted(set(names)))

    def get_pr_bundle(self, pr_number: int) -> PrBundle:
        meta_before = self._fetch_pr_meta(pr_number)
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
            if c_page.get("hasNextPage"):
                extra = self._paginate_graphql(
                    thread_comments_query,
                    lambda d: d.get("node", {}).get("comments"),
                    tid=tid,
                )
                c_nodes = extra
            parsed_tc: list[ReviewThreadComment] = []
            for tc in c_nodes:
                if not isinstance(tc, dict):
                    continue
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

        checks_query = (
            "query($o:String!,$r:String!,$oid:GitObjectID!,$c:String){repository(owner:$o,name:$r){"
            "object(oid:$oid){... on Commit{oid statusCheckRollup{contexts(first:100,after:$c){"
            "pageInfo{hasNextPage endCursor}nodes{__typename ... on CheckRun{name status conclusion completedAt}"
            "... on StatusContext{context state createdAt}}}}}}}}"
        )
        raw_checks = self._paginate_graphql(
            checks_query,
            lambda d: (
                d.get("repository", {})
                .get("object", {})
                .get("statusCheckRollup", {})
                .get("contexts")
                if d.get("repository", {}).get("object", {}).get("oid") == head_sha
                else None
            ),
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
            str(f["path"]) for f in raw_files if isinstance(f, dict) and isinstance(f.get("path"), str) and f["path"]
        )

        required_check_names = self._fetch_required_checks(base_ref)

        # Re-read metadata to verify zero head/base SHA drift during pagination.
        meta_after = self._fetch_pr_meta(pr_number)
        if meta_after.get("headRefOid") != head_sha or meta_after.get("baseRefOid") != base_sha:
            raise CanonicalReadError(f"PR #{pr_number} head or base SHA drifted mid-read")

        labels = tuple(
            str(n["name"])
            for n in (meta_before.get("labels", {}).get("nodes") or [])
            if isinstance(n, dict) and n.get("name")
        )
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
            labels=labels,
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
            merged=bool(meta_before.get("merged")),
            merge_commit_sha=(meta_before.get("mergeCommit") or {}).get("oid"),
        )

    def post_pr_comment(self, pr_number: int, body: str) -> dict[str, Any]:
        return self._run_gh(
            ["api", f"repos/{self.repo}/issues/{pr_number}/comments", "-X", "POST", "-f", f"body={body}"]
        )

    def reply_review_thread(self, pr_number: int, root_comment_database_id: int, body: str) -> dict[str, Any]:
        return self._run_gh(
            [
                "api",
                f"repos/{self.repo}/pulls/{pr_number}/comments/{root_comment_database_id}/replies",
                "-X",
                "POST",
                "-f",
                f"body={body}",
            ]
        )

    def submit_pr_review(self, pr_number: int, head_sha: str, event: str, body: str) -> dict[str, Any]:
        return self._run_gh(
            [
                "api",
                f"repos/{self.repo}/pulls/{pr_number}/reviews",
                "-X",
                "POST",
                "-f",
                f"commit_id={head_sha}",
                "-f",
                f"event={event}",
                "-f",
                f"body={body}",
            ]
        )

    def add_labels(self, number: int, labels: list[str]) -> dict[str, Any]:
        args = ["api", f"repos/{self.repo}/issues/{number}/labels", "-X", "POST"]
        for lbl in labels:
            args.extend(["-f", f"labels[]={lbl}"])
        return self._run_gh(args)

    def remove_label(self, number: int, label: str) -> dict[str, Any]:
        return self._run_gh(
            ["api", f"repos/{self.repo}/issues/{number}/labels/{label}", "-X", "DELETE"]
        )

    def merge_pr(self, pr_number: int, head_sha: str, method: str = "merge") -> dict[str, Any]:
        return self._run_gh(
            [
                "api",
                f"repos/{self.repo}/pulls/{pr_number}/merge",
                "-X",
                "PUT",
                "-f",
                f"sha={head_sha}",
                "-f",
                f"merge_method={method}",
            ]
        )

    def close_issue(self, issue_number: int) -> dict[str, Any]:
        return self._run_gh(
            ["api", f"repos/{self.repo}/issues/{issue_number}", "-X", "PATCH", "-f", "state=closed"]
        )

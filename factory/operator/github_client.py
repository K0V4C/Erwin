"""Strictly read-only owner-local canonical GitHub client and read-only Git claim observer."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from factory.operator.config import load_config
from issue_claim import endpoint as claim_endpoint

OID_RE = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
_CLAIM_REF_RE = re.compile(r"^refs/heads/factory-claims/issue-(\d+)$")


def _nested_get(obj: Any, *keys: str) -> Any:
    """Safely traverse nested dicts, returning None if any intermediate value is not a dict."""
    cur = obj
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


class CanonicalReadError(RuntimeError):
    """Raised when canonical reads fail, exhaust budgets, paginate invalidly, or drift mid-read."""


class TickBudgetExhaustedError(CanonicalReadError):
    """Raised specifically when max_requests_per_tick is reached so sweeps can checkpoint completed progress."""


class PrBudgetExceededError(CanonicalReadError):
    """A single PR exceeded its fixed read allowance, not a transient transport failure."""


class _ReadAccessDenied(CanonicalReadError):
    """An authenticated read could not establish visibility of a resource."""


def _rate_limited(message: str) -> bool:
    return any(token in message for token in (
        "rate limit", "secondary rate", "abuse detection", "retry-after", "too many requests", "http 429",
    ))


def _inline_database_id(value: Any) -> int | None:
    if value is None:
        return None
    # GraphQL BigInt may be serialized as a decimal string, beyond the legacy Int range.
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,19}", value):
        value = int(value)
    if type(value) is not int or value <= 0:
        raise CanonicalReadError("Invalid review comment database ID")
    return value


def _feedback_time(row: dict[str, Any], key: str) -> str:
    """Normalize GitHub DateTime values before comparing reply and edit order."""
    value = row.get(key)
    if key in row and value is None and key in ("lastEditedAt", "submittedAt"):
        return ""
    if isinstance(value, str):
        try:
            stamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
            if stamp.tzinfo is not None:
                return stamp.astimezone(dt.timezone.utc).isoformat(timespec="microseconds")
        except (ValueError, OverflowError):
            pass
    raise CanonicalReadError(f"Missing or malformed feedback {key}")


@dataclass(frozen=True)
class CommentRecord:
    id: str
    database_id: int | None
    author: str | None
    body: str
    created_at: str
    last_edited_at: str | None = None


@dataclass(frozen=True)
class ReviewRecord:
    id: str
    author: str | None
    state: str
    body: str
    commit_id: str | None
    submitted_at: str
    last_edited_at: str | None = None


@dataclass(frozen=True)
class ReviewThreadComment:
    id: str
    database_id: int | None
    author: str | None
    body: str
    created_at: str
    last_edited_at: str | None = None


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
    linked_issue_refs: tuple[tuple[str, int, str | None], ...] = ()
    changed_files: tuple[str, ...] = ()
    review_decision: str | None = None
    required_check_names: tuple[str, ...] = ()
    required_checks_status: str = "verified"  # verified, unprotected, unverified_non_admin, unverified_rules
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
    repo: str | None = None,
) -> dict[int, str]:
    """Strictly read-only claim lookup via git ls-remote (zero git fetch/push/FETCH_HEAD writes)."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if remote != "origin":
        raise CanonicalReadError("Factory claims must use the validated origin push endpoint")
    try:
        # The writer's endpoint check reads local Git configuration only.
        url = claim_endpoint(repo_root, {"repo": repo} if repo else load_config(repo_root))
        res = subprocess.run(
            [git_executable, "-C", str(Path(repo_root).resolve()), "ls-remote", "--refs", url, "refs/heads/factory-claims/issue-*"],
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            timeout=timeout_seconds,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired, SystemExit, KeyError, ValueError) as exc:
        raise CanonicalReadError("Cannot validate or read the factory claim endpoint") from exc
    if res.returncode != 0:
        raise CanonicalReadError(f"Remote claim lookup failed (exit {res.returncode})")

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
            raise TickBudgetExhaustedError(
                f"Exceeded max_requests_per_tick budget ({self.max_requests_per_tick})"
            )
        if self._pr_requests is not None and self._pr_requests >= self.max_requests_per_pr:
            raise PrBudgetExceededError(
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
            message = f"{stderr}\n{stdout}".lower()
            if not _rate_limited(message) and ("http 403" in message or "http 404" in message):
                raise _ReadAccessDenied(f"gh read access denied (exit {code})")
            raise CanonicalReadError(f"gh read command failed (exit {code})")
        try:
            return json.loads(stdout) if stdout.strip() else {}
        except ValueError as exc:
            raise CanonicalReadError("Malformed JSON from gh") from exc

    def _graphql(self, query: str, **variables: Any) -> dict[str, Any]:
        if not query.lstrip().startswith("query"):
            raise CanonicalReadError("Read-only client refuses non-query GraphQL document")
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

    def _paginate_graphql(
        self,
        query: str,
        extractor,
        *,
        initial_cursor: str | None = None,
        **base_vars: Any,
    ) -> list[dict[str, Any]]:
        nodes: list[dict[str, Any]] = []
        seen_cursors: set[str] = set()
        cursor: str | None = initial_cursor
        if cursor is not None:
            seen_cursors.add(cursor)
        # A continuation cursor means the parent query already fetched page one.
        for _ in range(1 if initial_cursor is not None else 0, self.max_pages_per_query):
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
        raise PrBudgetExceededError(f"Exceeded max_pages_per_query ({self.max_pages_per_query})")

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
        error = PrBudgetExceededError if self._pr_requests is not None else CanonicalReadError
        raise error(f"Exceeded max_pages_per_query ({self.max_pages_per_query}) on {base_endpoint}")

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
            raw_state = item.get("state")
            if not isinstance(raw_state, str) or raw_state.strip().lower() not in {"open", "closed"}:
                raise CanonicalReadError(f"Missing or invalid state on commit PR #{num}: {raw_state!r}")
            if raw_state.strip().lower() == "open":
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
        raw_state = item.get("state")
        if not isinstance(raw_state, str) or raw_state.strip().lower() not in {"open", "closed"}:
            raise CanonicalReadError(f"Missing or invalid state on issue #{num}: {raw_state!r}")
        raw_labels = item.get("labels")
        if not isinstance(raw_labels, list):
            raise CanonicalReadError(f"Missing or malformed labels list on issue #{num}")
        parsed_labels: list[str] = []
        for lbl in raw_labels:
            if not isinstance(lbl, dict) or not isinstance(lbl.get("name"), str) or not lbl["name"].strip():
                raise CanonicalReadError(f"Malformed label entry on issue #{num}: {lbl!r}")
            parsed_labels.append(lbl["name"].strip())
        user = item.get("user") if isinstance(item.get("user"), dict) else {}
        return IssueRecord(
            number=num,
            title=str(item.get("title") or ""),
            author=user.get("login") if isinstance(user.get("login"), str) else None,
            state=raw_state.strip().upper(),
            labels=tuple(parsed_labels),
            created_at=str(item.get("created_at") or ""),
            is_pull_request="pull_request" in item,
        )

    @staticmethod
    def _optional_login(obj: Any, *, field_name: str, pr_number: int) -> str | None:
        if obj is None:
            return None
        if not isinstance(obj, dict):
            raise CanonicalReadError(f"Malformed {field_name} object on PR #{pr_number}")
        login = obj.get("login")
        if login is None:
            return None
        if not isinstance(login, str):
            raise CanonicalReadError(f"Malformed {field_name}.login on PR #{pr_number}")
        return login.strip() or None

    def _fetch_pr_meta_and_labels(self, pr_number: int) -> tuple[dict[str, Any], tuple[str, ...]]:
        query = (
            "query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){"
            "pullRequest(number:$n){number title body state isDraft isCrossRepository "
            "baseRefName baseRefOid headRefName headRefOid mergeable mergeStateStatus "
            "reviewDecision createdAt merged mergeCommit{oid} author{login} "
            "headRepositoryOwner{login} "
            "labels(first:100){pageInfo{hasNextPage endCursor}nodes{name}}}}}"
        )
        data = self._graphql(query, o=self.owner, r=self.name, n=pr_number)
        pr = _nested_get(data, "repository", "pullRequest")
        if (
            not isinstance(pr, dict)
            or type(pr.get("number")) is not int
            or pr["number"] != pr_number
            or pr.get("state") not in ("OPEN", "CLOSED", "MERGED")
            or not isinstance(pr.get("baseRefName"), str)
            or not pr["baseRefName"].strip()
            or "headRepositoryOwner" not in pr
            or "author" not in pr
            or "reviewDecision" not in pr
            or not isinstance(pr.get("body"), str)
            or not isinstance(pr.get("headRefOid"), str)
            or not pr["headRefOid"].strip()
            or not isinstance(pr.get("baseRefOid"), str)
            or not pr["baseRefOid"].strip()
        ):
            raise CanonicalReadError(f"Incomplete PR metadata for #{pr_number}")
        for flag in ("isDraft", "isCrossRepository", "merged"):
            if type(pr.get(flag)) is not bool:
                raise CanonicalReadError(f"Missing or non-boolean {flag} on PR #{pr_number}")
        # Explicit null means a deleted owner/author (isolated hold), not a partial response.
        for key in ("headRepositoryOwner", "author"):
            if pr[key] is not None and not self._optional_login(pr[key], field_name=key, pr_number=pr_number):
                raise CanonicalReadError(f"Incomplete PR metadata for #{pr_number}: {key}.login")

        labels_conn = pr.get("labels")
        if not isinstance(labels_conn, dict):
            raise CanonicalReadError(f"Missing labels connection on PR #{pr_number}")
        first_nodes = labels_conn.get("nodes")
        page_info = labels_conn.get("pageInfo")
        if not isinstance(first_nodes, list) or not isinstance(page_info, dict):
            raise CanonicalReadError(f"Malformed labels pageInfo/nodes on PR #{pr_number}")
        has_next = page_info.get("hasNextPage")
        if type(has_next) is not bool:
            raise CanonicalReadError(f"Malformed labels hasNextPage on PR #{pr_number}")
        raw_labels: list[dict[str, Any]] = []
        for entry in first_nodes:
            if not isinstance(entry, dict):
                raise CanonicalReadError(f"Non-object label node on PR #{pr_number}")
            raw_labels.append(entry)
        if has_next:
            next_cursor = page_info.get("endCursor")
            if not isinstance(next_cursor, str) or not next_cursor:
                raise CanonicalReadError(f"Missing labels endCursor on PR #{pr_number}")
            labels_query = (
                "query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){"
                "pullRequest(number:$n){labels(first:100,after:$c){pageInfo{hasNextPage endCursor}nodes{name}}}}}"
            )
            raw_labels.extend(
                self._paginate_graphql(
                    labels_query,
                    lambda d: _nested_get(d, "repository", "pullRequest", "labels"),
                    initial_cursor=next_cursor,
                    o=self.owner,
                    r=self.name,
                    n=pr_number,
                )
            )
        names: list[str] = []
        for n in raw_labels:
            lbl_name = n.get("name")
            if not isinstance(lbl_name, str) or not lbl_name.strip():
                raise CanonicalReadError(f"Malformed or nameless label node on PR #{pr_number}: {n!r}")
            names.append(lbl_name.strip())
        return (pr, tuple(sorted(set(names))))

    def _fetch_required_checks(self, base_ref: str) -> tuple[tuple[str, ...], str]:
        classic, status = self._fetch_classic_checks(base_ref)
        if status not in ("verified", "unprotected"):
            return classic, status

        # Active branch rules include applicable repository and organization rulesets.
        encoded_ref = urllib.parse.quote(base_ref, safe="")
        try:
            rules = self._paginate_rest_list(f"repos/{self.repo}/rules/branches/{encoded_ref}")
        except _ReadAccessDenied:
            return classic, "unverified_rules"
        names = set(classic)
        for rule in rules:
            kind = rule.get("type")
            if not isinstance(kind, str) or not kind:
                raise CanonicalReadError("Missing branch rule type")
            if kind == "workflows":
                status = "unverified_rules"
            if kind != "required_status_checks":
                continue
            checks = _nested_get(rule, "parameters", "required_status_checks")
            if not isinstance(checks, list) or not checks:
                raise CanonicalReadError("Malformed required status checks in branch rules")
            for check in checks:
                context = _nested_get(check, "context")
                if not isinstance(context, str) or not context.strip():
                    raise CanonicalReadError("Missing required check context in branch rules")
                names.add(context.strip())
                # A matching name alone does not prove the required GitHub App ran it.
                if check.get("integration_id") not in (None, -1):
                    status = "unverified_rules"
        if names and status == "unprotected":
            status = "verified"
        return tuple(sorted(names)), status

    def _fetch_classic_checks(self, base_ref: str) -> tuple[tuple[str, ...], str]:
        encoded_ref = urllib.parse.quote(base_ref, safe="")
        code, stdout, stderr = self._run_gh_read(
            ["api", f"repos/{self.repo}/branches/{encoded_ref}/protection/required_status_checks"]
        )
        if code != 0:
            err_low = ((stderr or "") + "\n" + (stdout or "")).lower()
            # Distinguish throttling / rate-limit 403s from confirmed non-admin permission denials!
            if _rate_limited(err_low):
                raise CanonicalReadError(f"Rate-limited reading required status checks for {base_ref!r}")
            if "branch not protected" in err_low or "branch protection not enabled" in err_low:
                return ((), "unprotected")
            if (
                "must have admin rights" in err_low
                or "resource not accessible by integration" in err_low
                or "resource not accessible by personal access token" in err_low
            ):
                return ((), "unverified_non_admin")
            # GitHub returns generic 404 Not Found to authenticated non-admin users on protected branches;
            # confirm branch existence & protection status via GET /branches/{ref} (counted in request budget).
            if "404" in err_low or "not found" in err_low:
                b_code, b_stdout, b_stderr = self._run_gh_read(
                    ["api", f"repos/{self.repo}/branches/{encoded_ref}"]
                )
                if b_code != 0:
                    raise CanonicalReadError(
                        f"Branch {base_ref!r} inaccessible or nonexistent while verifying protection (exit {b_code})"
                    )
                try:
                    b_payload = json.loads(b_stdout) if b_stdout.strip() else None
                except ValueError as exc:
                    raise CanonicalReadError("Malformed JSON from branch metadata fallback") from exc
                if (
                    not isinstance(b_payload, dict)
                    or b_payload.get("name") != base_ref
                    or type(b_payload.get("protected")) is not bool
                ):
                    raise CanonicalReadError(f"Malformed branch metadata for {base_ref!r}")
                if b_payload["protected"]:
                    return ((), "unverified_non_admin")
                return ((), "unprotected")
            raise CanonicalReadError(f"Required status checks inaccessible for {base_ref!r} (exit {code})")
        try:
            payload = json.loads(stdout) if stdout.strip() else None
        except ValueError as exc:
            raise CanonicalReadError("Malformed JSON from required_status_checks") from exc
        if not isinstance(payload, dict) or ("contexts" not in payload and "checks" not in payload):
            raise CanonicalReadError("Malformed required_status_checks response shape")
        names: list[str] = []
        if "contexts" in payload:
            raw_contexts = payload["contexts"]
            if not isinstance(raw_contexts, list):
                raise CanonicalReadError("Malformed required_status_checks.contexts")
            for c in raw_contexts:
                if not isinstance(c, str) or not c.strip():
                    raise CanonicalReadError(f"Malformed required status check context: {c!r}")
                names.append(c.strip())
        status = "verified"
        if "checks" in payload:
            raw_checks = payload["checks"]
            if not isinstance(raw_checks, list):
                raise CanonicalReadError("Malformed required_status_checks.checks")
            for ch in raw_checks:
                if not isinstance(ch, dict) or not isinstance(ch.get("context"), str) or not ch["context"].strip():
                    raise CanonicalReadError(f"Malformed required status check entry: {ch!r}")
                names.append(ch["context"].strip())
                if ch.get("app_id") not in (None, -1):
                    status = "unverified_rules"
        return (tuple(sorted(set(names))), status)

    @staticmethod
    def _safety_snapshot(meta: dict[str, Any], labels: tuple[str, ...]) -> tuple[Any, ...]:
        body_hash = hashlib.sha256(str(meta.get("body") or "").encode("utf-8")).hexdigest()
        return (
            meta.get("headRefOid"),
            meta.get("baseRefOid"),
            meta.get("baseRefName"),
            meta["state"],
            meta["merged"],
            meta.get("isDraft"),
            meta.get("isCrossRepository"),
            _nested_get(meta, "headRepositoryOwner", "login"),
            _nested_get(meta, "author", "login"),
            meta.get("reviewDecision"),
            body_hash,
            labels,
        )

    def get_pr_bundle(self, pr_number: int) -> PrBundle:
        self._pr_requests = 0
        try:
            meta_before, labels_before = self._fetch_pr_meta_and_labels(pr_number)
            head_sha = str(meta_before["headRefOid"])
            base_sha = str(meta_before["baseRefOid"])
            base_ref = meta_before["baseRefName"]
            head_owner = _nested_get(meta_before, "headRepositoryOwner", "login")

            # Fetch commits first so confirmed missing-owner or empty-commits PRs produce an isolated per-PR
            # hard hold immediately without depending on head-object / CI / feedback lookups.
            commits_query = (
                "query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){"
                "pullRequest(number:$n){commits(first:100,after:$c){pageInfo{hasNextPage endCursor}"
                "nodes{commit{oid message author{user{login}} committer{user{login}}}}}}}}"
            )
            closed = meta_before["merged"] or meta_before["state"] != "OPEN"
            raw_commits = [] if closed else self._paginate_graphql(
                commits_query,
                lambda d: _nested_get(d, "repository", "pullRequest", "commits"),
                o=self.owner,
                r=self.name,
                n=pr_number,
            )
            commits: list[CommitAuthorRecord] = []
            for entry in raw_commits:
                c_obj = entry.get("commit")
                if not isinstance(c_obj, dict) or not isinstance(c_obj.get("oid"), str) or not c_obj["oid"]:
                    raise CanonicalReadError(f"Malformed commit entry on PR #{pr_number}")
                a_login = _nested_get(c_obj, "author", "user", "login")
                cm_login = _nested_get(c_obj, "committer", "user", "login")
                commits.append(
                    CommitAuthorRecord(
                        sha=c_obj["oid"],
                        author_login=a_login if isinstance(a_login, str) else None,
                        committer_login=cm_login if isinstance(cm_login, str) else None,
                        message=str(c_obj.get("message") or ""),
                    )
                )

            if closed or head_owner is None or not commits:
                meta_after, labels_after = self._fetch_pr_meta_and_labels(pr_number)
                if self._safety_snapshot(meta_before, labels_before) != self._safety_snapshot(meta_after, labels_after):
                    raise CanonicalReadError(f"PR #{pr_number} safety-relevant metadata drifted mid-read")
                raw_decision = meta_before.get("reviewDecision")
                return PrBundle(
                    number=pr_number,
                    title=str(meta_before.get("title") or ""),
                    body=str(meta_before.get("body") or ""),
                    author=_nested_get(meta_before, "author", "login"),
                    state=meta_before["state"],
                    is_draft=meta_before["isDraft"],
                    is_cross_repository=meta_before["isCrossRepository"],
                    head_repository_owner=head_owner,
                    base_ref=base_ref,
                    base_sha=base_sha,
                    head_ref=str(meta_before.get("headRefName") or ""),
                    head_sha=head_sha,
                    mergeable=str(meta_before.get("mergeable") or "UNKNOWN"),
                    merge_state_status=str(meta_before.get("mergeStateStatus") or "UNKNOWN"),
                    created_at=str(meta_before.get("createdAt") or ""),
                    labels=labels_before,
                    commits=tuple(commits),
                    review_decision=str(raw_decision) if isinstance(raw_decision, str) and raw_decision else None,
                    merged=meta_before["merged"],
                    merge_commit_sha=_nested_get(meta_before, "mergeCommit", "oid"),
                )

            # Use opaque node IDs (avoid GraphQL 32-bit databaseId overflow) and allow null/deleted authors.
            comments_query = (
                "query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){"
                "pullRequest(number:$n){comments(first:100,after:$c){pageInfo{hasNextPage endCursor}"
                "nodes{id body createdAt lastEditedAt author{login}}}}}}"
            )
            raw_comments = self._paginate_graphql(
                comments_query,
                lambda d: _nested_get(d, "repository", "pullRequest", "comments"),
                o=self.owner,
                r=self.name,
                n=pr_number,
            )
            comments = []
            for c in raw_comments:
                cid = c.get("id")
                if not isinstance(cid, str) or not cid:
                    raise CanonicalReadError(f"Missing id on PR #{pr_number} comment")
                author = self._optional_login(c.get("author"), field_name="comment.author", pr_number=pr_number)
                comments.append(
                    CommentRecord(
                        id=cid,
                        database_id=None,
                        author=author,
                        body=str(c.get("body") or ""),
                        created_at=_feedback_time(c, "createdAt"),
                        last_edited_at=_feedback_time(c, "lastEditedAt") or None,
                    )
                )

            reviews_query = (
                "query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){"
                "pullRequest(number:$n){reviews(first:100,after:$c){pageInfo{hasNextPage endCursor}"
                "nodes{id state body submittedAt lastEditedAt commit{oid} author{login}}}}}}"
            )
            raw_reviews = self._paginate_graphql(
                reviews_query,
                lambda d: _nested_get(d, "repository", "pullRequest", "reviews"),
                o=self.owner,
                r=self.name,
                n=pr_number,
            )
            reviews = []
            for r in raw_reviews:
                rid = r.get("id")
                if not isinstance(rid, str) or not rid:
                    raise CanonicalReadError(f"Missing id on PR #{pr_number} review")
                author = self._optional_login(r.get("author"), field_name="review.author", pr_number=pr_number)
                reviews.append(
                    ReviewRecord(
                        id=rid,
                        author=author,
                        state=str(r.get("state") or ""),
                        body=str(r.get("body") or ""),
                        commit_id=_nested_get(r, "commit", "oid"),
                        submitted_at=_feedback_time(r, "submittedAt"),
                        last_edited_at=_feedback_time(r, "lastEditedAt") or None,
                    )
                )

            threads_query = (
                "query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){"
                "pullRequest(number:$n){reviewThreads(first:100,after:$c){pageInfo{hasNextPage endCursor}"
                "nodes{id isResolved isOutdated path line comments(first:100){pageInfo{hasNextPage endCursor}"
                "nodes{id databaseId:fullDatabaseId body createdAt lastEditedAt author{login}}}}}}}}"
            )
            thread_comments_query = (
                "query($tid:ID!,$c:String){node(id:$tid){... on PullRequestReviewThread{"
                "comments(first:100,after:$c){pageInfo{hasNextPage endCursor}"
                "nodes{id databaseId:fullDatabaseId body createdAt lastEditedAt author{login}}}}}}"
            )
            raw_threads = self._paginate_graphql(
                threads_query,
                lambda d: _nested_get(d, "repository", "pullRequest", "reviewThreads"),
                o=self.owner,
                r=self.name,
                n=pr_number,
            )
            review_threads: list[ReviewThreadRecord] = []
            for t in raw_threads:
                tid = t.get("id")
                if not isinstance(tid, str) or not tid:
                    raise CanonicalReadError(f"Missing id on PR #{pr_number} reviewThread")
                if type(t.get("isResolved")) is not bool or type(t.get("isOutdated")) is not bool:
                    raise CanonicalReadError(f"Missing boolean isResolved/isOutdated on PR #{pr_number} thread {tid}")
                c_conn = t.get("comments")
                if not isinstance(c_conn, dict):
                    raise CanonicalReadError(f"Missing comments connection on PR #{pr_number} thread {tid}")
                c_nodes_raw = c_conn.get("nodes")
                c_page = c_conn.get("pageInfo")
                if not isinstance(c_nodes_raw, list) or not isinstance(c_page, dict):
                    raise CanonicalReadError(f"Malformed thread comments nodes/pageInfo on PR #{pr_number} thread {tid}")
                c_has_next = c_page.get("hasNextPage")
                if type(c_has_next) is not bool:
                    raise CanonicalReadError(f"Missing or non-boolean thread comments hasNextPage on PR #{pr_number}")
                c_nodes = list(c_nodes_raw)
                if c_has_next:
                    next_cursor = c_page.get("endCursor")
                    if not isinstance(next_cursor, str) or not next_cursor:
                        raise CanonicalReadError(f"Missing thread comments endCursor on PR #{pr_number} thread {tid}")
                    c_nodes.extend(
                        self._paginate_graphql(
                            thread_comments_query,
                            lambda d: _nested_get(d, "node", "comments"),
                            initial_cursor=next_cursor,
                            tid=tid,
                        )
                    )
                parsed_tc: list[ReviewThreadComment] = []
                for tc in c_nodes:
                    if not isinstance(tc, dict):
                        raise CanonicalReadError(f"Non-object thread comment on PR #{pr_number}")
                    tc_id = tc.get("id")
                    if not isinstance(tc_id, str) or not tc_id:
                        raise CanonicalReadError(f"Missing id on PR #{pr_number} thread {tid} comment")
                    tc_author = self._optional_login(tc.get("author"), field_name="threadComment.author", pr_number=pr_number)
                    parsed_tc.append(
                        ReviewThreadComment(
                            id=tc_id,
                            database_id=_inline_database_id(tc.get("databaseId")),
                            author=tc_author,
                            body=str(tc.get("body") or ""),
                            created_at=_feedback_time(tc, "createdAt"),
                            last_edited_at=_feedback_time(tc, "lastEditedAt") or None,
                        )
                    )
                review_threads.append(
                    ReviewThreadRecord(
                        id=tid,
                        is_resolved=t["isResolved"],
                        is_outdated=t["isOutdated"],
                        path=str(t.get("path") or ""),
                        line=t.get("line") if type(t.get("line")) is int else None,
                        comments=tuple(parsed_tc),
                    )
                )

            closing_query = (
                "query($o:String!,$r:String!,$n:Int!,$c:String){repository(owner:$o,name:$r){"
                "pullRequest(number:$n){closingIssuesReferences(first:100,after:$c){"
                "pageInfo{hasNextPage endCursor}nodes{number repository{nameWithOwner} author{login}}}}}}"
            )
            raw_closing = self._paginate_graphql(
                closing_query,
                lambda d: _nested_get(d, "repository", "pullRequest", "closingIssuesReferences"),
                o=self.owner,
                r=self.name,
                n=pr_number,
            )
            linked_nums: list[int] = []
            linked_authors: dict[int, str | None] = {}
            linked_refs: list[tuple[str, int, str | None]] = []
            for ref in raw_closing:
                num = ref.get("number")
                repo_name = _nested_get(ref, "repository", "nameWithOwner")
                if type(num) is not int or not isinstance(repo_name, str) or not repo_name.strip():
                    raise CanonicalReadError(f"Malformed closingIssuesReferences on PR #{pr_number}")
                ref_author = self._optional_login(ref.get("author"), field_name="closingIssue.author", pr_number=pr_number)
                linked_refs.append((repo_name.strip(), num, ref_author))
                if repo_name.strip().lower() == self.repo.lower():
                    linked_nums.append(num)
                    linked_authors[num] = ref_author

            # statusCheckRollup may legitimately be null when no checks have run on the commit.
            checks_query = (
                "query($o:String!,$r:String!,$oid:GitObjectID!,$c:String){repository(owner:$o,name:$r){"
                "object(oid:$oid){... on Commit{oid statusCheckRollup{contexts(first:100,after:$c){"
                "pageInfo{hasNextPage endCursor}nodes{__typename ... on CheckRun{name status conclusion completedAt}"
                "... on StatusContext{context state createdAt}}}}}}}}"
            )

            def _extract_checks_conn(d: dict[str, Any]) -> dict[str, Any] | None:
                obj = _nested_get(d, "repository", "object")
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

            required_check_names, required_checks_status = self._fetch_required_checks(base_ref)

            # Re-read metadata + labels to verify zero drift across ALL safety-relevant fields!
            meta_after, labels_after = self._fetch_pr_meta_and_labels(pr_number)
            if self._safety_snapshot(meta_before, labels_before) != self._safety_snapshot(meta_after, labels_after):
                raise CanonicalReadError(f"PR #{pr_number} safety-relevant metadata drifted mid-read")

            raw_decision = meta_before.get("reviewDecision")
            return PrBundle(
                number=pr_number,
                title=str(meta_before.get("title") or ""),
                body=str(meta_before.get("body") or ""),
                author=_nested_get(meta_before, "author", "login"),
                state=meta_before["state"],
                is_draft=meta_before["isDraft"],
                is_cross_repository=meta_before["isCrossRepository"],
                head_repository_owner=_nested_get(meta_before, "headRepositoryOwner", "login"),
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
                linked_issue_refs=tuple(linked_refs),
                changed_files=(),
                review_decision=str(raw_decision) if isinstance(raw_decision, str) and raw_decision else None,
                required_check_names=required_check_names,
                required_checks_status=required_checks_status,
                merged=meta_before["merged"],
                merge_commit_sha=_nested_get(meta_before, "mergeCommit", "oid"),
            )
        finally:
            self._pr_requests = None

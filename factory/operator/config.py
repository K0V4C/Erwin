"""Configuration loader and fail-closed defaults for factory.operator."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

_BIN_DIR = Path(__file__).resolve().parents[1] / "bin"
if str(_BIN_DIR) not in sys.path:
    sys.path.insert(0, str(_BIN_DIR))

from factory_lib import atomic_write_json, file_lock, load_config, utc_now  # noqa: E402

VALID_MODES = frozenset({"disabled", "shadow", "live"})
DEFAULT_TRUSTED_OWNERS = ("K0V4C", "TeodorDjelic")
DEFAULT_PARKING_LABELS = (
    "factory:parked",
    "factory:needs-info",
    "factory:needs-human",
    "factory:in-progress",
)
DEFAULT_TIMEBOX_MINUTES: dict[str, int] = {"small": 60, "medium": 150, "large": 240}
DEFAULT_EXTENSION_MINUTES: dict[str, int] = {"small": 15, "medium": 30, "large": 60}
MIN_RECONCILE_INTERVAL_SECONDS = 300


def assert_valid_interval(seconds: int) -> int:
    if type(seconds) is not int or seconds < MIN_RECONCILE_INTERVAL_SECONDS:
        raise ValueError(
            f"reconcile_interval_seconds must be an integer >= {MIN_RECONCILE_INTERVAL_SECONDS}, got {seconds!r}"
        )
    return seconds


def normalize_owner(login: str | None, trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS) -> str | None:
    if not isinstance(login, str) or not login.strip():
        return None
    cleaned = login.strip().lstrip("@").lower()
    for owner in trusted_owners:
        canonical = owner.strip().lstrip("@")
        if canonical.lower() == cleaned:
            return canonical
    return None


def resolve_me_and_peer(
    operator_login: str,
    trusted_owners: Iterable[str] = DEFAULT_TRUSTED_OWNERS,
) -> tuple[str, str]:
    canonical_owners = [o.strip().lstrip("@") for o in trusted_owners if o.strip()]
    if len(canonical_owners) != 2:
        raise ValueError("Two-maintainer operator requires exactly two trusted owners.")
    me = normalize_owner(operator_login, canonical_owners)
    if me is None:
        raise ValueError(f"Operator {operator_login!r} is not a trusted owner: {canonical_owners}")
    peer = canonical_owners[1] if canonical_owners[0] == me else canonical_owners[0]
    return me, peer


@dataclass(frozen=True)
class OperatorConfig:
    repo: str = "K0V4C/Erwin"
    repo_root: Path = field(default_factory=lambda: Path.cwd())
    enabled: bool = False
    mode: str = "disabled"
    operator: str = "K0V4C"
    peer: str = "TeodorDjelic"
    trusted_owners: tuple[str, str] = DEFAULT_TRUSTED_OWNERS
    reconcile_interval_seconds: int = MIN_RECONCILE_INTERVAL_SECONDS
    own_pr_fix_limit: int = 2
    peer_review_limit: int = 1
    reserved_peer_review_slots: int = 1
    new_issue_pass_limit: int = 1
    total_worker_slots: int = 4
    max_retries: int = 2
    retry_base_seconds: float = 30.0
    timebox_minutes: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_TIMEBOX_MINUTES))
    extension_minutes: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_EXTENSION_MINUTES))
    blocked_label: str = "status:blocked"
    needs_human_label: str = "factory:needs-human"
    suspicious_label: str = "suspicious"
    parking_labels: tuple[str, ...] = DEFAULT_PARKING_LABELS
    session_db_path: Path = field(default_factory=lambda: Path("~/.copilot/session-store.db").expanduser())
    daily_budget_usd: float = 25.0
    max_body_bytes: int = 65536
    receiver_bind_host: str = "127.0.0.1"
    receiver_port: int = 0
    state_dir: Path = field(default_factory=lambda: Path("factory/jobs/operator/K0V4C"))
    worktree_root: Path = field(default_factory=lambda: Path("../Erwin-pr-monitor-worktrees"))
    raw_factory_config: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.mode not in VALID_MODES:
            raise ValueError(f"Invalid operator mode: {self.mode!r}")
        assert_valid_interval(self.reconcile_interval_seconds)
        if self.reserved_peer_review_slots < 1:
            raise ValueError("reserved_peer_review_slots must be >= 1")
        if self.own_pr_fix_limit < 1 or self.peer_review_limit < 1:
            raise ValueError("Concurrency limits must be >= 1")
        if self.mode == "live" and not self.enabled:
            raise ValueError("Live mode requires operator.enabled=true in configuration.")


def load_operator_config(
    repo_root: Path,
    *,
    operator_login: str | None = None,
    mode_override: str | None = None,
    allow_shadow: bool = False,
    state_dir_override: Path | None = None,
) -> OperatorConfig:
    """Load merged factory config with strict disabled-by-default operator posture."""
    repo_root = Path(repo_root).resolve()
    raw = load_config(repo_root)
    op_raw = raw.get("operator", {}) if isinstance(raw.get("operator"), dict) else {}

    raw_enabled = op_raw.get("enabled", False)
    if type(raw_enabled) is not bool:
        raise ValueError(f"operator.enabled must be a JSON boolean, got {raw_enabled!r}")
    enabled = raw_enabled

    configured_mode = str(op_raw.get("mode", "disabled")).strip().lower()
    if configured_mode not in VALID_MODES:
        raise ValueError(f"Invalid configured operator mode: {configured_mode!r}")

    # Real side effects (live) or shadow require explicit mode selection; never auto-activate from config alone.
    if mode_override is None:
        mode = "disabled"
    else:
        mode = mode_override.strip().lower()
        if mode not in VALID_MODES:
            raise ValueError(f"Invalid operator mode: {mode!r}")

    if mode == "live" and enabled is not True:
        raise ValueError("Live mode requires boolean operator.enabled=true in local configuration and explicit --mode live.")
    if mode == "shadow" and not (enabled is True or allow_shadow):
        raise ValueError("Shadow mode requires boolean operator.enabled=true or --allow-shadow.")

    raw_owners = raw.get("escalation", {}).get("owners", list(DEFAULT_TRUSTED_OWNERS))
    owners = tuple(str(o).strip().lstrip("@") for o in raw_owners if str(o).strip())
    if len(owners) != 2:
        owners = DEFAULT_TRUSTED_OWNERS

    chosen_login = operator_login or op_raw.get("operator") or raw.get("contributor") or owners[0]
    me, peer = resolve_me_and_peer(str(chosen_login), owners)

    interval = int(op_raw.get("reconcile_interval_seconds", MIN_RECONCILE_INTERVAL_SECONDS))
    assert_valid_interval(interval)

    labels = raw.get("labels", {})
    blocked_label = str(labels.get("blocked", "status:blocked"))
    needs_human_label = str(labels.get("needs_human", "factory:needs-human"))
    suspicious_label = str(labels.get("suspicious", "suspicious"))

    session_raw = raw.get("usage", {}).get("session_db_path", "~/.copilot/session-store.db")
    session_db_path = Path(str(session_raw)).expanduser()
    daily_budget = float(raw.get("budgets", {}).get("daily_usd", 25.0))

    state_dir = (
        Path(state_dir_override).resolve()
        if state_dir_override is not None
        else (repo_root / "factory" / "jobs" / "operator" / me).resolve()
    )
    worktree_root = (repo_root / op_raw.get("worktree_root", "../Erwin-pr-monitor-worktrees")).resolve()

    total_slots = max(
        int(raw.get("parallel_worktrees", {}).get("max_concurrent", raw.get("concurrency", 4))),
        int(op_raw.get("reserved_peer_review_slots", 1)) + 1,
    )

    return OperatorConfig(
        repo=str(raw.get("repo", "K0V4C/Erwin")),
        repo_root=repo_root,
        enabled=enabled,
        mode=mode,
        operator=me,
        peer=peer,
        trusted_owners=(owners[0], owners[1]),
        reconcile_interval_seconds=interval,
        own_pr_fix_limit=int(op_raw.get("own_pr_fix_limit", 2)),
        peer_review_limit=int(op_raw.get("peer_review_limit", 1)),
        reserved_peer_review_slots=int(op_raw.get("reserved_peer_review_slots", 1)),
        new_issue_pass_limit=int(op_raw.get("new_issue_pass_limit", 1)),
        total_worker_slots=total_slots,
        max_retries=int(op_raw.get("max_retries", 2)),
        retry_base_seconds=float(op_raw.get("retry_base_seconds", 30.0)),
        timebox_minutes=dict(DEFAULT_TIMEBOX_MINUTES),
        extension_minutes=dict(DEFAULT_EXTENSION_MINUTES),
        blocked_label=blocked_label,
        needs_human_label=needs_human_label,
        suspicious_label=suspicious_label,
        parking_labels=DEFAULT_PARKING_LABELS,
        session_db_path=session_db_path,
        daily_budget_usd=daily_budget,
        max_body_bytes=int(op_raw.get("max_body_bytes", 65536)),
        receiver_bind_host=str(op_raw.get("receiver_bind_host", "127.0.0.1")),
        receiver_port=int(op_raw.get("receiver_port", 0)),
        state_dir=state_dir,
        worktree_root=worktree_root,
        raw_factory_config=raw,
    )


__all__ = [
    "DEFAULT_EXTENSION_MINUTES",
    "DEFAULT_PARKING_LABELS",
    "DEFAULT_TIMEBOX_MINUTES",
    "DEFAULT_TRUSTED_OWNERS",
    "MIN_RECONCILE_INTERVAL_SECONDS",
    "OperatorConfig",
    "VALID_MODES",
    "assert_valid_interval",
    "atomic_write_json",
    "file_lock",
    "load_operator_config",
    "normalize_owner",
    "resolve_me_and_peer",
    "utc_now",
]

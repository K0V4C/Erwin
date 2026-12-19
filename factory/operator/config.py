"""Default-off configuration; only coordination commands can request live mode."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

_BIN_DIR = Path(__file__).resolve().parents[1] / "bin"
if str(_BIN_DIR) not in sys.path:
    sys.path.insert(0, str(_BIN_DIR))

from factory_lib import atomic_write_json, file_lock, load_config, utc_now  # noqa: E402

VALID_MODES = frozenset({"disabled", "shadow"})
DEFAULT_TRUSTED_OWNERS = ("K0V4C", "TeodorDjelic")
DEFAULT_PARKING_LABELS = (
    "factory:parked",
    "factory:needs-info",
    "factory:needs-human",
    "factory:in-progress",
)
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
    max_body_bytes: int = 65536
    max_concurrent_connections: int = 8
    max_deliveries: int = 5000
    max_wake_targets_per_operator: int = 256
    delivery_ttl_seconds: int = 86400
    max_db_bytes: int = 16_777_216
    min_target_read_interval_seconds: int = 15
    max_pages_per_query: int = 10
    max_requests_per_pr: int = 30
    max_requests_per_tick: int = 120
    parking_labels: tuple[str, ...] = DEFAULT_PARKING_LABELS
    state_dir: Path = field(default_factory=lambda: Path("factory/jobs/operator/K0V4C"))

    def __post_init__(self) -> None:
        if self.mode == "live" and self.enabled is not True:
            raise ValueError("Live coordination requires operator.enabled=true")
        if self.mode not in VALID_MODES and self.mode != "live":
            raise ValueError(f"Invalid operator mode: {self.mode!r}")
        assert_valid_interval(self.reconcile_interval_seconds)
        for name in (
            "max_body_bytes",
            "max_concurrent_connections",
            "max_deliveries",
            "max_wake_targets_per_operator",
            "delivery_ttl_seconds",
            "max_db_bytes",
            "max_pages_per_query",
            "max_requests_per_pr",
            "max_requests_per_tick",
        ):
            val = getattr(self, name)
            if type(val) is not int or val < 1:
                raise ValueError(f"{name} must be a positive integer, got {val!r}")
        if type(self.min_target_read_interval_seconds) is not int or self.min_target_read_interval_seconds < 0:
            raise ValueError("min_target_read_interval_seconds must be a non-negative integer")


def _positive_int_opt(op_raw: dict[str, Any], key: str, default: int) -> int:
    val = op_raw.get(key, default)
    if type(val) is not int or val < 1:
        raise ValueError(f"operator.{key} must be a positive integer, got {val!r}")
    return val


def require_cutover(repo_root: Path) -> None:
    local = repo_root / "factory/config.local.json"
    raw = json.loads(local.read_text(encoding="utf-8")) if local.is_file() else {}
    operator = raw.get("operator") if isinstance(raw, dict) else None
    if not isinstance(operator, dict) or operator.get("enabled") is not True:
        raise ValueError("Live coordination requires local operator.enabled=true")
    if operator.get("monitor_cutover") is not True:
        raise ValueError("Live coordination requires local operator.monitor_cutover=true")


def load_operator_config(
    repo_root: Path,
    *,
    operator_login: str | None = None,
    mode_override: str | None = None,
    allow_shadow: bool = False,
    state_dir_override: Path | None = None,
    coordination: bool = False,
) -> OperatorConfig:
    """Never infer live mode from configuration or from --allow-shadow."""
    repo_root = Path(repo_root).resolve()
    raw = load_config(repo_root)
    op_raw = raw.get("operator", {}) if isinstance(raw.get("operator"), dict) else {}

    raw_enabled = op_raw.get("enabled", False)
    if type(raw_enabled) is not bool:
        raise ValueError(f"operator.enabled must be a JSON boolean, got {raw_enabled!r}")
    enabled = raw_enabled

    if mode_override is None:
        mode = "disabled"
    else:
        mode = mode_override.strip().lower()
        if mode == "live" and coordination:
            require_cutover(repo_root)
        elif mode not in VALID_MODES:
            raise ValueError(f"Invalid operator mode: {mode!r}")

    if mode == "shadow" and not (enabled is True or allow_shadow):
        raise ValueError("Shadow mode requires boolean operator.enabled=true or --allow-shadow.")

    escalation = raw.get("escalation")
    raw_owners = escalation.get("owners") if isinstance(escalation, dict) else None
    if not isinstance(raw_owners, list):
        raise ValueError("escalation.owners must be a list of exactly two distinct trusted owners.")
    owners_list = [str(o).strip().lstrip("@") for o in raw_owners if isinstance(o, str) and o.strip()]
    if len(owners_list) != 2 or len({o.lower() for o in owners_list}) != 2:
        raise ValueError(
            f"escalation.owners must define exactly two distinct non-empty trusted owners, got {raw_owners!r}"
        )
    owners = (owners_list[0], owners_list[1])

    chosen_login = operator_login or op_raw.get("operator") or raw.get("contributor") or owners[0]
    me, peer = resolve_me_and_peer(str(chosen_login), owners)

    interval = op_raw.get("reconcile_interval_seconds", MIN_RECONCILE_INTERVAL_SECONDS)
    assert_valid_interval(interval)

    min_read_interval = op_raw.get("min_target_read_interval_seconds", 15)
    if type(min_read_interval) is not int or min_read_interval < 0:
        raise ValueError(f"operator.min_target_read_interval_seconds must be >= 0, got {min_read_interval!r}")

    state_dir = (
        Path(os.path.abspath(str(state_dir_override)))
        if state_dir_override is not None
        else (repo_root / "factory" / "jobs" / "operator" / me)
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
        max_body_bytes=_positive_int_opt(op_raw, "max_body_bytes", 65536),
        max_concurrent_connections=_positive_int_opt(op_raw, "max_concurrent_connections", 8),
        max_deliveries=_positive_int_opt(op_raw, "max_deliveries", 5000),
        max_wake_targets_per_operator=_positive_int_opt(op_raw, "max_wake_targets_per_operator", 256),
        delivery_ttl_seconds=_positive_int_opt(op_raw, "delivery_ttl_seconds", 86400),
        max_db_bytes=_positive_int_opt(op_raw, "max_db_bytes", 16_777_216),
        min_target_read_interval_seconds=min_read_interval,
        max_pages_per_query=_positive_int_opt(op_raw, "max_pages_per_query", 10),
        max_requests_per_pr=_positive_int_opt(op_raw, "max_requests_per_pr", 30),
        max_requests_per_tick=_positive_int_opt(op_raw, "max_requests_per_tick", 120),
        parking_labels=DEFAULT_PARKING_LABELS,
        state_dir=state_dir,
    )


__all__ = [
    "DEFAULT_PARKING_LABELS",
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

"""Default-off receiver, observer and finite coordination commands."""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

from factory.operator.config import atomic_write_json, load_operator_config
from factory.operator.github_client import CanonicalReadError, SubprocessGitHubReadClient
from factory.operator.observer import ObserverStore, ShadowObserver
from factory.operator.receiver import (
    MAX_SERVE_DURATION_SECONDS,
    MAX_SERVE_REQUESTS,
    ReceiverClientError,
    ReceiverHTTPServer,
    ReceiverPullClient,
    WebhookReceiverStore,
    load_operator_tokens_file,
    read_private_secret_file,
    read_private_token_file,
)


class _JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        print(json.dumps({"status": "error", "reason": message, "writes": 0}, sort_keys=True))
        raise SystemExit(2)


def _add_common_args(parser: argparse.ArgumentParser, *, suppress_defaults: bool = False) -> None:
    d = argparse.SUPPRESS if suppress_defaults else None
    parser.add_argument("--repo", default=d if suppress_defaults else ".", help="Path to repository root.")
    parser.add_argument("--operator", default=d, help="Maintainer login (K0V4C or TeodorDjelic).")
    parser.add_argument(
        "--mode",
        default=d,
        help="Explicit mode: disabled (default), shadow, or live (coordination only).",
    )
    parser.add_argument(
        "--allow-shadow",
        action="store_true",
        default=d if suppress_defaults else False,
        help="Allow read-only shadow mode when operator.enabled is false.",
    )
    parser.add_argument("--state-dir", default=d, help="Override local observer state directory.")
    parser.add_argument("--gh-bin", default=d if suppress_defaults else "gh", help="Path to gh executable.")
    parser.add_argument("--git-bin", default=d if suppress_defaults else "git", help="Path to git executable.")
    parser.add_argument("--remote", default=d if suppress_defaults else "origin", help="Git remote name.")


def build_parser() -> argparse.ArgumentParser:
    parser = _JsonArgumentParser(
        prog="python3 -m factory.operator",
        description="Disabled-by-default receiver, observer and finite operator coordination.",
    )
    _add_common_args(parser, suppress_defaults=False)

    sub = parser.add_subparsers(dest="command")

    status_p = sub.add_parser("status", help="Print effective operator posture and exit.")
    _add_common_args(status_p, suppress_defaults=True)

    obs_p = argparse.ArgumentParser(add_help=False)
    _add_common_args(obs_p, suppress_defaults=True)
    obs_p.add_argument("--once", action="store_true", default=True, help="Run one finite cycle and exit.")
    obs_p.add_argument("--sweep", action="store_true", default=False, help="Run one finite recovery sweep if due.")
    obs_p.add_argument("--receiver-url", default=None, help="Authenticated loopback/HTTPS receiver base URL.")
    obs_p.add_argument(
        "--receiver-token-file",
        default=None,
        help="Path to private regular file containing the per-maintainer bearer token.",
    )
    obs_p.add_argument(
        "--wait-seconds",
        type=float,
        default=0.0,
        help="Bounded wait seconds (0..30) for a matching wake event.",
    )

    sub.add_parser("observe", parents=[obs_p], help="Run one finite read-only shadow observation cycle.")
    tick = sub.add_parser("tick", parents=[obs_p], help="Coordinate one finite cycle.")
    tick.add_argument("--freed", action="store_true")
    tick.add_argument("--extend-pr", type=int)
    tick.add_argument("--resume-build", help="Reacquire a parked job's shared capacity before authorized resume.")
    tick.add_argument("--build-deadline", help="Verify an active factory reservation and return its current deadline.")
    complete = sub.add_parser("complete-handoff", help="Reconcile a persisted reservation against canonical state.")
    _add_common_args(complete, suppress_defaults=True)
    complete.add_argument("--handoff-id")
    ack = sub.add_parser("ack-handoff", help="Acknowledge durable Foreman custody of a delivery token.")
    _add_common_args(ack, suppress_defaults=True)
    ack.add_argument("--handoff-id")
    stop_p = sub.add_parser("stop", help="Write atomic cooperative stop sentinel.")
    stop_p.add_argument("--coordination", action="store_true")
    _add_common_args(stop_p, suppress_defaults=True)
    stop_p.add_argument("--reason", default="operator_stop", help="Stop reason.")

    srv_p = sub.add_parser("serve-receiver", help="Run bounded loopback webhook receiver (opt-in shadow only).")
    _add_common_args(srv_p, suppress_defaults=True)
    srv_p.add_argument("--host", default="127.0.0.1", help="Loopback bind host (127.0.0.1 or ::1 only).")
    srv_p.add_argument("--port", type=int, default=0, help="Bind port (0..65535; 0 = ephemeral loopback port).")
    srv_p.add_argument("--max-requests", type=int, default=16, help=f"Successful request limit (1–{MAX_SERVE_REQUESTS}).")
    srv_p.add_argument("--duration-seconds", type=float, default=30.0, help=f"Positive lifetime up to {MAX_SERVE_DURATION_SECONDS}s.")
    srv_p.add_argument("--db-path", default=None, help="SQLite WAL path for receiver queue.")
    srv_p.add_argument("--secret-file", default=None, help="Private file containing webhook HMAC secret.")
    srv_p.add_argument("--tokens-file", default=None, help="Private JSON file mapping operator -> bearer token.")
    srv_p.add_argument("--ready-file", default=None, help="Atomic JSON file written once bound (host, port).")

    return parser


def _emit_error(reason: str) -> int:
    print(json.dumps({"status": "error", "reason": reason, "writes": 0}, sort_keys=True))
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = args.command or "status"

    try:
        state_dir = Path(args.state_dir) if args.state_dir else None
        cfg = load_operator_config(
            Path(args.repo),
            operator_login=args.operator,
            mode_override=args.mode,
            allow_shadow=bool(args.allow_shadow),
            state_dir_override=state_dir,
            coordination=cmd in ("tick", "complete-handoff", "ack-handoff") or getattr(args, "coordination", False),
        )
    except (ValueError, OSError) as exc:
        return _emit_error(str(exc))

    # Default-off invariant across ALL subcommands (zero network, zero sockets, zero disk writes).
    if cfg.mode == "disabled":
        print(
            json.dumps(
                {"enabled": False, "mode": "disabled", "observations": [], "writes": 0},
                sort_keys=True,
            )
        )
        return 0

    if cmd == "status":
        print(
            json.dumps(
                {
                    "enabled": cfg.enabled,
                    "mode": cfg.mode,
                    "operator": cfg.operator,
                    "peer": cfg.peer,
                    "repo": cfg.repo,
                    "reconcile_interval_seconds": cfg.reconcile_interval_seconds,
                    "trusted_owners": list(cfg.trusted_owners),
                    "writes": 0,
                },
                sort_keys=True,
            )
        )
        return 0

    if cmd == "stop":
        try:
            directory = cfg.state_dir
            if args.coordination:
                directory /= "writer" if cfg.mode == "live" else "planner"
            store = ObserverStore(directory, max_db_bytes=cfg.max_db_bytes)
            store.ensure_identity(cfg.repo, cfg.operator)
            sentinel = store.write_stop_sentinel(reason=args.reason)
            print(json.dumps({"status": "stop_requested", "scope": "next_run_only", "sentinel": str(sentinel), "writes": 0}, sort_keys=True))
            return 0
        except (ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
            return _emit_error(str(exc))

    if cmd == "serve-receiver":
        if not args.secret_file or not args.tokens_file:
            return _emit_error("serve-receiver requires --secret-file and --tokens-file")
        if type(args.port) is not int or args.port < 0 or args.port > 65535:
            return _emit_error(f"--port must be an integer in 0..65535, got {args.port!r}")
        if not 1 <= args.max_requests <= MAX_SERVE_REQUESTS:
            return _emit_error(f"--max-requests must be within [1, {MAX_SERVE_REQUESTS}]")
        if not 0 < args.duration_seconds <= MAX_SERVE_DURATION_SECONDS:
            return _emit_error(f"--duration-seconds must be within (0, {MAX_SERVE_DURATION_SECONDS}]")
        try:
            secret = read_private_secret_file(Path(args.secret_file))
            tokens = load_operator_tokens_file(Path(args.tokens_file), cfg.trusted_owners)
            db_path = Path(args.db_path) if args.db_path else (cfg.state_dir / "receiver.sqlite3")
            store = WebhookReceiverStore(
                db_path,
                max_deliveries=cfg.max_deliveries,
                max_wake_targets_per_operator=cfg.max_wake_targets_per_operator,
                delivery_ttl_seconds=cfg.delivery_ttl_seconds,
                max_db_bytes=cfg.max_db_bytes,
            )
            server = ReceiverHTTPServer(
                host=args.host,
                port=args.port,
                store=store,
                webhook_secret=secret,
                expected_repo=cfg.repo,
                operator_tokens=tokens,
                trusted_owners=cfg.trusted_owners,
                max_body_bytes=cfg.max_body_bytes,
                max_concurrent_connections=cfg.max_concurrent_connections,
                max_requests=args.max_requests,
            )
        except (ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
            return _emit_error(str(exc))

        try:
            bound_host, bound_port = server.server_address[0], server.server_address[1]
            if args.ready_file:
                atomic_write_json(Path(args.ready_file), {"host": bound_host, "port": bound_port})
            handled = server.serve_bounded(duration_seconds=args.duration_seconds)
            print(
                json.dumps(
                    {
                        "status": "completed",
                        "host": bound_host,
                        "port": bound_port,
                        "handled_requests": handled,
                        "rejected_requests": server.rejected_requests,
                    },
                    sort_keys=True,
                )
            )
            return 0
        except OSError as exc:
            return _emit_error(str(exc))
        finally:
            server.server_close()

    if cmd in ("complete-handoff", "ack-handoff"):
        if cfg.mode != "live" or not args.handoff_id:
            return _emit_error("Completion requires live coordination and --handoff-id")
        args.wait_seconds, args.receiver_url = 0, None
    if cmd in ("observe", "tick", "complete-handoff", "ack-handoff"):
        if not math.isfinite(args.wait_seconds) or args.wait_seconds < 0 or args.wait_seconds > 30.0:
            return _emit_error(f"--wait-seconds must be finite and within [0, 30], got {args.wait_seconds!r}")
        try:
            pull_client: ReceiverPullClient | None = None
            if args.receiver_url:
                if not args.receiver_token_file:
                    return _emit_error("--receiver-token-file is required with --receiver-url")
                token = read_private_token_file(Path(args.receiver_token_file))
                pull_client = ReceiverPullClient(
                    args.receiver_url,
                    token,
                    max_response_bytes=cfg.max_body_bytes,
                )

            gh = SubprocessGitHubReadClient(
                cfg.repo,
                gh_executable=args.gh_bin,
                max_pages_per_query=cfg.max_pages_per_query,
                max_requests_per_pr=cfg.max_requests_per_pr,
                max_requests_per_tick=cfg.max_requests_per_tick,
            )
            if cmd != "observe":
                from .coordinator import OperatorCoordinator
                from .github_client import read_remote_claims
                from .state import GitRefSharedStateStore, SharedSnapshots

                shared = None
                owner_effects = None
                if cfg.mode == "live":
                    from .host import OwnerHost
                    if (args.remote, args.git_bin, args.gh_bin) != ("origin", "git", "gh"):
                        raise ValueError("live coordination requires canonical tools and origin")
                    shared = GitRefSharedStateStore(cfg.repo_root)
                    owner_effects = OwnerHost(cfg, shared, gh)
                else:
                    shared = SharedSnapshots(cfg, gh, args.remote, args.git_bin)
                coordinator = OperatorCoordinator(
                    cfg, gh, lambda: read_remote_claims(cfg.repo_root, remote=args.remote, git_executable=args.git_bin),
                    shared=shared, effects=owner_effects)
                result = coordinator.tick(pull_client=pull_client, wait_seconds=args.wait_seconds,
                                          freed=getattr(args, "freed", False),
                                          sweep=getattr(args, "sweep", False),
                                          completion=args.handoff_id if cmd == "complete-handoff" else None,
                                          acknowledge=args.handoff_id if cmd == "ack-handoff" else None,
                                          resume_build=getattr(args, "resume_build", None),
                                          build_deadline=getattr(args, "build_deadline", None),
                                          extension=getattr(args, "extend_pr", None))
                print(json.dumps(result, sort_keys=True))
                return 0
            observer = ShadowObserver(
                cfg,
                github_client=gh,
                remote=args.remote,
                git_executable=args.git_bin,
            )
            result = observer.observe(
                pull_client=pull_client,
                wait_seconds=args.wait_seconds,
                force_sweep=bool(args.sweep),
                auto_flush=False,
            )
            print(json.dumps(result, sort_keys=True))
            sys.stdout.flush()
            try:
                observer.ack_flushed_runs()
            except (ValueError, OSError, sqlite3.Error, RuntimeError) as exc:
                print(json.dumps({"status": "error", "reason": str(exc), "writes": 0}), file=sys.stderr)
                return 2
            return 0
        except (KeyError, TypeError, subprocess.SubprocessError):
            return _emit_error("invalid or incomplete host response; reconcile pending effects")
        except (ValueError, OSError, CanonicalReadError, ReceiverClientError, sqlite3.Error, RuntimeError) as exc:
            return _emit_error(str(exc))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

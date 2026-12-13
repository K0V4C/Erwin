"""CLI entrypoints for factory.operator (disabled by default)."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

from factory.operator.comments import (
    OperatorComment,
    extract_reply_targets,
    render_operator_comment,
)
from factory.operator.config import DEFAULT_TRUSTED_OWNERS, atomic_write_json, load_operator_config
from factory.operator.coordinator import OperatorCoordinator
from factory.operator.gates import TrustedPinnedGateProvider
from factory.operator.github_client import CanonicalReadError, SubprocessGitHubClient
from factory.operator.receiver import (
    ReceiverHTTPServer,
    ReceiverPullClient,
    WebhookReceiverStore,
)
from factory.operator.state import GitRefSharedStateStore, LocalOperatorJournal


def _add_common_args(parser: argparse.ArgumentParser, *, suppress_defaults: bool = False) -> None:
    d = argparse.SUPPRESS if suppress_defaults else None
    parser.add_argument("--repo", default=d if suppress_defaults else ".", help="Path to repository root.")
    parser.add_argument("--operator", default=d, help="Maintainer login (K0V4C or TeodorDjelic).")
    parser.add_argument(
        "--mode",
        choices=("disabled", "shadow", "live"),
        default=d,
        help="Explicit runtime mode (default: disabled).",
    )
    parser.add_argument(
        "--allow-shadow",
        action="store_true",
        default=d if suppress_defaults else False,
        help="Allow read-only shadow mode when operator.enabled is false.",
    )
    parser.add_argument("--state-dir", default=d, help="Override local operator state directory.")
    parser.add_argument("--gh-bin", default=d if suppress_defaults else "gh", help="Path to gh executable.")
    parser.add_argument("--remote", default=d if suppress_defaults else "origin", help="Git remote name.")
    parser.add_argument("--session-db", default=d, help="Override Copilot session-store SQLite DB path.")
    parser.add_argument("--gate-evidence-dir", default=d, help="Directory of trusted pinned gate evidence JSON files.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m factory.operator",
        description="Disabled-by-default two-maintainer operator CLI for Erwin (#100).",
    )
    _add_common_args(parser, suppress_defaults=False)

    sub = parser.add_subparsers(dest="command")

    status_p = sub.add_parser("status", help="Print effective operator posture and exit.")
    _add_common_args(status_p, suppress_defaults=True)

    tick_p = sub.add_parser("tick", help="Run one finite reconciliation or targeted wake cycle.")
    _add_common_args(tick_p, suppress_defaults=True)
    tick_p.add_argument("--once", action="store_true", default=True, help="Run a single finite cycle and exit.")
    tick_p.add_argument("--receiver-url", default=None, help="Authenticated loopback/HTTPS receiver base URL.")
    tick_p.add_argument(
        "--receiver-token-file",
        default=None,
        help="Path to private file containing the per-maintainer receiver bearer token (never pass tokens via argv).",
    )
    tick_p.add_argument(
        "--wait-seconds",
        type=float,
        default=0.0,
        help="Bounded wait seconds (0..30) for a matching wake event before returning.",
    )
    tick_p.add_argument("--wake-json", default=None, help="Direct wake envelope JSON for offline targeted runs.")

    comp_p = sub.add_parser("complete-handoff", help="Complete a durable leased session worker handoff.")
    _add_common_args(comp_p, suppress_defaults=True)
    comp_p.add_argument("--handoff-id", required=True, help="Leased handoff ID returned by tick.")
    comp_p.add_argument("--result-json", default=None, help="Formal result JSON string.")
    comp_p.add_argument("--result-file", default=None, help="Path to formal result JSON file.")

    stop_p = sub.add_parser("stop", help="Write atomic cooperative stop sentinel.")
    _add_common_args(stop_p, suppress_defaults=True)
    stop_p.add_argument("--reason", default="operator_stop", help="Stop reason.")

    srv_p = sub.add_parser("serve-receiver", help="Run bounded loopback webhook receiver (disabled by default).")
    _add_common_args(srv_p, suppress_defaults=True)
    srv_p.add_argument("--host", default="127.0.0.1", help="Bind host (loopback only by default).")
    srv_p.add_argument("--port", type=int, default=0, help="Bind port (0 = ephemeral loopback port).")
    srv_p.add_argument("--max-requests", type=int, default=16, help="Bounded max HTTP requests before exit.")
    srv_p.add_argument("--duration-seconds", type=float, default=30.0, help="Bounded server lifetime in seconds.")
    srv_p.add_argument("--db-path", default=None, help="SQLite WAL path for receiver queue.")
    srv_p.add_argument("--secret-file", default=None, help="Path to webhook HMAC secret file.")
    srv_p.add_argument("--tokens-file", default=None, help="Path to JSON mapping operator -> bearer token.")
    srv_p.add_argument("--ready-file", default=None, help="Atomic JSON file written once bound (host, port).")
    srv_p.add_argument("--allow-non-loopback", action="store_true", help="Explicitly permit non-loopback bind.")

    rc_p = sub.add_parser("render-comment", help="Render and validate an operator comment from JSON.")
    _add_common_args(rc_p, suppress_defaults=True)
    rc_p.add_argument("--json", dest="raw_json", default=None, help="Inline JSON payload instead of stdin.")

    rec_p = sub.add_parser("reconcile-comments", help="Extract hidden/legacy reply targets from raw comment text.")
    _add_common_args(rec_p, suppress_defaults=True)
    rec_p.add_argument("--text", default=None, help="Raw comment markdown text.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cmd = args.command or "status"

    if cmd == "render-comment":
        raw = args.raw_json if args.raw_json is not None else sys.stdin.read()
        data = json.loads(raw)
        spec = OperatorComment(
            lead=data["lead"],
            maintainer=data["maintainer"],
            required_edits=tuple(data.get("required_edits") or ()),
            optional_suggestions=tuple(data.get("optional_suggestions") or ()),
            next_actor=data.get("next_actor"),
            next_action=data.get("next_action"),
            reply_target_ids=tuple(data.get("reply_target_ids") or ()),
            is_inline_reply=bool(data.get("is_inline_reply", False)),
            verified_approval_state=data.get("verified_approval_state"),
        )
        print(render_operator_comment(spec))
        return 0

    if cmd == "reconcile-comments":
        text = args.text if args.text is not None else sys.stdin.read()
        print(json.dumps({"targets": extract_reply_targets(text)}, sort_keys=True))
        return 0

    state_dir = Path(args.state_dir) if args.state_dir else None
    cfg = load_operator_config(
        Path(args.repo),
        operator_login=args.operator,
        mode_override=args.mode,
        allow_shadow=bool(args.allow_shadow),
        state_dir_override=state_dir,
    )
    if args.session_db:
        cfg = replace(cfg, session_db_path=Path(args.session_db).expanduser().resolve())

    if cmd == "stop":
        journal = LocalOperatorJournal(cfg.state_dir)
        sentinel = journal.write_stop_sentinel(reason=args.reason)
        print(json.dumps({"status": "stop_requested", "sentinel": str(sentinel)}, sort_keys=True))
        return 0

    if cmd in {"status", "tick", "serve-receiver"} and cfg.mode == "disabled":
        print(
            json.dumps(
                {"mode": "disabled", "enabled": False, "writes": 0, "dispatches": 0, "actions": []},
                sort_keys=True,
            )
        )
        return 0

    if cmd == "status":
        print(
            json.dumps(
                {
                    "mode": cfg.mode,
                    "enabled": cfg.enabled,
                    "operator": cfg.operator,
                    "peer": cfg.peer,
                    "repo": cfg.repo,
                    "reconcile_interval_seconds": cfg.reconcile_interval_seconds,
                    "trusted_owners": list(DEFAULT_TRUSTED_OWNERS),
                },
                sort_keys=True,
            )
        )
        return 0

    if cmd == "serve-receiver":
        if not args.secret_file or not args.tokens_file:
            print(
                json.dumps(
                    {"status": "error", "reason": "serve-receiver requires --secret-file and --tokens-file"},
                    sort_keys=True,
                )
            )
            return 2
        secret = Path(args.secret_file).read_bytes().strip()
        tokens = json.loads(Path(args.tokens_file).read_text(encoding="utf-8"))
        db_path = Path(args.db_path) if args.db_path else (cfg.state_dir / "receiver.sqlite3")
        store = WebhookReceiverStore(db_path)
        server = ReceiverHTTPServer(
            host=args.host,
            port=args.port,
            store=store,
            webhook_secret=secret,
            expected_repo=cfg.repo,
            operator_tokens=tokens,
            max_body_bytes=cfg.max_body_bytes,
            max_requests=args.max_requests,
            enabled=cfg.enabled,
            allow_non_loopback=bool(args.allow_non_loopback),
        )
        try:
            bound_host, bound_port = server.server_address[0], server.server_address[1]
            if args.ready_file:
                atomic_write_json(Path(args.ready_file), {"host": bound_host, "port": bound_port})
            handled = server.serve_bounded(duration_seconds=args.duration_seconds)
            print(
                json.dumps(
                    {"status": "completed", "host": bound_host, "port": bound_port, "handled_requests": handled},
                    sort_keys=True,
                )
            )
            return 0
        finally:
            server.server_close()

    if cmd == "tick":
        gh_client = SubprocessGitHubClient(cfg.repo, gh_executable=args.gh_bin)
        shared_store = GitRefSharedStateStore(cfg.repo_root, remote=args.remote)
        gate_provider = (
            TrustedPinnedGateProvider(Path(args.gate_evidence_dir), expected_repo=cfg.repo)
            if args.gate_evidence_dir
            else None
        )
        coord = OperatorCoordinator(
            cfg,
            github_client=gh_client,
            shared_state=shared_store,
            gate_results_provider=gate_provider,
            remote=args.remote,
        )

        pull_client: ReceiverPullClient | None = None
        wake: dict[str, Any] | None = None
        if args.wake_json:
            wake = json.loads(args.wake_json)
        elif args.receiver_url:
            if not args.receiver_token_file:
                print(
                    json.dumps(
                        {"status": "error", "reason": "--receiver-token-file required with --receiver-url"}
                    )
                )
                return 2
            token_text = Path(args.receiver_token_file).read_text(encoding="utf-8").strip()
            pull_client = ReceiverPullClient(args.receiver_url, token_text)
            wake = pull_client.poll_next(wait_seconds=args.wait_seconds)
            if wake is None:
                print(
                    json.dumps(
                        {
                            "mode": cfg.mode,
                            "enabled": cfg.enabled,
                            "operator": cfg.operator,
                            "wake_polled": False,
                            "writes": 0,
                            "dispatches": 0,
                            "actions": [],
                        },
                        sort_keys=True,
                    )
                )
                return 0

        try:
            result = coord.tick(once=True, wake=wake)
        except CanonicalReadError as exc:
            print(json.dumps({"status": "error", "reason": str(exc), "writes": 0}, sort_keys=True))
            return 1

        if pull_client is not None and wake is not None:
            ack_res = pull_client.ack(wake["wake_id"], revision=int(wake["revision"]))
            result["wake_ack"] = ack_res
        print(json.dumps(result, sort_keys=True))
        return 0

    if cmd == "complete-handoff":
        if args.result_file:
            raw_res = Path(args.result_file).read_text(encoding="utf-8")
        elif args.result_json:
            raw_res = args.result_json
        else:
            raw_res = sys.stdin.read()
        result_payload = json.loads(raw_res)
        gh_client = SubprocessGitHubClient(cfg.repo, gh_executable=args.gh_bin)
        shared_store = GitRefSharedStateStore(cfg.repo_root, remote=args.remote)
        gate_provider = (
            TrustedPinnedGateProvider(Path(args.gate_evidence_dir), expected_repo=cfg.repo)
            if args.gate_evidence_dir
            else None
        )
        coord = OperatorCoordinator(
            cfg,
            github_client=gh_client,
            shared_state=shared_store,
            gate_results_provider=gate_provider,
            remote=args.remote,
        )
        try:
            out = coord.complete_handoff(args.handoff_id, result_payload)
        except CanonicalReadError as exc:
            print(json.dumps({"status": "error", "reason": str(exc), "writes": 0}, sort_keys=True))
            return 1
        print(json.dumps(out, sort_keys=True))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

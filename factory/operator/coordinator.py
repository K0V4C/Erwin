"""One bounded coordination pass. Workers prepare results; only this owner applies effects."""

import random
import subprocess
import uuid
from dataclasses import asdict, replace
from datetime import datetime, timezone

from . import gates, slack
from .comments import reconcile_comment_targets
from .config import file_lock, load_config, normalize_owner, require_cutover, resolve_me_and_peer
from .github_client import CanonicalReadError, OID_RE, TickBudgetExhaustedError
from .host import LandingChanged, WorkerFailed, WriteNotSent
from .observer import (ObserverStore, ShadowObserver, evaluate_ci_terminal_pass,
                       evaluate_issue_trust, evaluate_trust_and_holds)
from .state import Conflict, Journal, SharedPrRecord, matching_admission
from .writer import (BlockedEffects, LIGHT, NEON, OperatorComment, WriteBlockedError,
                     budget_ok, council, panel, render_operator_comment)


class OperatorCoordinator:
    def __init__(self, config, reads, claims, *, shared=None, effects=None, clock=None,
                 summary=None, rng=None, raw=None):
        self.cfg, self.reads, self.claims = config, reads, claims
        self.me = config.operator
        self.live = config.mode == "live" and config.enabled is True
        self.shared = shared
        self.effects = effects if self.live and effects else BlockedEffects()
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.summary, self.rng = summary, rng or random.Random()
        self.raw = raw
        self.board = None

    def now(self):
        return int(self.clock().timestamp())

    def authenticate(self):
        if (normalize_owner(self.reads.get_authenticated_login()) != self.me
                or resolve_me_and_peer(self.me)[1] != self.cfg.peer or self.cfg.repo != "K0V4C/Erwin"):
            raise WriteBlockedError("owner mismatch")

    def tick(self, *, pull_client=None, wait_seconds=0, wake_response=None, freed=False,
             completion=None, extension=None, sweep=False, acknowledge=None, resume_build=None, build_deadline=None):
        if self.cfg.mode == "disabled":
            return {"mode": "disabled", "enabled": False, "writes": 0, "actions": []}
        if extension is not None and (type(extension) is not int or extension <= 0):
            raise ValueError("positive extension PR required")
        if resume_build is not None or build_deadline is not None:
            if (not self.live or not (resume_build or build_deadline)
                    or (resume_build is not None and build_deadline is not None)
                    or extension is not None or completion or acknowledge or freed or sweep or pull_client or wake_response):
                raise ValueError("build control requires one live token and no other operation")
        if self.live and (not self.shared or isinstance(self.effects, BlockedEffects)):
            raise WriteBlockedError("shared authority and owner effect adapter required")
        if not self.live and (extension or completion or acknowledge or resume_build):
            raise WriteBlockedError("live coordination required")
        directory = self.cfg.state_dir / ("writer" if self.live else "planner")
        self.store = ObserverStore(directory, max_db_bytes=self.cfg.max_db_bytes)
        self.actions = []
        self.board = None
        self.slack_states = {}
        with file_lock(directory / "coordination.lock"):
            self.store.ensure_identity(self.cfg.repo, self.me)
            self.journal = Journal(directory)
            if self.store.is_stop_requested():
                self.store.clear_stop_sentinel()
                return {"mode": self.cfg.mode, "stopped": True, "writes": 0}
            if self.live and self.raw is None:
                self.raw = load_config(self.cfg.repo_root)
            if self.live:
                try:
                    require_cutover(self.cfg.repo_root)
                except ValueError as exc:
                    raise WriteBlockedError("operator cutover required") from exc
                self.board = slack.Board(self.cfg.repo_root, self.me)
            result = {"mode": self.cfg.mode, "planned_actions": self.actions, "live_queue_acked": False}
            if not self.live:
                result["writes"] = 0
            try:
                if build_deadline:
                    self.reads.reset_tick_budget()
                    self.authenticate()
                    result.update(self.active_deadline(build_deadline))
                elif resume_build:
                    self.reads.reset_tick_budget()
                    self.authenticate()
                    self.resume_build(resume_build)
                    result["reacquired"] = True
                elif acknowledge:
                    self.reads.reset_tick_budget()
                    self.authenticate()
                    result["accepted"] = self.acknowledge(acknowledge)
                elif extension:
                    self.reads.reset_tick_budget()
                    self.authenticate()
                    self.extend(extension)
                else:
                    self.run(result, pull_client, wait_seconds, wake_response, freed, completion, sweep)
            except TickBudgetExhaustedError:
                result["deferred"] = "read_budget"
            if self.board:
                result["slack"] = self.board.status()
            result["api_requests_used"] = self.reads.requests_used
            return result

    def acknowledge(self, token):
        if self.journal.get("ack:" + token):
            return self.journal.acknowledge(token)
        intent = self.journal.get("intent:" + token, {})
        delivery = intent.get("request") if intent.get("stage") == "waiting" else self.journal.get("delivery:" + token)
        if not delivery or delivery["deadline_at"] <= self.now():
            raise ValueError("unknown delivery")
        _, slots = self.shared.read("capacity")
        if (intent.get("stage") not in ("building", "waiting") or intent["lease"]["owner"] != self.me
                or (slots or {}).get(token) != intent["lease"]):
            raise Conflict("delivery no longer reserved")
        if delivery.get("lane") == "factory_rework":
            pr, _, record = self.refresh(intent["item"])
            if (self.feedback(pr, record)[0] != delivery["targets"]
                    or self.effects.rework_job(pr, record) != intent["intake"]):
                raise Conflict("factory rework inputs changed")
        return self.journal.acknowledge(token)

    def active_deadline(self, token):
        intent = self.journal.get("intent:" + token)
        _, slots = self.shared.read("capacity")
        if (not intent or intent["stage"] != "building" or intent["lease"]["owner"] != self.me
                or not self.journal.get("ack:" + token) or (slots or {}).get(token) != intent["lease"]):
            raise WriteBlockedError("no active build custody")
        event = intent["intake"]
        status = self.effects.build_status(event)
        if (status["branch"] != intent["lease"]["branch"]
                or not self.effects.local_claim(event["issue"], event["claim_sha"], event["job_id"], event["run"])):
            raise WriteBlockedError("active build claim changed")
        number = status.get("pr_number")
        deadline = self.verified_deadline(intent, number, bind=True)
        return dict(job_id=event["job_id"], issue=event["issue"], claim_sha=event["claim_sha"],
                    run=event["run"], pr_number=number, deadline_at=deadline)

    def verified_deadline(self, intent, number, *, bind=False):
        event = intent["intake"]
        admission = matching_admission(self.shared, event["issue"], event["claim_sha"], intent["lease"]["branch"])
        if (not admission or admission["run"] != event["run"] or admission["writer_owner"] != self.me
                or admission["job"] != event["job_id"]):
            raise WriteBlockedError("parked admission changed")
        deadline = admission["clock"]["deadline_at"]
        if intent.get("rework") and number != intent["rework"]["number"]:
            raise WriteBlockedError("bound PR changed")
        if number is not None:
            if type(number) is not int or number <= 0:
                raise WriteBlockedError("parked PR changed")
            pr = self.reads.get_pr_bundle(number)
            identity = (self.me, event["claim_sha"], event["issue"])
            if pr.number != number or pr.head_ref != intent["lease"]["branch"] or self.identity(pr) != identity:
                raise WriteBlockedError("unverified bound PR")
            _, record = self.shared.read(f"pr-{number}")
            if record is None and bind:
                _, bound = self.record(pr, identity)
                record = asdict(bound)
            if (not record or record["number"] != number
                    or (record["writer_owner"], record["claim_sha"], record["issue_number"]) != identity
                    or record["admitted_at"] != admission["clock"]["admitted_at"]
                    or record["stall"] or record["merge_intent"]):
                raise WriteBlockedError("unverified parked PR")
            deadline = record["deadline_at"]
        return deadline

    def resume_build(self, token):
        intent = self.journal.get("intent:" + token)
        if not intent or intent["stage"] not in ("parked", "unlaunched") or intent["lease"]["owner"] != self.me:
            raise WriteBlockedError("no verified parked job")
        event = intent["intake"]
        retry = intent["stage"] == "unlaunched"
        number = intent.get("rework", {}).get("number")
        if retry:
            if not self.effects.unlaunched(token, intent["delivery"]["lane"], event["job_id"]):
                raise WriteBlockedError("non-launch not proven")
            if number is None:
                issue = self.reads.get_issue(event["issue"])
                if (not self.effects.admitted(event) or issue.number != event["issue"] or issue.is_pull_request
                        or issue.state != "OPEN" or normalize_owner(issue.author) != intent["delivery"]["author"]
                        or set(issue.labels).intersection(gates.HOLDS | {"suspicious", "factory:needs-info"})):
                    raise WriteBlockedError("unverified intake")
            else:
                pr, _, record = self.refresh(intent["item"])
                if (self.feedback(pr, record)[0] != intent["rework"]["targets"]
                        or self.effects.rework_job(pr, record) != event):
                    raise WriteBlockedError("rework changed")
        else:
            proof = self.effects.pause_proof(token, event)
            if not proof or proof[:len(intent["pause"])] != intent["pause"]:
                raise WriteBlockedError("parked checkpoint changed")
            if len(proof) > 2:
                number = proof[2]
        deadline = self.verified_deadline(intent, number)
        if deadline <= self.now():
            raise WriteBlockedError("parked job changed or expired")
        self.require_budget()
        oid, slots = self.shared.read("capacity")
        next_token = uuid.uuid4().hex if retry else token
        updated = gates.reserve(slots or {}, next_token, intent["lease"])
        if updated is None:
            raise WriteBlockedError("builder capacity unavailable")
        if retry:
            intent.update(stage="redelivering", next_token=next_token, deadline=deadline)
        else:
            intent["stage"] = "reacquiring"
        self.save(intent)
        self.shared.cas("capacity", oid, updated)
        if retry:
            self.redeliver(intent)
            return
        intent["stage"] = "building"
        self.save(intent)

    def redeliver(self, intent):
        old = intent["token"]
        intent.update(stage="building", token=intent.pop("next_token"))
        delivery = dict(intent["delivery"], token=intent["token"], deadline_at=intent.pop("deadline"))
        intent["delivery"] = delivery
        if "rework" in intent:
            intent["rework"] = delivery
        self.journal.redeliver(old, intent, delivery)

    def run(self, result, pull, wait, wake, freed, completion, sweep):
        runs = self.store.get_unflushed_runs()
        batch = self.journal.get("batch", {})
        if not runs and not completion and not freed and not batch.get("ready") and not self.journal.get("queue"):
            observer = ShadowObserver(replace(self.cfg, mode="shadow", state_dir=self.store.state_dir),
                                      github_client=self.reads, store=self.store,
                                      claims_reader=self.claims, clock=self.clock)
            observed = observer.observe(pull_client=pull, wait_seconds=wait, wake_response=wake,
                                        force_sweep=sweep or (pull is None and wake is None), auto_flush=False)
            result["sweep_ran"] = observed["sweep_ran"]
            if observed.get("stopped"):
                result["stopped"] = True
                return
            runs = self.store.get_unflushed_runs()
        else:
            self.reads.reset_tick_budget()
        pending = self.journal.pending() if self.live else []
        active = self.board.db.get("active", []) if self.board and result.get("sweep_ran") and not pending else []
        if not (runs or pending or completion or freed or batch or self.journal.get("queue") or active):
            return
        self.authenticate()
        if self.live:
            matched = False
            for key, intent in pending:
                if completion is None or completion == intent["token"]:
                    matched = True
                    self.recover(key, intent, complete=bool(completion))
                    if completion and self.journal.get(key) is None:
                        freed = True
            if completion and self.journal.get("unlaunched:" + completion):
                result["unlaunched"] = completion
                return
            if completion and not matched:
                raise ValueError("unknown handoff")
        if completion and not freed:
            return
        targets = [tuple(t) for t in batch.get("targets", [])]
        targets.extend((row["target_kind"], row["number"]) for _, rows in runs for row in rows)
        partial = self.store.get_pending_sweep() is not None
        sweep_at = self.store.get_last_sweep_at()
        scan = (batch.get("scan", False) or freed or
                bool(sweep_at and sweep_at != self.journal.get("planned_sweep")))
        if freed:
            opened = self.reads.list_open_prs()
            targets.extend(("pr", n) for n in opened)
            self.slack_states.update(dict.fromkeys(opened, True))
            targets.extend(("issue", i.number) for i in self.reads.list_open_issues())
        targets = list(dict.fromkeys(targets))
        if self.board and not self.store.is_stop_requested():
            states = {}
            for n in {n for kind, n in targets if kind == "pr"} | set(self.board.db.get("active", [])):
                observed = self.store.get_target_state(f"{self.cfg.repo}:pr:{n}")
                if observed is not None:
                    states[n] = not observed["pr_closed"]
            states.update(self.slack_states)
            if states and budget_ok(self.cfg.repo_root, self.raw, self.clock().date().isoformat(), self.summary):
                self.board.sync(states)
                for n in active:
                    if states.get(n) and ("pr", n) not in targets and self.board.db.get(str(n), {}).get("in"):
                        targets.append(("pr", n))
        batch = dict(ready=not partial, scan=scan, targets=targets, offset=batch.get("offset", 0))
        if runs or freed or targets:
            # Transfer routing only. Do not choose the peer slot until all pages are known.
            self.journal.put("batch", batch)
            self.store.mark_runs_flushed([rid for rid, _ in runs])
        if partial:
            return
        # Persist only routing data. Never trust an observation as authority for an effect.
        queue = self.journal.get("queue", [])
        seen = {item["target"] for item in queue}
        for index in range(batch["offset"], len(targets)):
            kind, number = targets[index]
            key = f"{kind}-{number}"
            if key in seen:
                continue
            if self.store.is_stop_requested():
                self.journal.put("batch", dict(batch, offset=index))
                return
            try:
                item = self.plan(kind, number, key)
            except CanonicalReadError:
                # The queue coalesces eligible issues, so it cannot identify the first unfinished row.
                self.journal.put("batch", dict(batch, offset=index))
                raise
            except Conflict:
                item = dict(target=key, number=number, lane="defer", priority=0, order=[number])
            if item["lane"] == "build":
                # A targeted wake cannot authorize the dispatcher's unrelated queue choice.
                if not scan or "queue" in seen:
                    continue
                seen.add("queue")
                item["scan"] = gates.digest(sorted(n for kind, n in targets if kind == "issue"))
                item["cycle"] = uuid.uuid4().hex
            queue.append(item)
            self.journal.put("queue", queue)
        if scan and sweep_at:
            self.journal.put("planned_sweep", sweep_at)
        self.journal.put("batch", None)
        queue.sort(key=lambda item: (item["priority"], item["order"]))
        counts = {"review": 1, "fix": 2, "build": 1, "merge": 1}
        while queue and not self.store.is_stop_requested():
            item = queue[0]
            lane = item["lane"]
            if lane != "skip" and counts.get(lane, 1):
                self.actions.append(item)
                if self.live and lane != "defer":
                    try:
                        self.execute(item)
                    except Conflict:
                        item["blocked"] = "stale authority"
                if lane in counts and (lane == "build" or not item.get("blocked")):
                    counts[lane] -= 1
                if not counts["fix"]:
                    counts["build"] = 0
            queue.pop(0)
            self.journal.put("queue", queue or None)

    def identity(self, pr):
        verifier = self.effects.verify_claim if self.live else getattr(self.shared, "verify_claim", lambda *_: None)
        return gates.ownership(pr, self.claims(), verifier)

    def extend(self, number):
        pr = self.reads.get_pr_bundle(number)
        identity = self.identity(pr)
        if not identity or identity[0] != self.cfg.peer:
            raise WriteBlockedError("only the independent peer may grant an extension")
        rev, record = self.record(pr, identity)
        target = f"pr-{number}"
        if record.peer_extension:
            self.flag(target, ["factory:needs-human"])
            return
        updated = gates.extend(record, pr, self.me, self.now())
        if self.reads.get_pr_bundle(number) != pr or self.identity(pr) != identity:
            raise Conflict("extension inputs changed")
        self.shared.cas(target, rev, asdict(updated))
        self.actions.append({"lane": "extension", "deadline_at": updated.deadline_at})

    def record(self, pr, identity):
        key = f"pr-{pr.number}"
        oid, data = self.shared.read(key) if self.shared else (None, None)
        if data is not None:
            record = SharedPrRecord(**data)
            if (record.number != pr.number or
                    (record.writer_owner, record.claim_sha, record.issue_number) != identity):
                raise Conflict("ownership changed")
            return oid, record
        issue = identity[2]
        clock = gates.admission(self.now(), gates.size_class(pr.labels, "small"))
        if issue:
            _, admitted = self.shared.read(f"issue-{issue}")
            if (not admitted or admitted["writer_owner"] != identity[0]
                    or admitted.get("claim_sha") != identity[1]):
                raise Conflict("missing admission")
            clock = admitted["clock"]
        record = gates.bind(pr, identity, clock)
        if self.live:
            oid = self.shared.cas(key, None, asdict(record))
        return oid, record

    def plan(self, kind, number, key):
        def item(lane, priority=9, order=None, **extra):
            return dict(target=key, number=number, actor=self.me, lane=lane, priority=priority,
                        order=order or [number], **extra)

        if kind == "issue":
            issue = self.reads.get_issue(number)
            trust = evaluate_issue_trust(issue, active_claimed_issues=self.claims())
            if trust.status == "SUSPICIOUS_ISSUE":
                return item("hold", 0)
            if trust.eligible:
                return dict(target="queue", number=None, actor=self.me, lane="build", priority=4, order=[0])
            return item("skip")
        pr = self.reads.get_pr_bundle(number)
        if pr.state != "OPEN":
            return item("skip")
        identity = self.identity(pr)
        if not identity:
            return item("hold", 0)
        _, record = self.record(pr, identity)
        owner = record.writer_owner
        if record.stall or record.merge_intent:
            if self.live and record.stall and "status:blocked" not in pr.labels:
                self.flag(key, ["status:blocked"])
            return item("skip")
        if evaluate_trust_and_holds(pr).outsider_comment_ids:
            if self.live:
                self.flag(key, ["suspicious_comment"])
            else:
                self.actions.append({"lane": "suspicious_comment", "target": key})
        common = dict(pin=gates.pin(pr), branch=pr.head_ref, owner=owner)
        if self.live and owner != self.me and not self.ordered_responses(pr, record):
            return item("defer", 3, blocked="verification_blocked", **common)
        pending, answers = self.feedback(pr, record)
        eligible = gates.landing_candidate(pr, record, owner, identity)
        if eligible and not record.claim_sha and not getattr(self.effects, "supports_unclaimed_landing", False):
            if self.now() < record.deadline_at:
                return item("defer", 1, blocked="no base-pinned unclaimed landing", **common)
            eligible = False
        if owner == self.me and eligible:
            return item("merge", 1, deadline=record.deadline_at, **common)
        if self.now() >= record.deadline_at:
            if owner != self.me and eligible:
                return item("skip")
            return item("stall", 0, **common)
        if gates.HOLDS.intersection(pr.labels):
            return item("skip")
        if owner == self.me:
            roots = gates.blocking_threads(pr, owner)
            if not pending:
                topics = self.topics(pr, record)
                if topics:
                    target = next(iter(topics))
                    pending = {target: topics[target]}
                    common.update(discussion=True, verified=self.verified_topic(pr, record, pending))
            if any(type(roots[k]) is not int or roots[k] <= 0 for k in pending.keys() & roots.keys()):
                return item("defer", 2, blocked="missing inline root", **common)
            if pending:
                common["roots"] = {k: roots[k] for k in pending.keys() & roots.keys()}
            return item("fix", 2, pending=pending, **common) if pending else item("skip")
        if not gates.green(pr):
            return item("skip")
        if self.board and any(r["pin"] == gates.pin(pr) and pending.get(k) == r["version"]
                              for k, r in (record.responses or {}).items()):
            return item("defer", 3, blocked="awaiting Slack response", **common)
        evidence = record.council_evidence or {}
        same = evidence.get("pin") == gates.pin(pr)
        if same and (not gates.clean_evidence(pr, record) or pending or not answers
                     or answers == evidence.get("accepted")):
            return item("skip")
        ci = evaluate_ci_terminal_pass(pr.checks, pr.head_sha, pr.required_check_names)
        return item("review", 3, [ci.ci_green_at or pr.created_at, pr.created_at, number],
                    answers=answers if same else None, **common)

    def ordered_responses(self, pr, record, review=None):
        fixed = {k: r for k, r in (record.responses or {}).items()
                 if r["kind"] == "fixed" and r["pin"] == gates.pin(pr)}
        if not fixed:
            return True
        evidence = record.council_evidence or {}
        if review is None and evidence.get("pin") == gates.pin(pr):
            review = next((r for r in pr.reviews if r.id == evidence.get("review_id")
                           and r.commit_id == pr.head_sha and normalize_owner(r.author) == self.me), None)
            if not review:
                return False
        updated = {}
        gates.feedback(pr, record.writer_owner, updated=updated)
        if self.board:
            row = self.board.db.get(str(pr.number), {})
            for k, receipt in fixed.items():
                if k.startswith("slack:") and receipt["version"] in row.get("sent", {}):
                    origin = row["receipts"][receipt["version"]]
                    if (origin["target"] == k[6:] and origin["sha"] == receipt["previous"]
                            and origin.get("discussion")):
                        updated[k] = (receipt["version"], slack.slack_time(row["sent"][receipt["version"]]))
        try:
            push = slack.verified_push_event(self.effects.api, "refs/heads/" + pr.head_ref,
                                             next(iter(fixed.values()))["previous"], pr.head_sha, record.writer_owner)
            return bool(push and all(r["previous"] == push["payload"]["before"]
                                     and updated[k][0] == r["version"]
                                     and slack.ordered_fix(updated[k][1], push["created_at"],
                                                           None if review is None else review.submitted_at or "")
                                     for k, r in fixed.items()))
        except TickBudgetExhaustedError:
            raise
        except (KeyError, TypeError, RuntimeError, OSError, subprocess.SubprocessError):
            return False

    def topics(self, pr, record):
        evidence = record.council_evidence or {}
        if (not self.board or not gates.green(pr) or not gates.clean_evidence(pr, record)
                or not evidence.get("topics")):
            return {}
        decision = gates.active_review(pr, self.cfg.peer)
        if decision and decision.commit_id == pr.head_sha and decision.state == "CHANGES_REQUESTED":
            return {}
        version = slack.binding(pr.number, record.writer_owner, pr.head_ref, gates.pin(pr))
        topics = {}
        for msg in self.board.context(pr.number, pr.head_sha):
            target = "slack:" + msg["target"]
            key = gates.digest(msg)
            if (msg.get("discussion") and msg["kind"] in ("question", "finding") and msg["version"] == version
                    and evidence["topics"].get(target) == key
                    and (record.responses or {}).get(target, {}).get("version") != key):
                topics[target] = key
        return topics

    def verified_topic(self, pr, record, pending):
        snapshot = gates.snapshot(pr, record.writer_owner)
        return not record.claim_sha and self.journal.get("verified:" + gates.digest(pending)) == snapshot

    def feedback(self, pr, record):
        # Only a verified writer effect can create a shared receipt. Chat alone never clears a target.
        received = {}
        if self.board and record.responses:
            messages = {gates.digest(msg) for msg in self.board.context(pr.number, pr.head_sha)}
            for target, receipt in record.responses.items():
                key = receipt["message"]
                if receipt["kind"] != "manual" and (record.writer_owner == self.me or key in messages):
                    received[target] = receipt
        pending, answers = gates.feedback(pr, record.writer_owner, received)
        evidence = record.council_evidence or {}
        if record.writer_owner != self.me and evidence.get("pin") == gates.pin(pr):
            for target, version in evidence.get("topics", {}).items():
                receipt = received.get(target)
                if receipt and receipt["version"] == version and receipt["pin"] == gates.pin(pr):
                    answers[target] = gates.digest(receipt)
                else:
                    pending[target] = version
        return pending, answers

    def flag(self, target, labels):
        key = "flag:" + target + str(labels)
        if not self.journal.get(key):
            self.authenticate()
            self.effects.flag(target, labels)
            self.journal.put(key, True)
            return True
        return False

    def execute(self, item):
        lane, target, n = item["lane"], item["target"], item["number"]
        if lane == "stall":
            # A deadline is a status change, not a transfer of worker custody.
            self.authenticate()
            pr, rev, record = self.refresh(item)
            if self.now() >= record.deadline_at and not (
                    (record.claim_sha or getattr(self.effects, "supports_unclaimed_landing", False))
                    and gates.landing_candidate(pr, record, record.writer_owner, self.identity(pr))
                    and not item.get("failed_proof")):
                self.stall(target, rev, record)
            return
        if lane == "hold":
            if target.startswith("issue-"):
                if evaluate_issue_trust(self.reads.get_issue(n)).status == "SUSPICIOUS_ISSUE":
                    self.flag(target, ["suspicious", "factory:needs-human"])
            else:
                pr = self.reads.get_pr_bundle(n)
                if pr.state == "OPEN" and not self.identity(pr):
                    labels = ["factory:needs-human"]
                    if not normalize_owner(pr.author):
                        labels.insert(0, "suspicious")
                    self.flag(target, labels)
            return
        if lane == "build" and getattr(self.effects, "owner_only", False) is not True:
            item["blocked"] = "guarded dispatcher unavailable"
            return
        key = "action:" + gates.digest({k: v for k, v in item.items()
                                       if k not in ("order", "priority", "deadline", "cycle")})
        state = self.journal.get(key, {})
        if (state.get("status") in ("active", "escalated") or state.get("due", 0) > self.now()
                or (state.get("status") == "done" and (lane != "build" or state.get("cycle") == item.get("cycle")))):
            if lane == "merge" and self.now() >= item["deadline"] and state["status"] in ("failed", "escalated"):
                return self.execute(dict(item, lane="stall", failed_proof=True))
            item["blocked"] = state["status"]
            return
        oid, slots = self.shared.read("capacity")
        token = uuid.uuid4().hex
        lease = dict(owner=self.me, target="queue" if lane == "build" else target,
                     lane=lane, branch=item.get("branch"))
        updated = gates.reserve(slots or {}, token, lease)
        if updated is None:
            item["blocked"] = "capacity"
            return
        intent = dict(token=token, lease=lease, key=key, number=None if lane == "build" else n, stage="reserved",
                      attempts=state.get("attempts", 0), pin=item.get("pin"), cycle=item.get("cycle"))
        self.save(intent)
        self.shared.cas("capacity", oid, updated)
        try:
            self.authenticate()
            if lane == "build":
                self.admit(intent)
            else:
                pr, rev, record = self.refresh(item)
                if lane == "merge":
                    try:
                        self.merge(intent, pr, rev, record)
                    finally:
                        if (intent["stage"] in ("reserved", "checking") and self.now() >= record.deadline_at):
                            self.stall(target, rev, record)
                elif self.now() < record.deadline_at:
                    if lane == "review":
                        self.review(intent, item, pr, record)
                    else:
                        self.fix(intent, item, pr, record)
        except (TickBudgetExhaustedError, CanonicalReadError, Conflict):
            raise
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
            item["blocked"] = type(exc).__name__
        finally:
            if intent["stage"] == "checking":
                self.finish(intent, "failed")
            if intent["stage"] in ("reserved", "working"):
                self.finish(intent, "failed" if intent["stage"] == "working" else "deferred")
        if intent["stage"] == "effect":
            self.recover("intent:" + token, intent)

    def stall(self, target, rev, record):
        stall = dict(blocked_since=self.now(), reason="Admission deadline elapsed",
                     category="timebox_expired", next_action="Review remaining blockers and split the work",
                     responsible_party=record.writer_owner)
        self.shared.cas(target, rev, asdict(replace(record, stall=stall)))
        self.flag(target, ["status:blocked"])

    def proof(self, intent, pr):
        if intent["stage"] == "reserved":
            intent.update(stage="checking", attempts=intent["attempts"] + 1)
            self.save(intent)
        proof = self.effects.proof(pr)
        if proof["pin"] != gates.pin(pr) or not isinstance(proof["surfaces"], (list, tuple)):
            raise WriteBlockedError("invalid proof")
        return proof

    def refresh(self, item):
        pr = self.reads.get_pr_bundle(item["number"])
        identity = self.identity(pr)
        if (not identity or identity[0] != item["owner"] or gates.pin(pr) != item["pin"]
                or pr.head_ref != item["branch"] or self.store.is_stop_requested()):
            raise Conflict("stale PR")
        rev, record = self.record(pr, identity)
        if record.stall or record.merge_intent or (item["lane"] != "stall" and gates.HOLDS.intersection(pr.labels)):
            raise Conflict("held PR")
        self.flag_chatter(pr)
        return pr, rev, record

    def flag_chatter(self, pr):
        if evaluate_trust_and_holds(pr).outsider_comment_ids:
            self.flag(f"pr-{pr.number}", ["suspicious_comment"])

    def save(self, intent):
        self.journal.put("intent:" + intent["token"], intent)

    def finish(self, intent, status):
        attempts = intent["attempts"]
        state = dict(status=status, attempts=attempts)
        if intent.get("cycle") and status == "done":
            state.update(cycle=intent["cycle"], attempts=0)
        if status == "failed":
            if attempts >= 2:
                state["status"] = "escalated"
            else:
                state["due"] = self.now() + round(60 * 2 ** (attempts - 1) * self.rng.uniform(.8, 1.2))
        intent.update(stage="finished", state=state)
        self.save(intent)
        self.recover("intent:" + intent["token"], intent)

    def require_budget(self):
        day = self.clock().astimezone(timezone.utc).date().isoformat()
        if not budget_ok(self.cfg.repo_root, self.raw, day, self.summary):
            if self.journal.get("budget_alert") != day:
                self.actions.append({"lane": "budget_alert", "day": day})
                self.journal.put("budget_alert", day)
            raise WriteBlockedError("telemetry or spend")
        if self.store.is_stop_requested():
            raise WriteBlockedError("stop")

    def handoff(self, intent, item, pr, record, slots, route=None):
        if "request" in intent:
            if intent["stage"] != "waiting" or intent["request"]["slots"] != slots:
                raise Conflict("worker assignment changed")
            return False
        if not callable(getattr(self.effects, "prepare", None)) or not callable(getattr(self.effects, "completion", None)):
            raise WriteBlockedError("prepared handoff required")
        for _ in slots:
            self.require_budget()
        if self.now() >= record.deadline_at:
            raise WriteBlockedError("expired handoff")
        token = intent["token"]
        checkout = self.effects.prepare(token, pr, route)
        request = dict(token=token, actor=self.me, number=pr.number, pin=gates.pin(pr),
                       branch=pr.head_ref, repo=self.cfg.repo, deadline_at=record.deadline_at,
                       slots=slots, targets=item.get("pending") or item.get("answers") or {},
                       skills={k: v for k, v in (("gemini", "/ponytail-review"), ("rework", "/ponytail")) if k in slots},
                       result_file=str(self.store.state_dir / f"{token}.json"), **checkout)
        if self.board:
            targets = set(request["targets"]) | set(record.responses or {})
            refs = {t[6:] if t.startswith("slack:") else gates.digest(t) for t in targets}
            receipts = {r["message"] for r in (record.responses or {}).values() if r["pin"] == gates.pin(pr)}
            request["slack"] = []
            for msg in self.board.context(pr.number, pr.head_sha):
                if msg["target"] not in refs:
                    continue
                if msg.get("discussion") and msg["kind"] in ("question", "finding"):
                    if request["targets"].get("slack:" + msg["target"]) != gates.digest(msg):
                        continue
                if msg["kind"] in slack.ANSWERS | {"fixed"}:
                    if gates.digest(msg) not in receipts:
                        continue
                    msg = dict(msg, answer=slack.summary(msg))
                request["slack"].append(msg)
            if "questions" in slots:
                row = self.board.db.get(str(pr.number), {})
                for target, key in record.council_evidence.get("topics", {}).items():
                    if target in targets:
                        request["slack"].append(row["receipts"][key])
        intent.update(stage="waiting", request=request, item=item, snapshot=gates.snapshot(pr, record.writer_owner),
                      attempts=intent["attempts"] + (intent["stage"] == "reserved"))
        self.save(intent)
        self.journal.put(intent["key"], dict(status="active", attempts=intent["attempts"]))
        self.actions.append(dict(lane="handoff", **request))
        return True

    def complete(self, intent):
        request = intent["request"]
        try:
            self.results, approvals = self.effects.completion(request)
        except WorkerFailed:
            self.finish(intent, "failed")
            raise
        # A verified exit is also proof of custody, even if publication must wait.
        self.journal.put("ack:" + intent["token"], True)
        for slot, result in self.results.items():
            if isinstance(result, dict) and result.get("public_summary") is not None:
                candidate = slack.public_candidate(request, slot, result)
                if not isinstance(approvals, dict) or approvals.get(slot) != gates.digest(candidate):
                    self.actions.append(dict(lane="needs_human", token=intent["token"],
                                             blocked="Public summary not approved"))
                    return
        try:
            item = intent["item"]
            if item.get("discussion") and not item["verified"]:
                result = self.results["answer"]
                if result.get("defect") is True:
                    candidate = slack.fix_candidate(request, result)
                    if not isinstance(approvals, dict) or approvals.get("authorize_fix") != gates.digest(candidate):
                        raise WriteBlockedError("independent fix authorization required")
            pr, _, record = self.refresh(item)
            if gates.snapshot(pr, record.writer_owner) != intent["snapshot"] or self.now() >= record.deadline_at:
                raise Conflict("stale completion")
            if item["lane"] == "review":
                self.review(intent, item, pr, record)
            else:
                self.fix(intent, item, pr, record)
        except WriteNotSent:
            intent["stage"] = "waiting"
            self.save(intent)
            raise
        except (TickBudgetExhaustedError, CanonicalReadError):
            raise
        except (Conflict, ValueError, KeyError, TypeError, WriteBlockedError, OSError, subprocess.SubprocessError):
            if intent["stage"] == "waiting":
                self.finish(intent, "failed")
            raise
        if intent["stage"] == "waiting":
            self.finish(intent, "failed")
        elif intent["stage"] == "effect":
            self.recover("intent:" + intent["token"], intent)

    def effect(self, intent, kind, **data):
        self.authenticate()
        oid, slots = self.shared.read("capacity")
        if not oid or not slots or slots.get(intent["token"]) != intent["lease"] or self.store.is_stop_requested():
            raise Conflict("lost reservation")
        intent.update(stage="effect", effect=kind, **data)
        self.save(intent)

    def admit(self, intent):
        def guard(*, authorize=False):
            self.authenticate()
            self.require_budget()
            if authorize:
                if intent["stage"] != "working":
                    raise WriteBlockedError("unexpected guard acknowledgment")
                self.effect(intent, "admit", started=self.now())
            elif intent["stage"] == "reserved":
                intent.update(stage="working", attempts=intent["attempts"] + 1)
                self.save(intent)
            else:
                raise WriteBlockedError("duplicate guard")

        def intake(event):
            if event.get("event") == "external":
                target = f"issue-{event['issue']}"
                if self.flag(target, ["suspicious", "factory:needs-human"]):
                    self.actions.append(dict(lane="external", target=target, notify=[self.me, self.cfg.peer]))
                return
            if intent["stage"] != "effect" or "intake" in intent:
                raise WriteBlockedError("unexpected intake")
            n = event["issue"]
            if type(n) is not int or n <= 0 or not OID_RE.fullmatch(event["claim_sha"]):
                raise WriteBlockedError("invalid intake")
            intent.update(number=n, intake=event)
            self.save(intent)

        self.effects.scan(guard, intake)
        if "intake" not in intent:
            self.finish(intent, "done")

    def review(self, intent, item, pr, record):
        if record.writer_owner == self.me or not gates.green(pr):
            return
        if not self.ordered_responses(pr, record):
            raise Conflict("verification_blocked")
        panel(self.raw, pr, [])
        if "request" not in intent:
            self.require_budget()
        proof = self.proof(intent, pr)
        slots = panel(self.raw, pr, proof["surfaces"], proof.get("paths"))
        pending, answers = self.feedback(pr, record)
        if item["answers"] is not None:
            if (not gates.clean_evidence(pr, record) or pending or answers != item["answers"]
                    or not self.matches_panel(record, slots)
                    or not set(record.council_evidence["open_required_question_ids"]) <= answers.keys()
                    or not gates.deterministic(pr, proof)):
                return
            if self.handoff(intent, item, pr, record, {"questions": LIGHT}):
                return
            accepted = self.results["questions"]
            if accepted is not True:
                self.finish(intent, "done")
                return
            evidence = dict(record.council_evidence, accepted=answers, open_required_question_ids=[])
        else:
            if (record.council_evidence or {}).get("pin") == gates.pin(pr):
                return
            if self.handoff(intent, item, pr, record, slots):
                return
            evidence = council(pr, slots, self.results)
            evidence.update(reviewer=self.me, recorded_at=self.now())
        if self.effects.proof(pr) != proof:
            raise Conflict("review proof changed")
        self.authenticate()
        fresh, rev, current = self.refresh(item)
        if (gates.snapshot(fresh, record.writer_owner) != intent["snapshot"] or current != record or not gates.green(fresh)
                or self.now() >= current.deadline_at):
            raise Conflict("review inputs changed")
        if not gates.deterministic(fresh, proof):
            evidence["human_gates"].append("landing checks")
        edits = evidence["required_edits"]
        if not edits and not evidence["human_gates"] and item["answers"] is None:
            topics = []
            for slot, result in self.results.items():
                if "discussion" in result:
                    if result["discussion"] not in ("question", "finding"):
                        raise ValueError("invalid discussion type")
                    topics.append(slack.topic(pr.number, record.writer_owner, pr.head_ref, gates.pin(pr),
                                              [intent["token"], slot], result["discussion"], result["public_summary"]))
            if topics:
                if evidence["questions"] and any(r.get("question") and not r.get("discussion")
                                                 for r in self.results.values()):
                    raise ValueError("untracked required question")
                evidence.update(topics={"slack:" + m["target"]: gates.digest(m) for m in topics}, questions=[])
                self.effect(intent, "topics", topics=topics, evidence=evidence, rev=rev)
                return
        event, lead = "APPROVE", "Review passed."
        decision = gates.active_review(pr, self.me)
        if evidence["human_gates"]:
            event, lead = "COMMENT", "Owner review required before landing."
        elif edits:
            event, lead = "REQUEST_CHANGES", "Please address these edits."
        elif evidence["questions"] and not evidence["accepted"]:
            evidence["questions"] = [gates.digest(q) for q in evidence["questions"]]
            event, lead = "COMMENT", "Required question: approval withheld pending independent verification."
        elif (pending or answers != evidence["accepted"] or
              (decision and decision.state == "CHANGES_REQUESTED" and decision.commit_id == pr.head_sha)
              or gates.blocking_threads(pr, record.writer_owner, evidence["accepted"])):
            event, lead = "COMMENT", "Feedback remains open."
        next_action = ""
        if evidence["human_gates"]:
            spike = any(slot["cost_risk"] == "spike-risk" for slot in evidence["slots"].values())
            decision_text = ("reduce scope or seek cost-spike sign-off" if spike
                             else "resolve the landing blockers or request a manual review")
            next_action = f"@{record.writer_owner} decide whether to {decision_text} and report the decision here."
        elif edits:
            next_action = f"@{record.writer_owner} address the required edits and report the tested commit."
        elif event == "COMMENT":
            next_action = f"@{record.writer_owner} answer the outstanding feedback in Slack for peer verification."
        body = render_operator_comment(OperatorComment(lead, self.me, required_edits=tuple(edits), next_action=next_action))
        public_summary = None
        for result in self.results.values():
            if not isinstance(result, dict) or not result.get("public_summary"):
                continue
            if ((event == "REQUEST_CHANGES" and result.get("edits"))
                    or (event == "COMMENT" and result.get("question") and not evidence["human_gates"])
                    or event == "APPROVE"):
                public_summary = slack.validate_summary(result["public_summary"])
                break
        self.effect(intent, "review", event=event, body=body, evidence=evidence, rev=rev,
                    public_summary=public_summary,
                    prior_evidence=record.council_evidence, writer=record.writer_owner, claim=record.claim_sha,
                    previous=[r.id for r in pr.reviews])
        self.effects.submit_pr_review(pr.number, event, body, sha=pr.head_sha)

    def fix(self, intent, item, pr, record):
        if record.writer_owner != self.me or not item["pending"]:
            return
        pending = self.feedback(pr, record)[0]
        if item.get("discussion"):
            target, = item["pending"]
            if (pending or self.topics(pr, record).get(target) != item["pending"][target]
                    or item["verified"] != self.verified_topic(pr, record, item["pending"])):
                raise Conflict("stale discussion")
            if not item["verified"]:
                if self.handoff(intent, item, pr, record, {"answer": LIGHT}):
                    return
                result = self.results["answer"]
                if result["target"] != target or "sha" in result:
                    raise ValueError("wrong answer binding")
                if result.get("defect") is True:
                    if record.claim_sha:
                        raise WriteBlockedError("factory owner disposition required")
                    self.journal.put("verified:" + gates.digest(item["pending"]), intent["snapshot"])
                    self.finish(intent, "done")
                    return
                if not result.get("public_summary"):
                    raise ValueError("missing approved answer")
                self.effect(intent, "slack", target=target, summary="answer", public_summary=result["public_summary"])
                return
        elif pending != item["pending"]:
            return
        roots = gates.blocking_threads(pr, self.me)
        if {k: roots[k] for k in item["pending"].keys() & roots.keys()} != item["roots"]:
            raise Conflict("inline target changed")
        route = self.effects.existing_writer(pr, record.claim_sha)
        if not route:
            return
        if record.claim_sha and gates.requires_rework(pr, self.me, item["pending"]):
            if "request" in intent:
                raise Conflict("feedback changed to a gated edit")
            job = self.effects.rework_job(pr, record)
            if job["path"] != str(route):
                raise Conflict("factory worktree changed")
            delivery = dict(lane="factory_rework", token=intent["token"], actor=self.me,
                            number=pr.number, pin=gates.pin(pr), branch=pr.head_ref,
                            deadline_at=record.deadline_at, targets=item["pending"], **job)
            intent.update(stage="building", intake=job, number=job["issue"], item=item, rework=delivery)
            self.save(intent)
            self.recover("intent:" + intent["token"], intent)
            return
        reply_only = bool(record.claim_sha and self.effects.reply_only(pr))
        slot, model = ("answer", LIGHT) if reply_only else ("rework", NEON)
        if self.handoff(intent, item, pr, record, {slot: model}, route):
            return
        if str(route) != intent["request"]["path"]:
            raise Conflict("writer moved")
        change = self.results[slot]
        self.authenticate()
        fresh, _, current = self.refresh(item)
        if (gates.snapshot(fresh, record.writer_owner) != intent["snapshot"] or current != record or self.now() >= current.deadline_at
                or self.effects.existing_writer(fresh, current.claim_sha) != route):
            raise Conflict("fix inputs changed")
        public_summary = slack.validate_summary(change.get("public_summary"))
        if item.get("discussion") and (not public_summary or "sha" not in change):
            raise ValueError("expected verified discussion fix")
        if "sha" in change:
            sha = change["sha"]
            if (reply_only or (record.claim_sha and self.effects.reply_only(fresh))
                    or not OID_RE.fullmatch(sha) or sha == pr.head_sha
                    or self.effects.verify_fix(route, pr.head_sha, sha) is not True):
                raise ValueError("unverified push")
            self.effect(intent, "push", sha=sha, public_summary=public_summary)
            self.effects.push(route, pr.head_ref, sha, expected=pr.head_sha)
            return
        target = change["target"]
        if (target not in item["pending"] or not isinstance(change.get("answer"), str)
                or not change["answer"].strip()):
            raise ValueError("unrequested reply")
        row = next(t for t in reconcile_comment_targets(pr, self.me).targets if t.target_id == target)
        inline = row.kind == "thread"
        if inline and (not row.root_comment_database_id or item["roots"].get(target) != row.root_comment_database_id):
            raise ValueError("missing root database ID")
        kind = change.get("summary", "answer")
        if kind not in slack.ANSWERS:
            raise ValueError("unrecognized public summary")
        if public_summary and kind != "answer":
            raise ValueError("conflicting answer summaries")
        if kind == "answer" and not public_summary and change["answer"] not in slack.DEFAULT_ANSWERS:
            kind = "manual"
        if kind == "manual":
            self.actions.append(dict(lane="needs_human", number=pr.number, target=target))
        self.effect(intent, "slack", target=target, summary=kind, public_summary=public_summary,
                    answer=change["answer"] if kind == "answer" and not public_summary else None)

    @staticmethod
    def reply_messages(pr, target, root):
        if root is None:
            return pr.comments
        return next((t.comments for t in pr.review_threads if t.id == target and t.comments
                     and t.comments[0].database_id == root), ())

    @staticmethod
    def matches_panel(record, slots):
        results = record.council_evidence["slots"]
        return {key: value["model"] for key, value in results.items()} == slots

    def merge(self, intent, pr, rev, record):
        target = intent["lease"]["target"]
        proof = self.proof(intent, pr)
        if (not gates.can_land(pr, record, self.me, self.identity(pr), proof)
                or not self.matches_panel(record, panel(self.raw, pr, proof["surfaces"], proof.get("paths")))):
            return
        marker = dict(token=intent["token"], pin=gates.pin(pr), operator=self.me, recorded_at=self.now())
        locked = replace(record, merge_intent=marker)
        # A crash before the 'effect' transition cannot have invoked merge_pr.
        intent.update(stage="locking", marker=marker)
        self.save(intent)
        locked_rev = self.shared.cas(target, rev, asdict(locked))
        try:
            if self.effects.proof(pr) != proof:
                return
            intent["proof_revalidated"] = True
            self.authenticate()
            fresh = self.reads.get_pr_bundle(pr.number)
            self.flag_chatter(fresh)
            if (gates.snapshot(fresh, self.me) != gates.snapshot(pr, self.me) or self.shared.read(target)[0] != locked_rev
                    or not gates.can_land(fresh, locked, self.me, self.identity(fresh), proof)):
                return
            self.effect(intent, "merge", issues=list(pr.linked_issue_numbers))
            self.effects.merge_pr(pr.number, sha=pr.head_sha)
        except (WriteNotSent, LandingChanged):
            intent["stage"] = "locking"
            self.save(intent)
            raise
        finally:
            if intent["stage"] == "locking":
                self.recover("intent:" + intent["token"], intent)

    def recover(self, key, intent, *, complete=False):
        token, lease = intent["token"], intent["lease"]
        oid, slots = self.shared.read("capacity")
        if intent["stage"] == "redelivering":
            if intent["next_token"] in (slots or {}):
                if slots[intent["next_token"]] != lease or lease["owner"] != self.me:
                    raise Conflict("redelivery lease changed")
                self.redeliver(intent)
                token = intent["token"]
                key = "intent:" + token
            else:
                intent["stage"] = "unlaunched"
                self.save(intent)
        if intent["stage"] == "reacquiring":
            intent["stage"] = "building" if token in (slots or {}) else "parked"
            self.save(intent)
        if intent["stage"] in ("parked", "unlaunched"):
            if token in (slots or {}):
                if slots[token] != lease or lease["owner"] != self.me:
                    raise Conflict("parked lease changed")
                del slots[token]
                self.shared.cas("capacity", oid, slots)
            return
        if token not in (slots or {}):
            if intent["stage"] in ("reserved", "finished"):
                self.journal.put(key, None)
                return
            raise Conflict("missing reservation")
        if intent["stage"] == "building":
            # The local transition precedes the CAS so either side of a crash is resumable.
            job_id = intent["intake"]["job_id"]
            job = dict(lease, lane="build", target=f"issue-{intent['number']}", job=job_id, branch="factory/" + job_id)
            if lease != job and slots[token] == lease and lease["owner"] == self.me:
                remaining = {k: v for k, v in slots.items() if k != token}
                slots = gates.reserve(remaining, token, job)
                if slots is None:
                    raise Conflict("another writer owns the admitted branch")
                self.shared.cas("capacity", oid, slots)
            if lease != job and slots[token] == job and lease["owner"] == self.me:
                intent["lease"] = lease = job
                self.save(intent)
        if slots[token] != lease or lease["owner"] != self.me:
            raise Conflict("reservation mismatch")
        stage = intent["stage"]
        if complete and stage in ("waiting", "building") and self.journal.get("ack:" + token):
            lane = "handoff" if stage == "waiting" else ("factory_rework" if intent.get("rework") else "intake")
            target = intent["number"] if stage == "waiting" else intent["intake"]["job_id"]
            if self.effects.unlaunched(token, lane, target):
                self.journal.put("unlaunched:" + token, True)
                if stage == "waiting":
                    self.finish(intent, "failed")
                else:
                    intent.update(stage="unlaunched")
                    self.save(intent)
                    self.recover(key, intent)
                return
        if stage == "finished":
            if "request" in intent:
                published = intent.get("sha") if intent["state"]["status"] == "done" else None
                self.effects.cleanup(intent["request"], published_sha=published)
            self.journal.put(intent["key"], intent["state"])
            del slots[token]
            self.shared.cas("capacity", oid, slots)
            self.journal.put(key, None)
        elif stage == "reserved":
            self.finish(intent, "deferred")
        elif stage == "locking":
            rev, data = self.shared.read(lease["target"])
            if data and data["merge_intent"] == intent["marker"]:
                self.shared.cas(lease["target"], rev, dict(data, merge_intent=None))
            self.finish(intent, "deferred" if intent.get("proof_revalidated") else "failed")
        elif stage == "checking":
            self.finish(intent, "failed")
        elif stage == "working":
            if self.effects.worker_status(token) == "abandoned":
                self.finish(intent, "failed")
            else:
                self.actions.append(dict(lane="pending", token=token, target=lease["target"]))
        elif stage == "waiting":
            if complete:
                self.complete(intent)
            else:
                acknowledged = self.journal.get("ack:" + token)
                if not acknowledged and self.now() >= intent["request"]["deadline_at"]:
                    self.finish(intent, "expired")
                    self.actions.append(dict(lane="expired", token=token, target=lease["target"]))
                    return
                lane = "awaiting_completion" if acknowledged else "handoff"
                self.actions.append(dict(lane=lane, **intent["request"]))
        elif stage == "building":
            # Only the queue scan is done. Rework stays reserved through handback.
            status = "active" if intent.get("rework") else "done"
            self.journal.put(intent["key"], dict(status=status, attempts=0, cycle=intent["cycle"]))
            delivery = self.journal.get("delivery:" + token)
            if intent.get("rework") and not delivery and not self.journal.get("ack:" + token):
                delivery = intent["rework"]
                self.journal.put("delivery:" + token, delivery)
            if delivery and intent.get("delivery") != delivery:
                intent["delivery"] = delivery
                self.save(intent)
            if delivery and self.journal.get("ack:" + token):
                self.journal.acknowledge(token)
                delivery = None
            expired = delivery and not self.journal.get("ack:" + token) and self.now() >= delivery["deadline_at"]
            if delivery and not expired:
                self.actions.append(delivery)
                return
            if expired and (intent.get("rework") or self.effects.admitted(intent["intake"])):
                self.actions.append(dict(lane="expired", token=token, target=lease["target"]))
                self.journal.put("delivery:" + token, None)
                self.finish(intent, "expired")
            elif not delivery and self.effects.build_finished(intent["intake"]):
                if self.board and intent.get("rework"):
                    item = intent["item"]
                    pr = self.reads.get_pr_bundle(item["number"])
                    if pr.state == "OPEN" and pr.head_sha != item["pin"][2]:
                        if (pr.head_ref != item["branch"] or (self.identity(pr) or (None,))[0] != self.me
                                or not self.confirm_fix(pr, item)):
                            self.actions.append(dict(lane="pending", token=token, target=lease["target"]))
                            return
                self.finish(intent, "done")
            elif not delivery:
                pause = self.effects.pause_proof(token, intent["intake"])
                if pause and pause != intent.get("pause"):
                    intent.update(stage="parked", pause=pause)
                    self.save(intent)
                    self.recover(key, intent)
        elif self.confirm(intent):
            if intent["effect"] == "admit":
                intent["stage"] = "building"
                self.save(intent)
                self.recover(key, intent)
            else:
                self.finish(intent, "done")
        else:
            self.actions.append({"lane": "pending", "token": token, "target": lease["target"]})

    def confirm_fix(self, pr, item, public_summary=None):
        push = self.effects.verify_push(pr, item["pin"][2], self.me)
        updated = {}
        pending, _ = gates.feedback(pr, self.me, updated=updated)
        targets = [k for k, version in item["pending"].items() if pending.get(k) == version]
        for k, version in item["pending"].items():
            if k.startswith("slack:"):
                row = self.board.db.get(str(pr.number), {})
                if (not public_summary or version not in row.get("received", {})
                        or gates.pin(pr)[:2] != item["pin"][:2]):
                    return False
                targets.append(k)
                updated[k] = (version, row["received"][version])
            elif k in updated and updated[k][0] == version and k not in pending and k in item.get("roots", {}):
                targets.append(k)
        if not push or any(not isinstance(push, dict) or not slack.ordered_fix(updated[k][1], push.get("created_at"))
                           for k in targets):
            self.actions.append(dict(lane="defer", number=pr.number, blocked="verification_blocked"))
            return False
        if targets:
            self.respond(pr, item, "fixed", targets, public_summary=public_summary)
        return True

    def respond(self, pr, item, kind, targets, answer=None, public_summary=None):
        identity = self.identity(pr)
        if not identity:
            raise Conflict("unverified writer")
        rev, record = self.record(pr, identity)
        if record.writer_owner != self.me or record.merge_intent or record.stall:
            raise Conflict("writer unavailable")
        responses = dict(record.responses or {})
        self.slack_states[pr.number] = True
        for target in targets:
            discussion = target.startswith("slack:")
            msg = slack.event(pr.number, kind, pr.head_sha, target[6:] if discussion else gates.digest(target),
                              item["pin"][2], item["pending"][target], answer, public_summary=public_summary,
                              discussion=discussion)
            key = self.board.queue(msg)
            responses[target] = dict(pin=gates.pin(pr), version=item["pending"][target],
                                     previous=msg["previous"], kind=kind, message=key)
        if responses != record.responses:
            self.shared.cas(item["target"], rev, dict(asdict(record), responses=responses))

    def confirm(self, intent):
        kind, n = intent["effect"], intent["number"]
        target = intent["lease"]["target"]
        if kind == "admit":
            key = "delivery:" + intent["token"]
            if self.journal.get(key) or self.journal.get("ack:" + intent["token"]):
                return True
            event = intent.get("intake")
            if not event or self.claims().get(n) != event["claim_sha"] or not self.effects.admitted(event):
                return False
            issue = self.reads.get_issue(n)
            if issue.number != n or issue.is_pull_request or not normalize_owner(issue.author):
                return False
            issue_key = f"issue-{n}"
            _, admitted = self.shared.read(issue_key)
            size = gates.size_class(issue.labels, "medium")
            data = dict(writer_owner=self.me, claim_sha=event["claim_sha"], token=intent["token"],
                        job=event["job_id"], run=event["run"], clock=gates.admission(intent["started"], size),
                        surfaces=[])
            if admitted and any(admitted.get(k) != data[k] for k in ("token", "writer_owner", "claim_sha", "job", "run")):
                return False
            if not admitted:
                self.shared.cas(issue_key, None, data)
            delivery = dict(lane="intake", token=intent["token"], **event, author=issue.author,
                            deadline_at=(admitted or data)["clock"]["deadline_at"],
                            spec=dict(model=NEON, skill="/ponytail"), build=dict(model=NEON, skill="/ponytail"))
            self.journal.put(key, delivery)
            return True
        pr = self.reads.get_pr_bundle(n)
        same_branch = pr.head_ref == intent["lease"]["branch"]
        if pr.number != n or (not same_branch and kind not in ("review", "reply")):
            return False
        if kind == "push":
            if not (pr.head_sha == intent["sha"] and (self.identity(pr) or (None,))[0] == self.me
                    and pr.commits and normalize_owner(pr.commits[-1].author_login) == self.me):
                return False
            return self.confirm_fix(pr, intent["item"], intent.get("public_summary"))
        if kind == "slack":
            if gates.pin(pr) != intent["pin"]:
                return True  # Never attach a historical answer to a replacement head.
            if not self.board or (self.identity(pr) or (None,))[0] != self.me:
                return False
            self.respond(pr, intent["item"], intent["summary"], [intent["target"]], intent.get("answer"),
                         intent.get("public_summary"))
            return True
        if kind == "merge":
            if [pr.base_ref, pr.head_sha] != [intent["pin"][0], intent["pin"][2]]:
                return False
            if pr.merged:
                self.slack_states[n] = False
        if kind == "reply":
            # A later edit can reopen the question without undoing this exact POST.
            messages = self.reply_messages(pr, intent["target"], intent["root"])
            if "previous" not in intent:
                rows = reconcile_comment_targets(pr, self.me).targets
                answered = {row.answered_by_id for row in rows if row.target_id == intent["target"] and row.answered}
                messages = [m for m in messages if m.id in answered]
            previous = set(intent.get("previous", ()))
            return any(m.id not in previous and m.body == intent["body"]
                       and normalize_owner(m.author) == self.me for m in messages)
        rev, data = self.shared.read(target)
        if kind == "topics":
            if gates.pin(pr) != intent["pin"] or gates.snapshot(pr, data["writer_owner"]) != intent["snapshot"]:
                return True
            if not self.board or self.identity(pr) != (self.cfg.peer, data["claim_sha"], data["issue_number"]):
                return False
            if data["council_evidence"] != intent["evidence"]:
                self.shared.cas(target, intent["rev"], dict(data, council_evidence=intent["evidence"]))
            self.slack_states[n] = True
            for msg in intent["topics"]:
                self.board.queue(msg)
            return True
        if kind == "merge":
            if (not pr.merged or not OID_RE.fullmatch(pr.merge_commit_sha or "")
                    or self.effects.verify_merge(pr, self.me) is not True
                    or any(self.reads.get_issue(i).state != "CLOSED" for i in intent["issues"])):
                return False
            if not data:
                return (intent.get("settled") == pr.merge_commit_sha
                        and intent.get("disposed_issues") == intent["issues"])
            if data["merge_intent"] != intent["marker"]:
                return False
            if intent.get("settled") != pr.merge_commit_sha:
                if data["claim_sha"] and self.effects.release_claim(
                        data["issue_number"], data["claim_sha"], n, intent["pin"]) is not True:
                    return False
                intent.update(settled=pr.merge_commit_sha, disposed_issues=intent["issues"])
                self.save(intent)
            if data["issue_number"]:
                deadline = f"issue-{data['issue_number']}"
                deadline_rev, admitted = self.shared.read(deadline)
                if (admitted and admitted["writer_owner"] == self.me
                        and admitted.get("claim_sha") == data["claim_sha"]):
                    self.shared.cas(deadline, deadline_rev, None)
            self.shared.cas(target, rev, None)
            return True
        expected = {"COMMENT": "COMMENTED", "REQUEST_CHANGES": "CHANGES_REQUESTED", "APPROVE": "APPROVED"}
        matches = [r for r in pr.reviews if r.id not in intent["previous"]
                   and normalize_owner(r.author) == self.me and r.commit_id == intent["pin"][2]
                   and r.state == expected[intent["event"]] and r.body == intent["body"]]
        if len(matches) != 1:
            return False
        if not same_branch or gates.pin(pr) != intent["pin"]:
            return True
        if not data:
            return False
        if not self.ordered_responses(pr, SharedPrRecord(**data), matches[0]):
            self.actions.append(dict(lane="defer", number=n, blocked="verification_blocked"))
            return False
        evidence = intent["evidence"]
        evidence["review_id"] = matches[0].id
        if self.board:
            self.slack_states[n] = True
            status = {"REQUEST_CHANGES": "finding", "APPROVE": "approved", "COMMENT": "hold"}[intent["event"]]
            if status == "hold" and evidence["questions"] and not evidence["human_gates"]:
                status = "question"
            self.board.queue(slack.event(n, status, pr.head_sha, gates.digest(matches[0].id),
                                         public_summary=intent.get("public_summary")))
        if intent["event"] == "APPROVE":
            evidence["approval_id"] = matches[0].id
        elif evidence["questions"]:
            evidence["open_required_question_ids"] = [matches[0].id]
        if data["council_evidence"] != evidence:
            if rev != intent["rev"] and (data["council_evidence"] != intent.get("prior_evidence")
                    or data["writer_owner"] != intent.get("writer") or data["claim_sha"] != intent.get("claim")):
                raise Conflict("council evidence changed")
            self.shared.cas(target, rev, dict(data, council_evidence=evidence))
        return True

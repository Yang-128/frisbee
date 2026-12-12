"""F-01 single-use authorization, snapshot binding and route-lock regressions."""
import os
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from threading import Thread

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from coding_routes import (
    AUTHORIZATIONS, CONSENT_INDEX, PUBLISHED, RUNS,
    PullRequestApprovalRequest, PullRequestRequest,
    PublishApprovalRequest, PublishRequest, StartApprovalRequest, StartRequest,
    authorize_github_pr, authorize_github_publish, authorize_start,
    github_create_pr, github_publish, router, run_worker, start,
)
from coding_routes import _publish_state_fingerprint
from coding_checkpoints import latest_verification
from external_development import snapshot_version
from terminal_runner import CodingCancelled


class ObservableRouteLock:
    """Lock wrapper that signals when the start route attempts acquisition."""
    def __init__(self, blocked_thread_name, attempted):
        self._lock = threading.Lock()
        self._blocked_thread_name = blocked_thread_name
        self._attempted = attempted

    def __enter__(self):
        if threading.current_thread().name == self._blocked_thread_name:
            self._attempted.set()
        self._lock.acquire()
        return self

    def __exit__(self, *_):
        self._lock.release()


class CodingRouteTests(unittest.TestCase):
    def setUp(self):
        self.checkpoint_id = "a" * 32
        self.issue = 123
        self.revision = "b" * 40
        self.files = {"chat.py": "answer = True\n", "scripts/check.py": "pass\n"}
        self.record = {
            "id": self.checkpoint_id, "issue": self.issue,
            "revision": self.revision, "files": dict(self.files),
            "history": [{"reason": "tests finished", "checks": {"exit_code": 0}}],
        }
        self.publication = {
            "branch": f"agent/issue-{self.issue}-deadbeef",
            "commit_sha": "c" * 40, "base_sha": self.revision,
            "changed_paths": ["chat.py"],
            "url": "https://github.com/Yang-128/my-ai-agent/tree/branch",
        }
        PUBLISHED.clear()
        RUNS.clear()
        AUTHORIZATIONS.clear()
        CONSENT_INDEX.clear()
        self.source_snapshot = (self.revision, dict(self.files))
        self.start_state = {
            "source_kind": "local", "source_revision": self.revision,
            "source_version": snapshot_version(self.files),
            "checkpoint_workspace_version": None,
            "checkpoint_history_version": None,
        }

    def tearDown(self):
        PUBLISHED.clear()
        RUNS.clear()
        AUTHORIZATIONS.clear()
        CONSENT_INDEX.clear()

    def authorize_start_request(self, *, consent_id="1" * 32, include_memory=False,
                                paid=False, models=None, budget=0, use_github_source=False):
        body = StartApprovalRequest(
            issue=self.issue, approved=True, consent_id=consent_id,
            models=models or [], checkpoint_id=None, use_github_source=use_github_source,
            include_workplace_memory=include_memory, paid_approved=paid,
            paid_budget_usd=budget,
        )
        with patch("coding_routes.local_request"), \
             patch("coding_routes._start_snapshot", return_value=(
                 dict(self.start_state), self.source_snapshot, None
             )):

            result = authorize_start(SimpleNamespace(), body)
        return StartRequest(
            issue=self.issue, models=body.models, checkpoint_id=body.checkpoint_id,
            use_github_source=body.use_github_source,
            include_workplace_memory=body.include_workplace_memory,
            paid_approved=body.paid_approved, paid_budget_usd=body.paid_budget_usd,
            authorization_id=result["authorization_id"],
        )

    def start_action(self, body, *, thread_patch=True):
        context = patch("coding_routes.threading.Thread") if thread_patch else patch("coding_routes.run_worker")
        with patch("coding_routes.local_request"), \
             patch("coding_routes._start_snapshot", return_value=(
                 dict(self.start_state), self.source_snapshot, None
             )), \
             context as worker:
            result = start(SimpleNamespace(), body)
        return result, worker

    def authorize_publish(self, record=None, *, consent_id="2" * 32, issue=None):
        record = self.record if record is None else record
        body = PublishApprovalRequest(
            issue=self.issue if issue is None else issue, checkpoint_id=self.checkpoint_id,
            approved=True, consent_id=consent_id,
        )
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=record):
            result = authorize_github_publish(SimpleNamespace(), body)
        return PublishRequest(
            issue=body.issue, checkpoint_id=body.checkpoint_id,
            authorization_id=result["authorization_id"],
        )

    def publish_action(self, body, record=None, *, publish_result=None, publish_mock=None):
        record = self.record if record is None else record
        result = dict(self.publication if publish_result is None else publish_result)
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=record), \
             patch("coding_routes.publish_snapshot", return_value=result) as mocked:
            value = github_publish(SimpleNamespace(), body)
        return value, (publish_mock or mocked)

    def server_publication(self, record=None, *, publication_id="publication-A", branch=None):
        record = self.record if record is None else record
        return {
            **self.publication,
            "branch": branch or self.publication["branch"],
            "checkpoint_id": self.checkpoint_id,
            "issue": self.issue,
            "source_revision": record["revision"],
            "workspace_version": snapshot_version(record["files"]),
            "verification": __import__("coding_checkpoints").latest_verification(record["history"]),
            "publication_id": publication_id,
            "publish_result": dict(self.publication),
            "pull_request_result": None,
        }

    def authorize_pr(self, record=None, *, publication=None, consent_id="3" * 32, summary="Reviewed patch"):
        record = self.record if record is None else record
        if publication is not None:
            PUBLISHED[self.checkpoint_id] = publication
        body = PullRequestApprovalRequest(
            issue=self.issue, checkpoint_id=self.checkpoint_id, approved=True,
            consent_id=consent_id, summary=summary,
        )
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=record):
            result = authorize_github_pr(SimpleNamespace(), body)
        return PullRequestRequest(
            issue=body.issue, checkpoint_id=body.checkpoint_id,
            summary=body.summary, authorization_id=result["authorization_id"],
        )

    def pr_action(self, body, record=None, *, open_result=None):
        record = self.record if record is None else record
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=record), \
             patch("coding_routes.open_pull_request",
                   return_value=open_result or {"number": 5, "draft": True}) as open_pr:
            result = github_create_pr(SimpleNamespace(), body)
        return result, open_pr

    def test_start_authorization_replay_after_completion_returns_original_run(self):
        body = self.authorize_start_request()
        first, worker = self.start_action(body)
        run_id = first["run_id"]
        RUNS[run_id]["status"] = "review"
        with patch("coding_routes.local_request"):
            second = start(SimpleNamespace(), body)
        self.assertEqual(second, first)
        worker.assert_called_once()
        self.assertEqual(len([item for item in AUTHORIZATIONS.values()
                              if item["operation"] == "coding.start"]), 1)

    def test_start_replay_does_not_repeat_workplace_memory_opt_in(self):
        body = self.authorize_start_request(include_memory=True)
        first, worker = self.start_action(body)
        RUNS[first["run_id"]]["status"] = "review"
        with patch("coding_routes.local_request"):
            second = start(SimpleNamespace(), body)
        self.assertEqual(second["run_id"], first["run_id"])
        worker.assert_called_once()
        thread_args = worker.call_args.kwargs["args"]
        self.assertTrue(thread_args[6], "The single authorized run must carry the captured memory opt-in.")

    def test_start_replay_does_not_create_a_second_hydrogen_budget(self):
        body = self.authorize_start_request(
            paid=True, budget=1.25,
            models=[{"provider": "gemini", "model": "gemini-4-hydrogen"}],
        )
        first, worker = self.start_action(body)
        RUNS[first["run_id"]]["status"] = "review"
        with patch("coding_routes.local_request"):
            second = start(SimpleNamespace(), body)
        self.assertEqual(second["run_id"], first["run_id"])
        worker.assert_called_once()
        args = worker.call_args.kwargs["args"]
        self.assertTrue(args[7])
        self.assertEqual(args[8], 1.25)

    def test_concurrent_duplicate_start_requests_create_one_run(self):
        body = self.authorize_start_request()
        barrier = threading.Barrier(3)
        results, failures = [], []
        worker_calls = []

        def worker(run_id, *_args, **_kwargs):
            worker_calls.append(run_id)
            RUNS[run_id]["status"] = "review"

        def invoke():
            try:
                barrier.wait(3)
                with patch("coding_routes.local_request"), \
                     patch("coding_routes._start_snapshot", return_value=(
                         dict(self.start_state), self.source_snapshot, None
                     )):

                    results.append(start(SimpleNamespace(), body))
            except BaseException as exc:
                failures.append(exc)

        with patch("coding_routes.run_worker", side_effect=worker):
            calls = [Thread(target=invoke) for _ in range(2)]
            for call in calls:
                call.start()
            barrier.wait(3)
            for call in calls:
                call.join(3)
                self.assertFalse(call.is_alive())
        self.assertEqual(failures, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], results[1])
        self.assertEqual(len(worker_calls), 1)
        self.assertEqual(len([run for run in RUNS.values() if run["issue"] == self.issue]), 1)

    def test_same_start_consent_id_cannot_be_rebound_to_changed_parameters(self):
        self.authorize_start_request(consent_id="4" * 32)
        changed = StartApprovalRequest(
            issue=self.issue + 1, approved=True, consent_id="4" * 32,
            use_github_source=False,
        )
        with patch("coding_routes.local_request"), \
             patch("coding_routes._start_snapshot", return_value=(
                 dict(self.start_state), self.source_snapshot, None
             )):

            with self.assertRaises(HTTPException) as raised:
                authorize_start(SimpleNamespace(), changed)
        self.assertEqual(raised.exception.status_code, 409)

    def test_start_reports_local_fallback_when_github_source_is_unavailable(self):
        body = self.authorize_start_request(use_github_source=True)
        result, worker = self.start_action(body)
        events = RUNS[result["run_id"]]["events"]
        self.assertEqual(events[0]["kind"], "status")
        self.assertIn("GitHub is not connected", events[0]["data"]["message"])
        worker.assert_called_once()

    def test_start_rejects_changed_source_or_checkpoint_state_before_worker(self):
        body = self.authorize_start_request()
        changed_state = dict(self.start_state, source_version="f" * 64)
        with patch("coding_routes.local_request"), \
             patch("coding_routes._start_snapshot", return_value=(
                 changed_state, self.source_snapshot, None
             )), \
             patch("coding_routes.threading.Thread") as worker:
            with self.assertRaises(HTTPException) as raised:
                start(SimpleNamespace(), body)
        self.assertEqual(raised.exception.status_code, 409)
        worker.assert_not_called()

    def test_publish_requires_a_separate_human_consent_event(self):
        body = PublishApprovalRequest(
            issue=self.issue, checkpoint_id=self.checkpoint_id,
            approved=False, consent_id="5" * 32,
        )
        with patch("coding_routes.local_request"), patch("coding_routes.publish_snapshot") as publish:
            with self.assertRaises(HTTPException) as raised:
                authorize_github_publish(SimpleNamespace(), body)
        self.assertEqual(raised.exception.status_code, 422)
        publish.assert_not_called()

    def test_publication_records_verification_from_latest_checkpoint_event(self):
        body = self.authorize_publish()
        result, publish = self.publish_action(body)
        self.assertEqual(result["verification"], {"status": "passed", "exit_code": 0})
        self.assertEqual(PUBLISHED[self.checkpoint_id]["verification"], result["verification"])
        self.assertEqual(PUBLISHED[self.checkpoint_id]["checkpoint_id"], self.checkpoint_id)
        self.assertEqual(PUBLISHED[self.checkpoint_id]["source_revision"], self.revision)
        self.assertEqual(PUBLISHED[self.checkpoint_id]["workspace_version"], snapshot_version(self.files))
        publish.assert_called_once_with(self.issue, self.revision, self.files)

    def test_publication_records_failed_checks_without_blocking_explicit_publish(self):
        record = {**self.record, "history": [{"checks": {"exit_code": 2}}]}
        body = self.authorize_publish(record)
        result, publish = self.publish_action(body, record)
        self.assertEqual(result["verification"], {"status": "failed", "exit_code": 2})
        publish.assert_called_once()

    def test_missing_malformed_and_boolean_check_metadata_are_unavailable(self):
        histories = [
            [], [{"reason": "new snapshot"}], [{"checks": None}],
            [{"checks": {}}], [{"checks": {"exit_code": True}}],
            [{"checks": {"exit_code": False}}], [{"checks": {"exit_code": "0"}}],
            [{"checks": [0]}],
        ]
        for index, history in enumerate(histories):
            with self.subTest(history=history):
                PUBLISHED.clear()
                record = {**self.record, "history": history}
                body = self.authorize_publish(record, consent_id=f"{index + 10:032x}")
                result, publish = self.publish_action(body, record)
                self.assertEqual(result["verification"], {"status": "unavailable", "exit_code": None})
                publish.assert_called_once()

    def test_negative_subprocess_signal_return_code_is_a_failed_check(self):
        record = {**self.record, "history": [{"checks": {"exit_code": -9}}]}
        body = self.authorize_publish(record)
        result, _ = self.publish_action(body, record)
        self.assertEqual(result["verification"], {"status": "failed", "exit_code": -9})

    def test_newer_snapshot_without_checks_does_not_reuse_older_pass(self):
        record = {**self.record, "history": [
            {"reason": "old", "checks": {"exit_code": 0}},
            {"reason": "new", "checks": None},
        ]}
        body = self.authorize_publish(record)
        result, _ = self.publish_action(body, record)
        self.assertEqual(result["verification"]["status"], "unavailable")

    def test_replaying_successful_publish_returns_original_result_without_new_branch(self):
        body = self.authorize_publish()
        result, publish = self.publish_action(body)
        replay, replay_mock = self.publish_action(body)
        self.assertEqual(replay, result)
        publish.assert_called_once()
        replay_mock.assert_not_called()

    def test_new_approval_for_same_published_snapshot_reuses_existing_branch(self):
        first_body = self.authorize_publish(consent_id="6" * 32)
        first, publish = self.publish_action(first_body)
        second_body = self.authorize_publish(consent_id="7" * 32)
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=self.record), \
             patch("coding_routes.publish_snapshot") as duplicate:
            second = github_publish(SimpleNamespace(), second_body)
        self.assertEqual(second, first)
        publish.assert_called_once()
        duplicate.assert_not_called()

    def test_replay_of_snapshot_A_after_checkpoint_changes_does_not_publish_B(self):
        body_a = self.authorize_publish(consent_id="8" * 32)
        result_a, publish_a = self.publish_action(body_a, publish_result={
            **self.publication, "branch": f"agent/issue-{self.issue}-aaaaaaaa",
        })
        record_b = {
            **self.record, "files": {**self.files, "chat.py": "answer = False\n"},
            "history": [{"checks": {"exit_code": 0}}],
        }
        # The old, completed authorization is an idempotent reference to A only.
        replay, replay_mock = self.publish_action(body_a, record_b, publish_result={
            **self.publication, "branch": f"agent/issue-{self.issue}-bbbbbbbb",
        })
        self.assertEqual(replay, result_a)
        publish_a.assert_called_once()
        replay_mock.assert_not_called()

        # An unconsumed approval for A is invalidated when the same checkpoint ID now contains B.
        pending_a = self.authorize_publish(consent_id="9" * 32)
        body_b = self.authorize_publish(record_b, consent_id="a" * 32)
        result_b, publish_b = self.publish_action(body_b, record_b, publish_result={
            **self.publication, "branch": f"agent/issue-{self.issue}-bbbbbbbb",
        })
        self.assertEqual(result_b["branch"], f"agent/issue-{self.issue}-bbbbbbbb")
        publish_b.assert_called_once()
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=record_b), \
             patch("coding_routes.publish_snapshot") as stale:
            with self.assertRaises(HTTPException) as raised:
                github_publish(SimpleNamespace(), pending_a)
        self.assertEqual(raised.exception.status_code, 409)
        stale.assert_not_called()
        self.assertEqual(PUBLISHED[self.checkpoint_id]["workspace_version"], snapshot_version(record_b["files"]))

    def test_publish_reapproval_for_new_snapshot_replaces_current_publication(self):
        body_a = self.authorize_publish(consent_id="b" * 32)
        self.publish_action(body_a)
        record_b = {
            **self.record, "files": {**self.files, "chat.py": "answer = False\n"},
            "history": [{"checks": {"exit_code": 1}}],
        }
        body_b = self.authorize_publish(record_b, consent_id="c" * 32)
        result_b, _ = self.publish_action(body_b, record_b, publish_result={
            **self.publication, "branch": f"agent/issue-{self.issue}-bbbbbbbb",
        })
        self.assertEqual(PUBLISHED[self.checkpoint_id]["publication_id"], _publish_state_fingerprint(
            self.issue, self.checkpoint_id, record_b
        ))
        self.assertEqual(PUBLISHED[self.checkpoint_id]["workspace_version"], snapshot_version(record_b["files"]))
        self.assertEqual(PUBLISHED[self.checkpoint_id]["branch"], result_b["branch"])

    def test_publish_rejects_changed_checkpoint_before_external_write(self):
        body = self.authorize_publish()
        changed = {**self.record, "files": {**self.files, "chat.py": "answer = False\n"}}
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=changed), \
             patch("coding_routes.publish_snapshot") as publish:
            with self.assertRaises(HTTPException) as raised:
                github_publish(SimpleNamespace(), body)
        self.assertEqual(raised.exception.status_code, 409)
        publish.assert_not_called()

    def test_publish_rejects_issue_checkpoint_and_authorization_substitution(self):
        body = self.authorize_publish()
        substitutions = [
            PublishRequest(issue=self.issue + 1, checkpoint_id=self.checkpoint_id,
                           authorization_id=body.authorization_id),
            PublishRequest(issue=self.issue, checkpoint_id="d" * 32,
                           authorization_id=body.authorization_id),
        ]
        for changed in substitutions:
            with self.subTest(body=changed), patch("coding_routes.local_request"), \
                 patch("coding_routes.publish_snapshot") as publish:
                with self.assertRaises(HTTPException) as raised:
                    github_publish(SimpleNamespace(), changed)
                self.assertEqual(raised.exception.status_code, 409)
                publish.assert_not_called()

    def test_publish_rejects_base_sha_substitution_before_external_write(self):
        body = self.authorize_publish()
        changed = {**self.record, "revision": "d" * 40}
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=changed), \
             patch("coding_routes.publish_snapshot") as publish:
            with self.assertRaises(HTTPException) as raised:
                github_publish(SimpleNamespace(), body)
        self.assertEqual(raised.exception.status_code, 409)
        publish.assert_not_called()

    def test_browser_supplied_verification_is_ignored_for_publish_authorization(self):
        record = {**self.record, "history": [{"checks": {"exit_code": 1}}]}
        body = PublishApprovalRequest.model_validate({
            "issue": self.issue, "checkpoint_id": self.checkpoint_id,
            "approved": True, "consent_id": "e" * 32,
            "verification": {"status": "passed", "exit_code": 0},
        })
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=record):
            result = authorize_github_publish(SimpleNamespace(), body)
        authorization = AUTHORIZATIONS[result["authorization_id"]]
        self.assertEqual(authorization["state_fingerprint"],
                         _publish_state_fingerprint(self.issue, self.checkpoint_id, record))
        self.assertEqual(latest_verification(record["history"]), {"status": "failed", "exit_code": 1})


    def test_draft_pr_requires_a_distinct_explicit_approval(self):
        publication = self.server_publication()
        PUBLISHED[self.checkpoint_id] = publication
        body = PullRequestApprovalRequest(
            issue=self.issue, checkpoint_id=self.checkpoint_id, approved=False,
            consent_id="d" * 32,
        )
        with patch("coding_routes.local_request"), patch("coding_routes.open_pull_request") as open_pr:
            with self.assertRaises(HTTPException) as raised:
                authorize_github_pr(SimpleNamespace(), body)
        self.assertEqual(raised.exception.status_code, 422)
        open_pr.assert_not_called()

    def test_draft_pr_uses_server_publication_and_separate_authorization(self):
        publication = self.server_publication({
            **self.record, "history": [{"checks": {"exit_code": 1}}],
        }, publication_id="failed-verification-pub")
        record = {**self.record, "history": [{"reason": "tests failed", "checks": {"exit_code": 1}}]}
        body = self.authorize_pr(record, publication=publication)
        result, open_pr = self.pr_action(body, record, open_result={"number": 5, "draft": True})
        self.assertEqual(result["number"], 5)
        open_pr.assert_called_once_with(self.issue, publication, "Reviewed patch")

    def test_draft_pr_replay_returns_original_result_without_opening_another_pr(self):
        publication = self.server_publication()
        body = self.authorize_pr(publication=publication)
        first, open_pr = self.pr_action(body)
        replay, replay_open = self.pr_action(body)
        self.assertEqual(replay, first)
        open_pr.assert_called_once()
        replay_open.assert_not_called()

    def test_fresh_draft_pr_approval_for_same_publication_reuses_existing_pr(self):
        publication = self.server_publication()
        body_a = self.authorize_pr(publication=publication, consent_id="e" * 32)
        first, open_pr = self.pr_action(body_a)
        body_b = self.authorize_pr(publication=publication, consent_id="f" * 32)
        second, open_again = self.pr_action(body_b)
        self.assertEqual(second, first)
        open_pr.assert_called_once()
        open_again.assert_not_called()

    def test_old_draft_pr_approval_cannot_authorize_replacement_publication(self):
        publication_a = self.server_publication(publication_id="publication-A")
        body_a = self.authorize_pr(publication=publication_a, consent_id="1" * 32)
        record_b = {
            **self.record, "files": {**self.files, "chat.py": "answer = False\n"},
            "history": [{"checks": {"exit_code": 0}}],
        }
        body_b = self.authorize_publish(record_b, consent_id="2" * 32)
        result_b, _ = self.publish_action(body_b, record_b, publish_result={
            **self.publication, "branch": f"agent/issue-{self.issue}-bbbbbbbb",
        })
        self.assertEqual(result_b["branch"], f"agent/issue-{self.issue}-bbbbbbbb")
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=record_b), \
             patch("coding_routes.open_pull_request") as open_pr:
            with self.assertRaises(HTTPException) as raised:
                github_create_pr(SimpleNamespace(), body_a)
        self.assertEqual(raised.exception.status_code, 409)
        open_pr.assert_not_called()

    def test_draft_pr_rejects_active_run_before_checkpoint_or_github_access(self):
        publication = self.server_publication()
        body = self.authorize_pr(publication=publication)
        RUNS["active-run"] = {"status": "running"}
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read") as read_checkpoint, \
             patch("coding_routes.open_pull_request") as open_pr:
            with self.assertRaises(HTTPException) as raised:
                github_create_pr(SimpleNamespace(), body)
        self.assertEqual(raised.exception.status_code, 409)
        read_checkpoint.assert_not_called()
        open_pr.assert_not_called()

    def test_draft_pr_rejects_checkpoint_snapshot_changed_after_publication(self):
        publication = self.server_publication()
        body = self.authorize_pr(publication=publication)
        changed = {**self.record, "files": {**self.files, "chat.py": "answer = False\n"}}
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=changed), \
             patch("coding_routes.open_pull_request") as open_pr:
            with self.assertRaises(HTTPException) as raised:
                github_create_pr(SimpleNamespace(), body)
        self.assertEqual(raised.exception.status_code, 409)
        open_pr.assert_not_called()

    def test_draft_pr_rejects_base_sha_substitution(self):
        publication = self.server_publication()
        body = self.authorize_pr(publication=publication)
        changed = {**self.record, "revision": "d" * 40}
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=changed), \
             patch("coding_routes.open_pull_request") as open_pr:
            with self.assertRaises(HTTPException) as raised:
                github_create_pr(SimpleNamespace(), body)
        self.assertEqual(raised.exception.status_code, 409)
        open_pr.assert_not_called()

    def test_draft_pr_rejects_server_verification_substitution(self):
        publication = self.server_publication()
        body = self.authorize_pr(publication=publication)
        failed_record = {**self.record, "history": [{"reason": "latest", "checks": {"exit_code": 1}}]}
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=failed_record), \
             patch("coding_routes.open_pull_request") as open_pr:
            with self.assertRaises(HTTPException) as raised:
                github_create_pr(SimpleNamespace(), body)
        self.assertEqual(raised.exception.status_code, 409)
        open_pr.assert_not_called()

    def test_draft_pr_rejects_publication_branch_for_another_issue(self):
        publication = self.server_publication(branch="agent/issue-124-deadbeef")
        PUBLISHED[self.checkpoint_id] = publication
        body = PullRequestApprovalRequest(
            issue=self.issue, checkpoint_id=self.checkpoint_id, approved=True,
            consent_id="a" * 32,
        )
        with patch("coding_routes.local_request"), \
             patch("coding_routes.CheckpointStore.read", return_value=self.record), \
             patch("coding_routes.open_pull_request") as open_pr:
            with self.assertRaises(HTTPException) as raised:
                authorize_github_pr(SimpleNamespace(), body)
        self.assertEqual(raised.exception.status_code, 409)
        open_pr.assert_not_called()

    def test_draft_pr_rejects_issue_checkpoint_or_summary_substitution(self):
        publication = self.server_publication()
        body = self.authorize_pr(publication=publication)
        substitutions = [
            PullRequestRequest(issue=self.issue + 1, checkpoint_id=self.checkpoint_id,
                               summary=body.summary, authorization_id=body.authorization_id),
            PullRequestRequest(issue=self.issue, checkpoint_id="d" * 32,
                               summary=body.summary, authorization_id=body.authorization_id),
            PullRequestRequest(issue=self.issue, checkpoint_id=self.checkpoint_id,
                               summary="Different approved text", authorization_id=body.authorization_id),
        ]
        for changed in substitutions:
            with self.subTest(body=changed), patch("coding_routes.local_request"), \
                 patch("coding_routes.open_pull_request") as open_pr:
                with self.assertRaises(HTTPException) as raised:
                    github_create_pr(SimpleNamespace(), changed)
                self.assertEqual(raised.exception.status_code, 409)
                open_pr.assert_not_called()

    def test_new_run_cannot_start_until_draft_pr_operation_finishes(self):
        publication = self.server_publication()
        pr_body = self.authorize_pr(publication=publication)
        start_body = self.authorize_start_request(consent_id="a" * 32)
        open_started = threading.Event()
        finish_open = threading.Event()
        start_lock_attempted = threading.Event()
        start_finished = threading.Event()
        route_result, start_result, start_errors = [], [], []

        def blocking_open(*args):
            open_started.set()
            if not finish_open.wait(5):
                raise AssertionError("Timed out waiting to finish the mocked GitHub PR operation")
            return {"number": 9, "draft": True}

        def create_pr():
            route_result.append(github_create_pr(SimpleNamespace(), pr_body))

        def start_run():
            try:
                start_result.append(start(SimpleNamespace(), start_body))
            except BaseException as exc:
                start_errors.append(exc)
            finally:
                start_finished.set()

        route_thread = Thread(target=create_pr, name="draft-pr-route-test")
        observable_lock = ObservableRouteLock("start-route-test", start_lock_attempted)
        try:
            with patch("coding_routes.local_request"), \
                 patch("coding_routes.LOCK", observable_lock), \
                 patch("coding_routes.CheckpointStore.read", return_value=self.record), \
                 patch("coding_routes.open_pull_request", side_effect=blocking_open), \
                 patch("coding_routes._start_snapshot", return_value=(
                     dict(self.start_state), self.source_snapshot, None
                 )), \
                 patch("coding_routes.run_worker"):

                route_thread.start()
                self.assertTrue(open_started.wait(2), "PR operation did not begin")
                starter_thread = Thread(target=start_run, name="start-route-test")
                starter_thread.start()
                self.assertTrue(start_lock_attempted.wait(2), "start route did not attempt the shared lock")
                self.assertFalse(start_finished.wait(0.15),
                                 "A new coding run started while the draft-PR operation held the lock")
                finish_open.set()
                route_thread.join(2)
                starter_thread.join(2)
                self.assertFalse(route_thread.is_alive())
                self.assertFalse(starter_thread.is_alive())
        finally:
            finish_open.set()
            route_thread.join(2)

        self.assertEqual(route_result, [{"number": 9, "draft": True}])
        self.assertEqual(start_errors, [])
        self.assertEqual(len(start_result), 1)
        self.assertIn("run_id", start_result[0])

    def test_draft_pr_api_returns_409_for_active_run(self):
        publication = self.server_publication()
        body = self.authorize_pr(publication=publication)
        RUNS["active-run"] = {"status": "running"}
        app = FastAPI()
        app.include_router(router)
        token = "test-coding-token-" + ("x" * 24)
        payload = {
            "issue": self.issue, "checkpoint_id": self.checkpoint_id,
            "summary": body.summary, "authorization_id": body.authorization_id,
        }
        with patch.dict(os.environ, {"MY_AI_AGENT_CODING_TOKEN": token}), \
             patch("coding_routes.CheckpointStore.read") as read_checkpoint, \
             patch("coding_routes.open_pull_request") as open_pr:
            response = TestClient(
                app, base_url="http://localhost", client=("127.0.0.1", 54321)
            ).post(
                "/api/coding/github/pull-request", json=payload,
                headers={"x-coding-token": token, "origin": "http://localhost"},
            )
        self.assertEqual(response.status_code, 409)
        read_checkpoint.assert_not_called()
        open_pr.assert_not_called()

    def test_cancelled_run_returns_its_saved_checkpoint_id(self):
        run_id = "test-run-checkpoint"
        checkpoint_id = "a" * 32
        stop = threading.Event()
        RUNS[run_id] = {"status": "running", "events": [], "stop": stop, "result": None}

        def cancel_after_checkpoint(number, event, emit, **kwargs):
            emit("checkpoint", {"id": checkpoint_id, "issue": number})
            raise CodingCancelled("Coding run cancelled.")

        try:
            with patch("coding_routes.run_chain", side_effect=cancel_after_checkpoint), \
                 patch("coding_routes.CheckpointStore.read", return_value={"id": checkpoint_id}):
                run_worker(run_id, 123, stop, [], None)
            self.assertEqual(RUNS[run_id]["status"], "cancelled")
            self.assertEqual(RUNS[run_id]["result"]["checkpoint_id"], checkpoint_id)
        finally:
            RUNS.pop(run_id, None)


if __name__ == "__main__":
    unittest.main()

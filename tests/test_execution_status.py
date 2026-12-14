import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
from unittest.mock import patch

import storage


class ExecutionStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_patch = patch.object(storage, "DB_PATH", Path(self.temp_dir.name) / "agent.sqlite3")
        self.db_patch.start()
        storage.init_db()
        with storage.connect() as db:
            db.execute(
                """INSERT INTO conversations (id, title, created_at, updated_at)
                   VALUES (?, ?, ?, ?)""",
                ("conversation-1", "Test", storage.now(), storage.now()),
            )

    def tearDown(self):
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def test_events_are_sequenced_and_latest_state_is_persisted(self):
        storage.start_execution("run-1", "conversation-1")
        first = storage.append_execution_event(
            "run-1", "run_start", "running", detail="Request accepted"
        )
        second = storage.append_execution_event(
            "run-1", "tool_start", "running",
            step_id="call-1", detail="mcp_search_calendar_events",
        )
        third = storage.append_execution_event(
            "run-1", "tool_end", "completed",
            step_id="call-1", detail="mcp_search_calendar_events",
        )
        self.assertEqual((first, second, third), (1, 2, 3))
        result = storage.get_execution("run-1", after_seq=1)
        self.assertEqual([event["seq"] for event in result["events"]], [2, 3])
        self.assertEqual(result["run"]["latest_seq"], 3)
        self.assertEqual(result["run"]["status"], "running")

    def test_response_ready_is_not_reported_as_task_completion(self):
        storage.start_execution("run-response-ready", "conversation-1")
        storage.append_execution_event(
            "run-response-ready",
            "response_ready",
            "response_ready",
            detail="Response generated; task completion was not independently confirmed.",
        )
        result = storage.get_execution("run-response-ready")
        self.assertEqual(result["run"]["status"], "response_ready")
        self.assertEqual(result["events"][-1]["kind"], "response_ready")
        self.assertNotEqual(result["run"]["status"], "completed")

    def test_tool_step_failure_does_not_end_the_parent_run(self):
        storage.start_execution("run-step-failure", "conversation-1")
        storage.append_execution_event(
            "run-step-failure", "tool_start", "running",
            step_id="call-1", detail="mcp_search_calendar_events",
        )
        storage.append_execution_event(
            "run-step-failure", "tool_failed", "failed",
            step_id="call-1", detail="mcp_search_calendar_events",
        )
        result = storage.get_execution("run-step-failure")
        self.assertEqual(result["run"]["status"], "running")
        self.assertEqual(result["events"][-1]["status"], "failed")

    def test_approval_pause_and_terminal_failure_are_distinct(self):
        storage.start_execution("run-2", "conversation-1")
        storage.append_execution_event(
            "run-2", "approval_needed", "waiting_for_approval",
            detail="Calendar changes await your review",
        )
        self.assertEqual(
            storage.get_execution("run-2")["run"]["status"],
            "waiting_for_approval",
        )
        storage.append_execution_event(
            "run-2", "run_failed", "failed", detail="The request could not be completed"
        )
        self.assertEqual(storage.get_execution("run-2")["run"]["status"], "failed")

    def test_execution_links_to_originating_message_and_recovers_attachments(self):
        message_id = storage.save_message(
            "conversation-1",
            "user",
            "Prepare my project report.",
            images=["image-data"],
            document={"path": "report.txt", "content": "source"},
        )
        storage.start_execution(
            "run-origin",
            "conversation-1",
            origin_message_id=message_id,
        )
        storage.append_execution_event(
            "run-origin", "run_start", "running"
        )
        storage.append_execution_event(
            "run-origin", "run_failed", "failed",
            detail="The request could not be completed",
        )

        execution = storage.get_execution("run-origin")
        self.assertEqual(execution["run"]["origin_message_id"], message_id)
        recoverable = storage.get_latest_recoverable_execution("conversation-1")
        self.assertEqual(recoverable["run"]["run_id"], "run-origin")
        self.assertEqual(
            recoverable["originating_message"]["content"],
            "Prepare my project report.",
        )
        self.assertEqual(
            recoverable["originating_message"]["images"], ["image-data"]
        )
        self.assertEqual(
            recoverable["originating_message"]["document"],
            {"path": "report.txt", "content": "source"},
        )

    def test_resumed_execution_preserves_root_request_and_prior_events(self):
        message_id = storage.save_message(
            "conversation-1", "user", "Schedule my rehearsal."
        )
        storage.start_execution(
            "run-first", "conversation-1",
            origin_message_id=message_id,
        )
        storage.append_execution_event(
            "run-first", "tool_start", "running",
            step_id="call-1", detail="mcp_create_calendar_events",
        )
        storage.append_execution_event(
            "run-first", "run_failed", "failed"
        )

        continuation_id = storage.save_message(
            "conversation-1", "user", "Complete it."
        )
        storage.start_execution(
            "run-second", "conversation-1",
            origin_message_id=continuation_id,
            resume_of_run_id="run-first",
        )
        storage.append_execution_event(
            "run-second", "tool_failed", "failed",
            step_id="call-1", detail="mcp_create_calendar_events",
        )
        storage.append_execution_event("run-second", "run_failed", "failed")

        execution = storage.get_execution("run-second")
        self.assertEqual(
            execution["run"]["origin_message_id"], continuation_id
        )
        self.assertEqual(execution["run"]["resume_of_run_id"], "run-first")

        recoverable = storage.get_latest_recoverable_execution("conversation-1")
        self.assertEqual(
            recoverable["originating_message"]["id"], message_id
        )
        self.assertEqual(
            recoverable["originating_message"]["content"],
            "Schedule my rehearsal.",
        )
        self.assertEqual(recoverable["run"]["origin_message_id"], continuation_id)
        self.assertEqual(
            [event["run_id"] for event in recoverable["events"]],
            ["run-first", "run-first", "run-second", "run-second"],
        )

    def test_latest_completed_run_prevents_stale_failure_recovery(self):
        message_id = storage.save_message(
            "conversation-1", "user", "Create a document."
        )
        storage.start_execution(
            "run-failed", "conversation-1",
            origin_message_id=message_id,
        )
        storage.append_execution_event("run-failed", "run_failed", "failed")
        storage.start_execution(
            "run-complete", "conversation-1",
            origin_message_id=message_id,
        )
        storage.append_execution_event(
            "run-complete", "run_completed", "completed"
        )
        self.assertIsNone(
            storage.get_latest_recoverable_execution("conversation-1")
        )

    def test_declined_approval_is_not_automatically_recovered(self):
        message_id = storage.save_message(
            "conversation-1", "user", "Send the email."
        )
        storage.start_execution(
            "run-declined", "conversation-1",
            origin_message_id=message_id,
        )
        storage.append_execution_event(
            "run-declined", "approval_needed", "waiting_for_approval"
        )
        storage.append_execution_event(
            "run-declined", "approval_resolved", "failed",
            detail="User declined",
        )
        self.assertIsNone(
            storage.get_latest_recoverable_execution("conversation-1")
        )

    def test_latest_execution_is_scoped_to_conversation(self):
        storage.start_execution("run-3", "conversation-1")
        storage.append_execution_event("run-3", "run_start", "running")
        result = storage.get_latest_execution("conversation-1")
        self.assertEqual(result["run"]["run_id"], "run-3")

    def test_event_details_are_bounded(self):
        storage.start_execution("run-4", "conversation-1")
        storage.append_execution_event(
            "run-4", "run_start", "running", detail="x" * 500
        )
        detail = storage.get_execution("run-4")["events"][0]["detail"]
        self.assertEqual(len(detail), 160)

    def test_unknown_run_is_not_found(self):
        self.assertIsNone(storage.get_execution("missing"))


    def test_multiple_approvals_keep_run_paused_until_all_are_resolved(self):
        storage.start_execution("run-multi-approval", "conversation-1")
        storage.append_execution_event(
            "run-multi-approval", "approval_needed", "waiting_for_approval",
            step_id="calendar", detail="Calendar approval",
        )
        storage.append_execution_event(
            "run-multi-approval", "approval_needed", "waiting_for_approval",
            step_id="email", detail="Email approval",
        )
        storage.append_execution_event(
            "run-multi-approval", "tool_failed", "failed",
            step_id="other", detail="An unrelated proposal could not be prepared",
        )
        storage.append_execution_event(
            "run-multi-approval", "approval_resolved", "waiting_for_approval",
            step_id="calendar", detail="Calendar approved",
        )
        self.assertEqual(
            storage.get_execution("run-multi-approval")["run"]["status"],
            "waiting_for_approval",
        )
        storage.append_execution_event(
            "run-multi-approval", "approval_resolved", "completed",
            step_id="email", detail="Email approved",
        )
        self.assertEqual(
            storage.get_execution("run-multi-approval")["run"]["status"],
            "completed",
        )

    def test_concurrent_approval_resolutions_cannot_leave_run_stuck(self):
        storage.start_execution("run-concurrent-approval", "conversation-1")
        for step in ("calendar", "email"):
            storage.append_execution_event(
                "run-concurrent-approval", "approval_needed",
                "waiting_for_approval", step_id=step,
                detail=f"{step} approval",
            )

        barrier = Barrier(2)

        def resolve(step):
            barrier.wait()
            return storage.resolve_execution_approval(
                "run-concurrent-approval",
                detail=f"{step} approved",
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(resolve, ("calendar", "email")))

        result = storage.get_execution("run-concurrent-approval")
        self.assertCountEqual(outcomes, ["waiting_for_approval", "completed"])
        self.assertEqual(result["run"]["status"], "completed")
        resolved = [
            event for event in result["events"]
            if event["kind"] == "approval_resolved"
        ]
        self.assertEqual(len(resolved), 2)
        self.assertEqual(resolved[-1]["status"], "completed")

    def test_restart_marks_in_flight_runs_interrupted(self):
        storage.start_execution("run-restart", "conversation-1")
        storage.append_execution_event("run-restart", "run_start", "running")
        storage.init_db()
        result = storage.get_execution("run-restart")
        self.assertEqual(result["run"]["status"], "interrupted")

    def test_approval_resolution_is_recorded_as_a_terminal_event(self):
        storage.start_execution("run-approval", "conversation-1")
        storage.append_execution_event(
            "run-approval", "approval_needed", "waiting_for_approval",
            detail="Calendar changes await your review",
        )
        storage.append_execution_event(
            "run-approval", "approval_resolved", "completed",
            detail="Calendar changes approved and completed",
        )
        result = storage.get_execution("run-approval")
        self.assertEqual(result["run"]["status"], "completed")
        self.assertEqual(result["events"][-1]["kind"], "approval_resolved")


if __name__ == "__main__":
    unittest.main()

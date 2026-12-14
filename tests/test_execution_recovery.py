import unittest

from execution_recovery import (
    is_potentially_mutating_tool,
    recovery_system_instruction,
    recovery_write_boundary,
    recovery_matches_latest_turn,
)


class ExecutionRecoveryTests(unittest.TestCase):

    def test_mutating_tools_are_classified_conservatively(self):
        self.assertTrue(is_potentially_mutating_tool("mcp_create_calendar_events"))
        self.assertTrue(is_potentially_mutating_tool("mcp_send_gmail_message"))
        self.assertTrue(is_potentially_mutating_tool("mcp_mac_create_document"))
        self.assertTrue(is_potentially_mutating_tool("mcp_approve_google_task_change"))
        self.assertTrue(is_potentially_mutating_tool("mcp_mark_google_task_completed"))
        self.assertFalse(is_potentially_mutating_tool("mcp_search_calendar_events"))
        self.assertFalse(is_potentially_mutating_tool("mcp_get_gmail_message"))

    def test_recovery_requires_latest_user_turn_to_match_failed_run(self):
        candidate = {
            "run": {"origin_message_id": 42},
            "originating_message": {"id": 10, "content": "Original request"},
        }
        self.assertTrue(
            recovery_matches_latest_turn(
                candidate,
                {"id": 42, "content": "Complete it"},
            )
        )
        self.assertFalse(
            recovery_matches_latest_turn(
                candidate,
                {"id": 43, "content": "A new unrelated request"},
            )
        )
        self.assertFalse(recovery_matches_latest_turn(candidate, None))

    def test_completed_and_uncertain_writes_are_separated(self):
        events = [
            {"kind": "tool_start", "step_id": "c1", "detail": "mcp_mac_create_document"},
            {"kind": "tool_end", "step_id": "c1", "detail": "mcp_mac_create_document"},
            {"kind": "tool_start", "step_id": "c2", "detail": "mcp_send_gmail_message"},
            {"kind": "tool_start", "step_id": "c3", "detail": "mcp_update_calendar_event"},
            {"kind": "tool_failed", "step_id": "c3", "detail": "mcp_update_calendar_event"},
            {"kind": "tool_start", "step_id": "c4", "detail": "mcp_create_google_task"},
        ]
        boundary = recovery_write_boundary(events)
        self.assertEqual(
            boundary["completed"], ["mcp_mac_create_document"]
        )
        self.assertEqual(
            boundary["uncertain"],
            ["mcp_create_google_task", "mcp_send_gmail_message",
             "mcp_update_calendar_event"],
        )
        self.assertEqual(
            set(boundary["blocked_tools"]),
            {
                "mcp_mac_create_document",
                "mcp_send_gmail_message",
                "mcp_update_calendar_event",
                "mcp_create_google_task",
            },
        )

    def test_recovery_instruction_contains_only_bounded_outcome_metadata(self):
        instruction = recovery_system_instruction(
            "Original task: prepare the report.",
            {"status": "interrupted"},
            [
                {"kind": "tool_start", "step_id": "c1",
                 "detail": "mcp_send_gmail_message"},
            ],
        )
        self.assertIn("Original task: prepare the report.", instruction)
        self.assertIn("mcp_send_gmail_message", instruction)
        self.assertIn("uncertain outcomes", instruction)
        self.assertIn("read-only retrieval tools", instruction)
        self.assertNotIn("arguments", instruction.lower())


if __name__ == "__main__":
    unittest.main()

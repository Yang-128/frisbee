import unittest

from tool_loading import (
    EXPAND_TOOL_NAME,
    select_initial_tools,
    select_initial_apps,
    expand_apps,
    tool_name,
    should_skip_tool_registry,
    is_contextual_continuation,
    required_apps_for_continuation,
)


class ToolLoadingTests(unittest.TestCase):

    def setUp(self):
        self.registry = [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": name,
                    "parameters": {},
                },
            }
            for name in (
                "mcp_search_gmail_messages",
                "mcp_get_gmail_message",
                "mcp_get_gmail_thread",
                "mcp_send_gmail_message",
                "mcp_search_calendar_events",
                "mcp_create_calendar_events",
                "mcp_search_google_tasks",
                "mcp_propose_google_task_change",
                "mcp_web_search",
                "mcp_web_fetch",
                "mcp_mac_search_files",
                "mcp_mac_read_file",
                "mcp_mac_create_document",
                "mcp_search_conversations",
                "mcp_get_current_time",
                "app_summarize_text",
                "app_draft_text",
            )
        ]

    def names(self, tools):
        return {tool_name(tool) for tool in tools}

    def test_general_question_has_no_tools(self):
        tools, mode = select_initial_tools(
            "Explain quadratic equations.", self.registry
        )
        self.assertEqual(tools, [])
        self.assertEqual(mode, "general")

    def test_greetings_skip_registry_and_tool_loading(self):
        for message in ("Hi", "Hello!", "Good morning"):
            with self.subTest(message=message):
                self.assertTrue(should_skip_tool_registry(message))
                self.assertEqual(
                    select_initial_tools(message, self.registry),
                    ([], "general"),
                )

    def test_clear_general_knowledge_question_skips_registry(self):
        message = "What is a prime number?"
        self.assertTrue(should_skip_tool_registry(message))
        self.assertEqual(
            select_initial_tools(message, self.registry),
            ([], "general"),
        )

    def test_personal_or_current_data_question_does_not_skip_registry(self):
        for message in ("What is my schedule today?", "What are the latest AI updates?"):
            with self.subTest(message=message):
                self.assertFalse(should_skip_tool_registry(message))

    def test_numeric_calculations_do_not_take_the_no_tool_fast_path(self):
        self.assertFalse(should_skip_tool_registry("Calculate 15% of 80."))
        self.assertFalse(should_skip_tool_registry("Convert 12 km to miles."))

    def test_continuation_is_recognized_for_contextual_recovery(self):
        self.assertTrue(is_contextual_continuation("Complete it"))
        self.assertTrue(is_contextual_continuation("Go ahead."))
        self.assertFalse(is_contextual_continuation("What is a prime number?"))

    def test_schedule_followup_complete_it_recovers_calendar_and_tasks_scope(self):
        required = required_apps_for_continuation(
            "Complete it",
            "Please schedule my week and organize my agenda.",
            self.registry,
        )
        self.assertEqual(
            required,
            ["google_calendar", "google_tasks"],
        )

    def test_non_continuation_does_not_inherit_previous_app_scope(self):
        self.assertIsNone(
            required_apps_for_continuation(
                "What is a prime number?",
                "Please schedule my week.",
                self.registry,
            )
        )

    def test_initial_selection_returns_app_ids(self):
        apps, mode = select_initial_apps(
            "Check my emails.", self.registry
        )
        self.assertEqual(apps, ["gmail"])
        self.assertEqual(mode, "scoped")

    def test_email_read_does_not_load_send(self):
        tools, mode = select_initial_tools(
            "Check my emails.", self.registry
        )
        self.assertEqual(mode, "scoped")
        self.assertEqual(self.names(tools), {
            "mcp_search_gmail_messages",
            "mcp_get_gmail_message",
            "mcp_get_gmail_thread",
            EXPAND_TOOL_NAME,
        })

    def test_email_send_loads_proposal_tool(self):
        tools, _ = select_initial_tools(
            "Send an email to my teacher.", self.registry
        )
        self.assertIn(
            "mcp_send_gmail_message", self.names(tools)
        )

    def test_web_search_is_scoped(self):
        tools, _ = select_initial_tools(
            "Search the web for Python updates.", self.registry
        )
        self.assertEqual(self.names(tools), {
            "mcp_web_search",
            "mcp_web_fetch",
            EXPAND_TOOL_NAME,
        })

    def test_summarize_request_selects_writing_app(self):
        apps, mode = select_initial_apps(
            "Summarize this source text.", self.registry
        )
        self.assertEqual(apps, ["writing"])
        self.assertEqual(mode, "scoped")

    def test_multi_service_request(self):
        tools, _ = select_initial_tools(
            "Organize my calendar and Google Tasks.",
            self.registry,
        )
        names = self.names(tools)
        self.assertIn("mcp_search_calendar_events", names)
        self.assertIn("mcp_search_google_tasks", names)
        self.assertNotIn("mcp_search_gmail_messages", names)

    def test_ambiguous_followup_has_full_access(self):
        tools, mode = select_initial_tools(
            "Do it.", self.registry
        )
        self.assertEqual(tools, self.registry)
        self.assertEqual(mode, "full")

    def test_dynamic_expansion(self):
        tools, _ = select_initial_tools(
            "Check my emails.", self.registry
        )
        expanded = expand_apps(
            tools, self.registry, ["google_calendar"]
        )
        names = self.names(expanded)
        self.assertIn("mcp_search_gmail_messages", names)
        self.assertIn("mcp_search_calendar_events", names)
        self.assertIn(EXPAND_TOOL_NAME, names)

    def test_full_expansion_removes_virtual_tool(self):
        tools, _ = select_initial_tools(
            "Check my emails.", self.registry
        )
        expanded = expand_apps(
            tools, self.registry, ["all"]
        )
        self.assertEqual(expanded, self.registry)
        self.assertNotIn(EXPAND_TOOL_NAME, self.names(expanded))

    def test_digest_remains_read_only(self):
        tools, mode = select_initial_tools(
            "Do I have new emails?",
            self.registry,
            daily_digest=True,
        )
        self.assertEqual(mode, "digest")
        self.assertEqual(self.names(tools), {
            "mcp_search_gmail_messages",
            "mcp_get_gmail_message",
            "mcp_get_gmail_thread",
        })

    def test_image_request_remains_unrestricted(self):
        tools, mode = select_initial_tools(
            "Explain this.",
            self.registry,
            has_images=True,
        )
        self.assertEqual(mode, "full")
        self.assertEqual(tools, self.registry)

    def test_external_information_not_treated_as_general(self):
        tools, mode = select_initial_tools(
            "Explain what happened today.", self.registry
        )
        self.assertEqual(mode, "full")

    def test_invalid_group_rejected(self):
        with self.assertRaises(ValueError):
            expand_apps(
                [], self.registry, ["nonexistent"]
            )

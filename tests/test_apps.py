import unittest
from unittest.mock import patch
from types import SimpleNamespace

from apps import app_id_for_tool, get_app_catalog
import app
from tools import TOOL_DEFINITIONS, execute_tool


class AppRegistryTests(unittest.TestCase):
    def setUp(self):
        policy_patch = patch("gemini_policy.require_general_gemini_policy")
        policy_patch.start()
        self.addCleanup(policy_patch.stop)

    def test_existing_mcp_capabilities_belong_to_app_owned_apps(self):
        definitions = [
            {"function": {
                "name": "mcp_search_gmail_messages",
                "description": "Search received mail.",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                },
            }},
            {"function": {
                "name": "mcp_send_gmail_message",
                "description": "Prepare an email.",
                "parameters": {"type": "object"},
            }},
            {"function": {
                "name": "mcp_search_calendar_events",
                "description": "Search calendar events.",
                "parameters": {"type": "object"},
            }},
        ]

        apps = get_app_catalog(definitions)

        by_id = {app["id"]: app for app in apps}
        self.assertEqual(
            [capability["id"] for capability in by_id["gmail"]["capabilities"]],
            ["gmail.search_gmail_messages", "gmail.send_gmail_message"],
        )
        self.assertTrue(
            by_id["gmail"]["capabilities"][1]["requires_approval"]
        )
        self.assertEqual(
            by_id["google_calendar"]["capabilities"][0]["tool_name"],
            "mcp_search_calendar_events",
        )

    def test_unknown_tools_are_not_implicitly_workflow_safe(self):
        definition = {"function": {
            "name": "mcp_new_unknown_action",
            "description": "An unclassified action.",
            "parameters": {"type": "object"},
        }}

        apps = get_app_catalog([definition])

        self.assertEqual(apps[0]["id"], "other")
        self.assertFalse(apps[0]["capabilities"][0]["workflow_supported"])
        self.assertEqual(app_id_for_tool("mcp_new_unknown_action"), "other")

    def test_apps_endpoint_exposes_registered_app_and_capability_metadata(self):
        definitions = [{
            "type": "function",
            "function": {
                "name": "mcp_search_gmail_messages",
                "description": "Search received mail.",
                "parameters": {"type": "object"},
            },
        }]

        with patch.object(app, "get_all_tool_definitions", return_value=definitions):
            payload = app.apps_status()

        self.assertEqual(payload[0]["id"], "gmail")
        self.assertEqual(payload[0]["name"], "Gmail")
        self.assertEqual(
            payload[0]["capabilities"][0]["id"],
            "gmail.search_gmail_messages",
        )

    def test_app_owned_writing_capabilities_are_registered_and_executable(self):
        names = {
            tool["function"]["name"]
            for tool in TOOL_DEFINITIONS
        }
        self.assertIn("app_summarize_text", names)
        self.assertIn("app_draft_text", names)
        self.assertEqual(
            app_id_for_tool("app_summarize_text"),
            "writing",
        )

        response = SimpleNamespace(
            choices=[SimpleNamespace(
                message=SimpleNamespace(content="A concise summary.")
            )],
            usage=None,
        )
        with (
            patch("providers.is_free_model", return_value=True),
            patch("providers.get_provider_client") as provider,
        ):
            provider.return_value.chat.completions.create.return_value = response
            result = execute_tool(
                "app_summarize_text",
                {"text": "Source material"},
                provider="gemini",
                model="test-model",
            )

        self.assertEqual(result, "A concise summary.")


if __name__ == "__main__":
    unittest.main()

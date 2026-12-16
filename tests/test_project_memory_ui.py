import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ProjectMemoryComposerTests(unittest.TestCase):
    def test_project_memory_toggle_is_unchecked_by_default(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn(
            '<input id="project-memory-toggle" type="checkbox">',
            html,
        )
        self.assertNotIn(
            '<input id="project-memory-toggle" type="checkbox" checked',
            html,
        )

    def test_chat_request_scope_defaults_off_and_rejects_legacy_key(self):
        from pydantic import ValidationError
        from chat import ChatRequest

        request = ChatRequest(
            conversation_id="conversation-1",
            message="Personal by default",
        )
        self.assertIsNone(request.project_key)

        with self.assertRaises(ValidationError):
            ChatRequest(
                conversation_id="conversation-1",
                message="Legacy scope must not be accepted",
                project_key="my-ai-agent",
            )

    def test_one_turn_flag_is_consumed_before_unsupported_image_early_return(self):
        source = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        method = source[source.index("async function sendMessage(text) {"):source.index("\nform.addEventListener", source.index("async function sendMessage(text) {"))]
        capture = method.index('const projectKey = projectMemoryToggle?.checked ? "frisbee" : null;')
        consume = method.index("if (projectMemoryToggle) projectMemoryToggle.checked = false;")
        guard = method.index("if (!modelInfo?.capabilities?.image)")
        early_return = method.index('alert("The selected model does not support image input.')
        self.assertLess(capture, consume)
        self.assertLess(consume, guard)
        self.assertLess(guard, early_return)
        self.assertIn("return;", method[early_return:])

    def test_one_turn_flag_is_consumed_before_image_conversion_failure_early_return(self):
        source = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        method_start = source.index("async function sendMessage(text) {")
        method_end = source.index("\nform.addEventListener", method_start)
        method = source[method_start:method_end]
        consume = method.index("if (projectMemoryToggle) projectMemoryToggle.checked = false;")
        conversion = method.index("imageData = await Promise.all(attachedFiles.map(fileToDataUrl));")
        failure = method.index("alert(error.message);", conversion)
        early_return = method.index("return;", failure)
        self.assertLess(consume, conversion)
        self.assertLess(conversion, failure)
        self.assertLess(failure, early_return)

    def test_project_key_is_captured_before_the_checkbox_is_cleared(self):
        source = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        method_start = source.index("async function sendMessage(text) {")
        method_end = source.index("\nform.addEventListener", method_start)
        method = source[method_start:method_end]
        capture = method.index('const projectKey = projectMemoryToggle?.checked ? "frisbee" : null;')
        consume = method.index("if (projectMemoryToggle) projectMemoryToggle.checked = false;")
        payload = method.index("project_key: projectKey")
        self.assertLess(capture, consume)
        self.assertLess(consume, payload)


class CodingMemoryOptInTests(unittest.TestCase):
    def test_coding_mode_memory_is_default_off_forwarded_and_consumed_once(self):
        html = (ROOT / "static" / "coding.html").read_text(encoding="utf-8")
        js = (ROOT / "static" / "coding.js").read_text(encoding="utf-8")
        routes = (ROOT / "coding_routes.py").read_text(encoding="utf-8")
        self.assertIn('id="include-workplace-memory"', html)
        self.assertIn("include_workplace_memory: includeWorkplaceMemory", js)
        start = js[js.index('byId("start").addEventListener'):js.index('byId("stop").addEventListener')]
        capture = start.index('const includeWorkplaceMemory = byId("include-workplace-memory").checked;')
        consume = start.index('byId("include-workplace-memory").checked = false;')
        payload = start.index("include_workplace_memory: includeWorkplaceMemory")
        self.assertLess(capture, consume)
        self.assertLess(consume, payload)
        self.assertIn("include_workplace_memory: bool = False", routes)


if __name__ == "__main__":
    unittest.main()

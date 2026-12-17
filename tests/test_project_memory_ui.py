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
        self.assertEqual(html.count('id="include-workplace-memory"'), 1)
        self.assertIn("include_workplace_memory: includeWorkplaceMemory", js)
        start = js[js.index('byId("start").addEventListener'):js.index('byId("stop").addEventListener')]
        capture = start.index('const includeWorkplaceMemory = byId("include-workplace-memory").checked;')
        consume = start.index('byId("include-workplace-memory").checked = false;')
        payload = start.index("include_workplace_memory: includeWorkplaceMemory")
        self.assertLess(capture, consume)
        self.assertLess(consume, payload)
        self.assertIn("include_workplace_memory: bool = False", routes)


class CodingAuthorizationLifecycleUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (ROOT / "static" / "coding.js").read_text(encoding="utf-8")

    def test_start_context_changes_invalidate_pending_start_authorization(self):
        source = self.source
        self.assertIn('for (const id of ["model-1", "model-2", "model-3"]) byId(id).addEventListener("change"', source)
        for event in (
            'byId("use-github-source").addEventListener("change"',
            'byId("include-workplace-memory").addEventListener("change"',
        ):
            self.assertIn(event, source)
        self.assertNotIn("paid-approved", source)
        self.assertNotIn("paid-budget-usd", source)
        model_handlers = source[source.index('for (const id of ["model-1", "model-2", "model-3"])'):source.index('byId("use-github-source").addEventListener')]
        self.assertIn("invalidateStartConsent();", model_handlers)
        catalog = source[source.index('byId("discover").addEventListener'):source.index('byId("delete-checkpoint").addEventListener')]
        self.assertIn("invalidateStartConsent();", catalog)

    def test_issue_checkpoint_and_github_identity_changes_invalidate_publication_and_pr(self):
        source = self.source
        checkpoint = source[source.index('byId("checkpoint").addEventListener("change"'):source.index('byId("discover").addEventListener')]
        self.assertIn("invalidateAllCodingConsent();", checkpoint)
        issue = source[source.index('byId("issue").addEventListener("change"'):source.index('byId("external-sessions").addEventListener')]
        self.assertIn("invalidateAllCodingConsent();", issue)
        for identifier in ("github-connect", "github-disconnect"):
            start = source.index(f'byId("{identifier}").addEventListener')
            end = source.find('\nbyId(', start + 1)
            if end < 0:
                end = len(source)
            self.assertIn("invalidateAllCodingConsent();", source[start:end])
        self.assertIn('byId("token").addEventListener("change", () => {\n  invalidateAllCodingConsent();', source)
        sessions = source[source.index('byId("external-sessions").addEventListener'):source.index('byId("external-export").addEventListener')]
        self.assertIn("invalidateAllCodingConsent();", sessions)

    def test_one_time_start_approval_is_consumed_even_for_validation_failure(self):
        start = self.source[self.source.index('byId("start").addEventListener'):self.source.index('byId("stop").addEventListener')]
        capture = start.index('const approved = byId("approved").checked;')
        consume = start.index('byId("approved").checked = false;')
        validation = start.index('if (!Number.isInteger(issue)')
        self.assertLess(capture, consume)
        self.assertLess(consume, validation)
        self.assertIn('finally {\n    byId("approved").checked = false;', start)
        self.assertIn('byId("include-workplace-memory").checked = false;', start)
        self.assertIn('pendingStartAuthorization = null;', start)

    def test_publish_and_pr_approvals_are_consumed_locked_and_summary_is_bound(self):
        source = self.source
        publish = source[source.index('byId("publish-github").addEventListener'):source.index('byId("open-github-pr").addEventListener')]
        pr = source[source.index('byId("open-github-pr").addEventListener'):]
        for handler in (publish, pr):
            self.assertIn('busy(true);', handler)
            self.assertIn('byId("stop").disabled = true;', handler)
            self.assertIn('busy(false);', handler)
            self.assertIn('finally {', handler)
        self.assertIn('byId("publish-approved").checked = false;', publish)
        self.assertIn('byId("pr-approved").checked = false;', pr)
        self.assertIn("publication?.base_branch", source)
        self.assertIn("publication?.base_branch_sha", source)
        self.assertIn('if (byId("result").textContent !== summary) invalidatePullRequestConsent();', source)
        self.assertIn("function resetOnRejectedAuthorization(error)", source)
        self.assertIn("status === 408", source)
        self.assertIn("status === 429", source)
        self.assertIn("status >= 500", source)

    def test_pr_success_message_requires_confirmed_open_draft_response(self):
        pr = self.source[self.source.index('byId("open-github-pr").addEventListener'):]
        guard = pr.index('result.state !== "open" || result.draft !== true')
        success = pr.index('"Draft PR #" + result.number + " opened: " + result.url')
        self.assertLess(guard, success)
        self.assertIn("Review GitHub manually before retrying.", pr[guard:success])


if __name__ == "__main__":
    unittest.main()

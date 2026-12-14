import unittest

from reasoning import (
    choose_auto_reasoning_effort,
    reasoning_capabilities,
    reasoning_request_kwargs,
    resolve_reasoning_effort,
    intent_assessment_reasoning_effort,
)


class ReasoningTests(unittest.TestCase):

    def test_meta_muse_ember_exposes_verified_manual_levels(self):
        capabilities = reasoning_capabilities("meta", "muse-ember-1.1")
        self.assertEqual(
            capabilities["efforts"],
            ["minimal", "low", "medium", "high", "xhigh", "max"],
        )
        self.assertEqual(capabilities["parameter"], "reasoning_effort")

    def test_unknown_provider_or_model_has_no_reasoning_parameter(self):
        self.assertIsNone(reasoning_capabilities("groq", "muse-ember-1.1"))
        self.assertIsNone(reasoning_capabilities("meta", "unknown-model"))
        self.assertEqual(
            reasoning_request_kwargs(
                "openrouter", "meta/muse-ember-1.1", "max", "hello"
            ),
            {},
        )

    def test_auto_uses_minimal_for_greetings(self):
        self.assertEqual(choose_auto_reasoning_effort("Hi!"), "minimal")
        self.assertEqual(
            reasoning_request_kwargs(
                "meta", "muse-ember-1.1", "auto", "Hello"
            ),
            {"reasoning_effort": "minimal"},
        )

    def test_auto_uses_low_for_simple_queries(self):
        self.assertEqual(
            choose_auto_reasoning_effort("What is a prime number?"), "low"
        )
        self.assertEqual(
            resolve_reasoning_effort(
                "meta", "muse-ember-1.1", "auto", "What is a prime number?"
            ),
            "low",
        )

    def test_auto_uses_medium_for_ordinary_requests(self):
        self.assertEqual(
            choose_auto_reasoning_effort("Please help me plan my week."),
            "medium",
        )

    def test_auto_raises_effort_for_complex_security_work(self):
        self.assertEqual(
            choose_auto_reasoning_effort(
                "Perform a comprehensive security review and identify root causes."
            ),
            "high",
        )

    def test_manual_selection_overrides_auto_complexity(self):
        self.assertEqual(
            resolve_reasoning_effort(
                "meta",
                "muse-ember-1.1",
                "minimal",
                "Perform a comprehensive security review.",
            ),
            "minimal",
        )
        self.assertEqual(
            resolve_reasoning_effort(
                "meta",
                "muse-ember-1.1",
                "max",
                "Hi",
            ),
            "max",
        )

    def test_invalid_manual_value_falls_back_to_auto(self):
        self.assertEqual(
            resolve_reasoning_effort(
                "meta",
                "muse-ember-1.1",
                "none",
                "Hi",
            ),
            "minimal",
        )

    def test_intent_assessment_uses_lowest_advertised_level(self):
        self.assertEqual(
            intent_assessment_reasoning_effort("meta", "muse-ember-1.1"),
            "low",
        )
        from reasoning import register_reasoning_capability
        register_reasoning_capability(
            "openrouter",
            "provider/low-only",
            ["low", "high"],
        )
        self.assertEqual(
            intent_assessment_reasoning_effort(
                "openrouter", "provider/low-only"
            ),
            "low",
        )
        register_reasoning_capability(
            "openrouter",
            "provider/minimal-only",
            ["minimal", "high"],
        )
        self.assertEqual(
            intent_assessment_reasoning_effort(
                "openrouter", "provider/minimal-only"
            ),
            "minimal",
        )

    def test_auto_falls_back_only_to_a_catalog_advertised_level(self):
        from reasoning import register_reasoning_capability

        register_reasoning_capability(
            "openrouter",
            "provider/restricted-efforts",
            ["low", "high"],
            default_effort="high",
        )
        self.assertEqual(
            resolve_reasoning_effort(
                "openrouter",
                "provider/restricted-efforts",
                "auto",
                "Hi",
            ),
            "high",
        )

    def test_provider_specific_request_shapes_are_used(self):
        from reasoning import register_reasoning_capability

        register_reasoning_capability(
            "openrouter",
            "provider/request-shape",
            ["none", "low", "high"],
            default_effort="low",
        )
        self.assertEqual(
            reasoning_request_kwargs(
                "meta", "muse-ember-1.1", "low", "Hi"
            ),
            {"reasoning_effort": "low"},
        )
        self.assertEqual(
            reasoning_request_kwargs(
                "openrouter", "provider/request-shape", "high", "Hi"
            ),
            {"reasoning": {"effort": "high"}},
        )

    def test_openrouter_null_effort_catalog_can_enable_all_advertised_levels(self):
        from reasoning import register_reasoning_capability, reasoning_capabilities

        register_reasoning_capability(
            "openrouter",
            "provider/all-efforts",
            ["none", "minimal", "low", "medium", "high", "xhigh", "max"],
            mandatory=False,
        )
        self.assertEqual(
            reasoning_capabilities(
                "openrouter", "provider/all-efforts"
            )["efforts"],
            ["none", "minimal", "low", "medium", "high", "xhigh", "max"],
        )

    def test_empty_mandatory_effort_catalog_fails_closed(self):
        from reasoning import register_reasoning_capability, resolve_reasoning_effort

        register_reasoning_capability(
            "openrouter",
            "provider/none-only-mandatory",
            ["none"],
            mandatory=True,
        )
        self.assertIsNone(
            resolve_reasoning_effort(
                "openrouter",
                "provider/none-only-mandatory",
                "auto",
                "Hello",
            )
        )
        self.assertEqual(
            reasoning_request_kwargs(
                "openrouter",
                "provider/none-only-mandatory",
                "auto",
                "Hello",
            ),
            {},
        )

    def test_auto_never_silently_uses_max(self):
        self.assertNotEqual(
            choose_auto_reasoning_effort(
                "Perform a comprehensive security review."
            ),
            "max",
        )


if __name__ == "__main__":
    unittest.main()

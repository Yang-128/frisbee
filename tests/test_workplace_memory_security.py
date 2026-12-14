import json
import unittest

from commonmark import Parser as CommonMarkParser
from functools import wraps
from unittest.mock import patch
from types import SimpleNamespace

from workplace_memory import (
    _PGP_ANY_BEGIN_CANDIDATE,
    _PGP_ANY_END_CANDIDATE,
    _PGP_PRIVATE_OPEN_LINE,
    _PGP_PRIVATE_CLOSE_LINE,
    _pgp_candidate_lines,
    _pgp_line_spans,
    _pgp_markdown_code_line_sets,
    _pgp_markdown_fenced_lines,
    _pgp_markdown_indented_code_lines,
    _pgp_parse_independent_armor,
    _redact,
    _redact_pgp_private_key_armor,
    _snippet,
    search_project_memory,
)
from pgp_adversarial_cases import adversarial_pgp_fixtures



def _retrieval_metadata(messages):
    return {
        "messages": messages,
        "messages_scanned": len(messages),
        "content_chars_processed": sum(len(str(row.get("content") or "")) for row in messages),
        "budget_exhausted": False,
    }



def with_project_memory_row_adapter(test_method):
    """Adapt legacy conversation fixtures to the SQL-projection result shape."""
    @wraps(test_method)
    def wrapped(self, get_conversation, list_conversations):
        with patch("workplace_memory.list_project_memory_messages") as rows:
            def fetch_rows(project_key, *, with_metadata=False):
                result = []
                for conversation in list_conversations(include_metadata=False):
                    data = get_conversation(
                        conversation["id"], include_project_metadata=True
                    )
                    for message in data.get("messages", []):
                        if (
                            message.get("project_key") == project_key
                            and message.get("role") in {"user", "assistant"}
                        ):
                            result.append({
                                "conversation_id": conversation["id"],
                                "role": message["role"],
                                "content": message.get("content") or "",
                                "created_at": message.get("created_at") or "",
                            })
                if with_metadata:
                    return {
                        "messages": result,
                        "messages_scanned": len(result),
                        "content_chars_processed": sum(len(row["content"]) for row in result),
                        "budget_exhausted": False,
                    }
                return result

            rows.side_effect = fetch_rows
            return test_method(self, get_conversation, list_conversations)
    return wrapped


class WorkplaceMemorySecurityTests(unittest.TestCase):

    def test_large_project_scan_keeps_conversation_and_excerpt_candidates_bounded(self):
        import tempfile
        from pathlib import Path
        import storage
        from workplace_memory import (
            MAX_CONVERSATIONS_RETAINED, MAX_EXCERPTS_PER_CONVERSATION,
            _retain_best_excerpt, _retain_top_conversation,
        )
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(storage, "DB_PATH", Path(directory) / "large-memory.sqlite3"):
                storage.init_db()
                with storage.connect() as db:
                    db.executemany(
                        """INSERT INTO conversations (id, title, created_at, updated_at)
                           VALUES (?, 'Project notes', 'created', 'updated')""",
                        [(f"conversation-{index:02d}",) for index in range(8)],
                    )
                    rows = []
                    for conversation_index in range(8):
                        count = 100 if conversation_index == 0 else 60
                        for message_index in range(count):
                            rows.append((
                                f"conversation-{conversation_index:02d}",
                                "user" if message_index % 2 == 0 else "assistant",
                                f"bounded project memory context item {message_index} " + "safe " * 8,
                                f"2026-12-{(message_index % 28) + 1:02d}",
                                "frisbee",
                            ))
                    db.executemany(
                        """INSERT INTO messages
                           (conversation_id, role, content, created_at, project_key)
                           VALUES (?, ?, ?, ?, ?)""", rows,
                    )
                max_excerpt_candidates = 0
                max_conversation_candidates = 0
                def observe_excerpts(candidates, candidate):
                    nonlocal max_excerpt_candidates
                    _retain_best_excerpt(candidates, candidate)
                    max_excerpt_candidates = max(max_excerpt_candidates, len(candidates))
                def observe_conversations(matches, candidate):
                    nonlocal max_conversation_candidates
                    _retain_top_conversation(matches, candidate)
                    max_conversation_candidates = max(max_conversation_candidates, len(matches))
                with (
                    patch("workplace_memory._retain_best_excerpt", side_effect=observe_excerpts),
                    patch("workplace_memory._retain_top_conversation", side_effect=observe_conversations),
                ):
                    result = search_project_memory("bounded project memory")
        self.assertEqual(result["retrieval"]["messages_scanned"], 500)
        self.assertLessEqual(result["retrieval"]["content_chars_processed"], 250_000)
        self.assertTrue(result["retrieval"]["budget_exhausted"])
        self.assertIn("do not represent complete historical coverage", result["note"])
        self.assertLessEqual(max_excerpt_candidates, MAX_EXCERPTS_PER_CONVERSATION)
        self.assertLessEqual(max_conversation_candidates, MAX_CONVERSATIONS_RETAINED)
        self.assertLessEqual(len(result["results"]), MAX_CONVERSATIONS_RETAINED)
        for conversation in result["results"]:
            self.assertLessEqual(len(conversation["excerpts"]), MAX_EXCERPTS_PER_CONVERSATION)
            for excerpt in conversation["excerpts"]:
                self.assertLessEqual(len(excerpt), 760)

    def test_memory_scope_metadata_uses_frisbee_identity_only(self):
        with patch(
            "workplace_memory.list_project_memory_messages",
            return_value={
                "messages": [{
                    "conversation_id": "frisbee-conversation", "role": "user",
                    "content": "Frisbee project deployment memory", "created_at": "2026-12-14",
                }],
                "messages_scanned": 1, "content_chars_processed": 36,
                "budget_exhausted": False,
            },
        ):
            result = search_project_memory("deployment")
        self.assertIn("Frisbee", result["scope"])
        self.assertNotIn("My AI Agent", result["scope"])
        self.assertNotIn("my-ai-agent", result["scope"].casefold())

    def test_pgp_yaml_pem_and_tokens_are_redacted_before_excerpt_clipping(self):
        prefix = "safe historical context " * 11 + "deployment architecture\n"
        sentinels = (
            "PGP_CLIPPING_SENTINEL_987654321",
            "YAML_CLIPPING_SENTINEL_987654321",
            "PEM_CLIPPING_SENTINEL_987654321",
            "ghp_" + ("A" * 36),
        )
        contents = [
            prefix + "-----BEGIN PGP PRIVATE KEY BLOCK-----\n" + sentinels[0] + "\n"
            + ("private-material-line-0123456789\n" * 100)
            + "-----END PGP PRIVATE KEY BLOCK-----\n",
            prefix + "api_key: |\n  " + sentinels[1] + "\n"
            + ("  yaml-private-material-0123456789\n" * 100)
            + "following safe content\n",
            prefix + "-----BEGIN RSA PRIVATE KEY-----\n" + sentinels[2] + "\n"
            + ("pem-private-material-0123456789\n" * 100)
            + "-----END RSA PRIVATE KEY-----\n",
            prefix + sentinels[3] + "\n",
        ]
        metadata = {
            "messages": [{
                "conversation_id": f"secret-{index}", "role": "user",
                "content": content, "created_at": f"2026-12-{index+1:02d}",
            } for index, content in enumerate(contents)],
            "messages_scanned": len(contents),
            "content_chars_processed": sum(map(len, contents)),
            "budget_exhausted": False,
        }
        with patch("workplace_memory.list_project_memory_messages", return_value=metadata):
            rendered = str(search_project_memory("deployment architecture"))
        for secret in sentinels:
            self.assertNotIn(secret, rendered)


    def test_redacts_authorization_headers_and_jwts(self):
        jwt = "eyJhbGciOiJIUzI1NiJ9.payloadsegment123.signaturesegment123"
        basic = "dXNlcjpwYXNzd29yZDEyMzQ1Njc4OTA="
        result = _redact(f"Authorization: Bearer {jwt}\nAuthorization: Basic {basic}")
        self.assertNotIn(jwt, result)
        self.assertNotIn(basic, result)
        self.assertIn("[REDACTED_AUTH_CREDENTIAL]", result)

    def test_redacts_escaped_json_and_yaml_block_scalars(self):
        source = '{"api_key": "json-secret-prefix\\"-suffix-123456789"}'
        yaml_first = "yaml-block-secret-line-one-123456"
        yaml_second = "yaml-block-secret-line-two-abcdef"
        source += "\nAWS_SECRET_ACCESS_KEY: >-\n  " + yaml_first + "\n  " + yaml_second
        result = _redact(source)
        self.assertNotIn("json-secret-prefix", result)
        self.assertNotIn("suffix-123456789", result)
        self.assertNotIn(yaml_first, result)
        self.assertNotIn(yaml_second, result)
        self.assertIn("[REDACTED_YAML_BLOCK]", result)

    def test_redacts_yaml_numeric_indentation_and_chomping_indicators(self):
        cases = [
            ("AWS_SECRET_ACCESS_KEY: |2-", "yaml-secret-pipe-2-minus-123456"),
            ("api_key: >4+", "yaml-secret-fold-4-plus-abcdef"),
            ("refresh_token: |-2", "yaml-secret-pipe-minus-2-987654"),
            ("client_secret: >+4", "yaml-secret-fold-plus-4-fedcba"),
        ]
        for header, secret in cases:
            with self.subTest(header=header):
                result = _redact(
                    "deployment architecture notes\n" + header +
                    "\n    " + secret + "\n    second-line-secret-123456\n"
                    "next unindented paragraph"
                )
                self.assertNotIn(secret, result)
                self.assertNotIn("second-line-secret-123456", result)
                self.assertIn("[REDACTED_YAML_BLOCK]", result)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_yaml_numeric_indicators_do_not_leak_into_final_memory_results(
        self, get_conversation, list_conversations
    ):
        cases = [
            ("AWS_SECRET_ACCESS_KEY: |2-", "yaml-final-pipe-2-secret-123456"),
            ("api_key: >4+", "yaml-final-fold-4-secret-abcdef"),
            ("refresh_token: |-2", "yaml-final-pipe-minus-secret-987654"),
            ("client_secret: >+4", "yaml-final-fold-plus-secret-fedcba"),
        ]
        list_conversations.return_value = [{"id": "project"}]
        for header, secret in cases:
            with self.subTest(header=header):
                get_conversation.return_value = {
                    "title": "Deployment architecture",
                    "updated_at": "2026-12-07",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": (
                            "Deployment architecture details\n" + header + "\n"
                            "    " + secret + "\n"
                            "    second-line-secret-987654\n"
                            "Continuation of deployment architecture notes."
                        ),
                    }],
                }
                result = search_project_memory("deployment architecture")
                rendered = str(result)
                self.assertNotIn(secret, rendered)
                self.assertNotIn("second-line-secret-987654", rendered)

    def test_yaml_block_scalar_chomping_indicator_without_indent_number(self):
        result = _redact(
            "AWS_SECRET_ACCESS_KEY: |+\n"
            "  yaml-secret-without-numeric-indent-123456\n"
            "  second-line-secret-123456\n"
            "following unindented text"
        )
        self.assertNotIn("yaml-secret-without-numeric-indent-123456", result)
        self.assertNotIn("second-line-secret-123456", result)

    def test_redacts_quoted_yaml_keys_and_scalar_node_properties(self):
        cases = [
            ('"api_key": |', "quoted-yaml-key-secret-123456", "quoted-yaml-second-line-123456"),
            ("api_key: &secret |", "anchored-yaml-secret-123456", "anchored-yaml-second-line-123456"),
            ("api_key: !!str |", "tagged-yaml-secret-123456", "tagged-yaml-second-line-123456"),
            ("refresh_token: &secret !!str >2-", "anchor-tag-yaml-secret-123456", "anchor-tag-yaml-second-line-123456"),
            ("client_secret: !!str &secret |-2", "tag-anchor-yaml-secret-123456", "tag-anchor-yaml-second-line-123456"),
        ]
        for header, secret, second_line in cases:
            with self.subTest(header=header):
                result = _redact(
                    "Deployment architecture notes\n" + header + "\n"
                    "  " + secret + "\n"
                    "  " + second_line + "\n"
                    "following unindented paragraph"
                )
                self.assertNotIn(secret, result)
                self.assertNotIn(second_line, result)
                self.assertIn("[REDACTED_YAML_BLOCK]", result)

    def test_redacts_aws_secret_access_key_assignments(self):
        aws_secret = "aws-secret-access-key-value-123456789"
        result = _redact("AWS_SECRET_ACCESS_KEY=" + aws_secret)
        self.assertNotIn(aws_secret, result)
        self.assertIn("[REDACTED]", result)

    def test_redacts_common_cloud_and_provider_credentials(self):
        secrets = [
            "AIzaSyDUMMY0123456789abcdefghijkl",
            "GOCSPX-dummy-client-secret-12345",
            "AKIA1234567890ABCDEF",
            "github_pat_abcdefghijklmno1234567890",
            "ghp_abcdefghijklmnopqrstuvwxyz123456",
            "sk-live-abcdefghijklmnop123456",
        ]
        slack_token = "xoxb" + "-1234567890-abcdefghijklmnop"
        result = _redact(" ".join(secrets + [slack_token]))
        for secret in secrets + [slack_token]:
            self.assertNotIn(secret, result)

    def test_redacts_complete_and_unterminated_private_key_blocks(self):
        complete = (
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "MIIEowIBAAKCAEAcomplete-secret-material\n"
            "-----END RSA PRIVATE KEY-----"
        )
        unterminated = (
            "-----BEGIN OPENSSH PRIVATE KEY-----\n"
            + ("unterminated-private-key-material-" * 80)
        )
        result = _redact(complete + "\n" + unterminated)
        self.assertNotIn("complete-secret-material", result)
        self.assertNotIn("unterminated-private-key-material", result)
        self.assertEqual(result.count("[REDACTED_PRIVATE_KEY]"), 2)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_quoted_and_property_yaml_scalars_do_not_leak_into_final_memory_results(
        self, get_conversation, list_conversations
    ):
        cases = [
            ('"api_key": |', "final-quoted-yaml-secret-123456"),
            ("api_key: &secret |", "final-anchored-yaml-secret-123456"),
            ("api_key: !!str |", "final-tagged-yaml-secret-123456"),
            ("refresh_token: &secret !!str >2-", "final-anchor-tag-secret-123456"),
            ("client_secret: !!str &secret |-2", "final-tag-anchor-secret-123456"),
        ]
        list_conversations.return_value = [{"id": "project"}]
        for header, secret in cases:
            with self.subTest(header=header):
                get_conversation.return_value = {
                    "title": "Deployment architecture",
                    "updated_at": "2026-12-07",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": (
                            "Deployment architecture notes\n" + header + "\n"
                            "  " + secret + "\n"
                            "  second-line-secret-123456\n"
                            "Further deployment architecture details."
                        ),
                    }],
                }
                result = search_project_memory("deployment architecture")
                rendered = str(result)
                self.assertNotIn(secret, rendered)
                self.assertNotIn("second-line-secret-123456", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_final_memory_object_omits_title_and_redacts_query_and_clipped_pem(self, get_conversation, list_conversations):
        title_secret = "private-title-secret-123456789"
        pem_secret = "LONG_PRIVATE_KEY_MATERIAL_"
        long_pem = "-----BEGIN RSA PRIVATE KEY-----\n" + (pem_secret * 80) + "\n-----END RSA PRIVATE KEY-----"
        list_conversations.return_value = [{"id": "project"}]
        get_conversation.return_value = {
            "title": "Project notes api_key=" + title_secret,
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "project_key": "frisbee",
                "content": "my-ai-agent deployment architecture " + long_pem +
                           " release deployment architecture details",
            }],
        }
        query_secret = "query-secret-credential-123456"
        result = search_project_memory("deployment architecture api_key=" + query_secret)
        rendered = str(result)
        self.assertNotIn("title", result["results"][0])
        for secret in (title_secret, pem_secret, query_secret):
            self.assertNotIn(secret, rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_title_marker_does_not_admit_unassociated_messages(self, get_conversation, list_conversations):
        list_conversations.return_value = [{"id": "mixed"}]
        get_conversation.return_value = {
            "title": "My AI Agent project",
            "updated_at": "2026-12-07",
            "messages": [
                {"role": "user", "content": "my-ai-agent checkpoint recovery design"},
                {"role": "user", "content": "My salary planning and personal finances"},
            ],
        }
        result = search_project_memory("salary planning")
        self.assertEqual(result["results"], [])

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_quoted_project_marker_does_not_qualify_personal_message(self, get_conversation, list_conversations):
        list_conversations.return_value = [{"id": "personal"}]
        get_conversation.return_value = {
            "title": "Personal finance",
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "content": 'My salary and savings plan includes a copied string: "my-ai-agent".',
            }],
        }
        result = search_project_memory("salary savings")
        self.assertEqual(result["results"], [])

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_structured_association_qualifies_message_without_text_marker(self, get_conversation, list_conversations):
        list_conversations.return_value = [{"id": "generic"}]
        get_conversation.return_value = {
            "title": "General notes",
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "project_key": "frisbee",
                "content": "Checkpoint recovery must preserve the run identifier.",
            }],
        }
        result = search_project_memory("checkpoint recovery")
        self.assertEqual(len(result["results"]), 1)
        self.assertIn("checkpoint recovery", result["results"][0]["excerpts"][0].casefold())



    def test_redacts_escaped_double_quoted_yaml_credential_keys(self):
        cases = [
            (r'"api_\u006bey": |', "unicode-escaped-key-secret-123456"),
            (r'"api_\x6bey": |', "hex-escaped-key-secret-234567"),
            (r'"api_\U0000006bey": |', "long-unicode-key-secret-345678"),
            (r'!!str "api_\u006bey": |', "tagged-escaped-key-secret-456789"),
            (r'&credential "api_\u006bey": |', "anchored-escaped-key-secret-567890"),
        ]

        for header, secret in cases:
            with self.subTest(header=header):
                source = (
                    header + "\n"
                    "  " + secret + "\n"
                    "  escaped-key-continuation-secret-123456\n"
                    "endpoint: https://example.invalid/api\n"
                )
                rendered = _redact(source)
                self.assertNotIn(secret, rendered)
                self.assertNotIn("escaped-key-continuation-secret-123456", rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn("endpoint:", rendered)
                self.assertIn("https://example.invalid/api", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_escaped_yaml_credential_key_does_not_leak_into_retrieval(
        self, get_conversation, list_conversations
    ):
        secret = "retrieval-escaped-key-secret-123456"
        continuation = "retrieval-escaped-key-second-line-234567"

        list_conversations.return_value = [{"id": "project"}]
        get_conversation.return_value = {
            "title": "Deployment architecture",
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "project_key": "frisbee",
                "content": (
                    "Deployment architecture details\n"
                    + r'"api_\u006bey": |' + "\n"
                    + "  " + secret + "\n"
                    + "  " + continuation + "\n"
                    + "endpoint: https://example.invalid/api\n"
                    + "next_section: keep-me\n"
                ),
            }],
        }

        result = search_project_memory("deployment architecture")
        rendered = str(result)

        self.assertNotIn(secret, rendered)
        self.assertNotIn(continuation, rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("endpoint:", rendered)
        self.assertIn("https://example.invalid/api", rendered)
        self.assertIn("next_section:", rendered)
        self.assertIn("keep-me", rendered)

    def test_redacts_four_confirmed_yaml_mapping_key_bypasses(self):
        cases = [
            (
                "? api_key\n: |\n"
                "  explicit-key-secret-0123456789\n"
                "  explicit-key-continuation-secret-123456\n"
                "endpoint: https://example.invalid/api\n",
                ["explicit-key-secret-0123456789",
                 "explicit-key-continuation-secret-123456"],
            ),
            (
                "!!str api_key: |\n"
                "  tagged-key-secret-0123456789\n"
                "  tagged-key-continuation-secret-123456\n"
                "endpoint: keep-me\n",
                ["tagged-key-secret-0123456789",
                 "tagged-key-continuation-secret-123456"],
            ),
            (
                "&credential api_key: |2-\n"
                "    anchored-key-secret-123456\n"
                "    anchored-key-continuation-secret-123456\n"
                "endpoint: keep-me\n",
                ["anchored-key-secret-123456",
                 "anchored-key-continuation-secret-123456"],
            ),
            (
                "? !!str api_key\n: >+4\n"
                "    explicit-tagged-secret-0123456789\n"
                "    explicit-tagged-continuation-secret-123456\n"
                "endpoint: keep-me\n",
                ["explicit-tagged-secret-0123456789",
                 "explicit-tagged-continuation-secret-123456"],
            ),
        ]
        for source, secrets in cases:
            with self.subTest(source=source):
                rendered = _redact(source)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn("endpoint:", rendered)
                self.assertIn("keep-me" if "keep-me" in source
                              else "https://example.invalid/api", rendered)

    def test_preserves_original_quoted_anchor_and_tagged_yaml_cases(self):
        cases = [
            ('"api_key": |\n  quoted-secret-123456\n',
             "quoted-secret-123456"),
            ("api_key: &secret |\n  anchored-secret-123456\n",
             "anchored-secret-123456"),
            ("api_key: !!str |\n  tagged-secret-123456\n",
             "tagged-secret-123456"),
        ]
        for source, secret in cases:
            with self.subTest(source=source):
                rendered = _redact(source)
                self.assertNotIn(secret, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    def test_redacts_yaml_key_properties_sequence_mappings_and_indicators(self):
        cases = [
            ("'api_key': |", "single-quoted-secret-123456"),
            ('"api_key": >', "double-quoted-secret-123456"),
            ("!!str api_key: |-", "tagged-key-secret-234567"),
            ("&credential api_key: |+", "anchored-key-secret-345678"),
            ("!!str &credential api_key: >-", "tag-anchor-key-secret-456789"),
            ("&credential !!str api_key: >+", "anchor-tag-key-secret-567890"),
            ("api_key: &value !!str |", "value-anchor-tag-secret-123456"),
            ("api_key: !!str &value >", "value-tag-anchor-secret-234567"),
            ("api_key: | # header comment", "commented-header-secret-345678"),
            ("api_key: |2", "indent-only-secret-456789"),
            ("api_key: >4", "fold-indent-only-secret-567890"),
            ("api_key: |-2", "indent-chomp-secret-678901"),
            ("api_key: >+4", "fold-chomp-secret-789012"),
            ("api_key: |+", "keep-chomp-secret-890123"),
            ("api_key: >-", "fold-strip-secret-901234"),
        ]
        for header, secret in cases:
            with self.subTest(header=header):
                rendered = _redact(
                    "deployment architecture\n" + header + "\n"
                    "    " + secret + "\n"
                    "    continuation-secret-123456\n"
                    "next_section: keep-me\n"
                )
                self.assertNotIn(secret, rendered)
                self.assertNotIn("continuation-secret-123456", rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn("next_section:", rendered)
                self.assertIn("keep-me", rendered)

        sequence = (
            "- api_key: |\n"
            "    sequence-secret-123456\n"
            "    sequence-continuation-secret-123456\n"
            "  endpoint: https://example.invalid/api\n"
            "- name: second-item\n"
        )
        rendered = _redact(sequence)
        self.assertNotIn("sequence-secret-123456", rendered)
        self.assertNotIn("sequence-continuation-secret-123456", rendered)
        self.assertIn("endpoint:", rendered)
        self.assertIn("https://example.invalid/api", rendered)
        self.assertIn("second-item", rendered)

    def test_redacts_crlf_blank_lines_tabs_and_multiple_nested_scalars(self):
        source = (
            "settings:\r\n"
            "  api_key: |+ # comment\r\n"
            "\r\n"
            "    first-crlf-secret-123456\r\n"
            "    \ttab-content-secret-234567\r\n"
            "\r\n"
            "    second-crlf-secret-345678\r\n"
            "  client_secret: >-2\r\n"
            "    second-block-secret-456789\r\n"
            "    second-block-continuation-567890\r\n"
            "  endpoint: https://example.invalid/api\r\n"
            "next_section: keep-me\r\n"
        )
        rendered = _redact(source)
        for secret in (
            "first-crlf-secret-123456",
            "tab-content-secret-234567",
            "second-crlf-secret-345678",
            "second-block-secret-456789",
            "second-block-continuation-567890",
        ):
            self.assertNotIn(secret, rendered)
        self.assertIn("endpoint:", rendered)
        self.assertIn("https://example.invalid/api", rendered)
        self.assertIn("next_section:", rendered)
        self.assertIn("keep-me", rendered)
        self.assertIn("\r\n", rendered)

    def test_nested_scalar_redaction_preserves_unrelated_sibling_fields(self):
        source = (
            "settings:\n"
            "  api_key: |-\n"
            "    nested-secret-123456\n"
            "  endpoint: https://example.invalid/api\n"
            "next_section: keep-me\n"
        )
        rendered = _redact(source)
        self.assertNotIn("nested-secret-123456", rendered)
        self.assertIn("endpoint:", rendered)
        self.assertIn("https://example.invalid/api", rendered)
        self.assertIn("next_section:", rendered)
        self.assertIn("keep-me", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_confirmed_yaml_bypasses_do_not_leak_into_complete_retrieval_results(
        self, get_conversation, list_conversations
    ):
        cases = [
            (
                "? api_key\n: |\n  explicit-key-secret-0123456789\n"
                "  explicit-key-second-line-123456\n",
                ["explicit-key-secret-0123456789",
                 "explicit-key-second-line-123456"],
            ),
            (
                "!!str api_key: |\n  tagged-key-secret-0123456789\n"
                "  tagged-key-second-line-123456\n",
                ["tagged-key-secret-0123456789",
                 "tagged-key-second-line-123456"],
            ),
            (
                "&credential api_key: |2-\n"
                "    anchored-key-secret-123456\n"
                "    anchored-key-second-line-123456\n",
                ["anchored-key-secret-123456",
                 "anchored-key-second-line-123456"],
            ),
            (
                "? !!str api_key\n: >+4\n"
                "    explicit-tagged-secret-0123456789\n"
                "    explicit-tagged-second-line-123456\n",
                ["explicit-tagged-secret-0123456789",
                 "explicit-tagged-second-line-123456"],
            ),
            (
                '"api_key": |\n  quoted-secret-123456\n',
                ["quoted-secret-123456"],
            ),
            (
                "api_key: &secret |\n  anchored-secret-123456\n",
                ["anchored-secret-123456"],
            ),
            (
                "api_key: !!str |\n  tagged-secret-123456\n",
                ["tagged-secret-123456"],
            ),
        ]
        list_conversations.return_value = [{"id": "project"}]
        for yaml_source, secrets in cases:
            with self.subTest(yaml_source=yaml_source):
                get_conversation.return_value = {
                    "title": "Deployment architecture api_key=title-secret-123456",
                    "updated_at": "2026-12-07",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": (
                            "Deployment architecture details\n"
                            + yaml_source
                            + "endpoint: https://example.invalid/api\n"
                            + "next_section: keep-me\n"
                        ),
                    }],
                }
                result = search_project_memory("deployment architecture")
                rendered = str(result)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertNotIn("title-secret-123456", rendered)
                self.assertEqual(result["query"], "deployment architecture")
                self.assertTrue(result["results"])
                self.assertNotIn("title", result["results"][0])
                self.assertTrue(result["results"][0]["excerpts"])
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_retrieval_preserves_nested_siblings_after_yaml_redaction(
        self, get_conversation, list_conversations
    ):
        list_conversations.return_value = [{"id": "project"}]
        get_conversation.return_value = {
            "title": "Deployment architecture",
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "project_key": "frisbee",
                "content": (
                    "Deployment architecture details\n"
                    "settings:\n"
                    "  api_key: |-\n"
                    "    nested-secret-123456\n"
                    "  endpoint: https://example.invalid/api\n"
                    "next_section: keep-me\n"
                ),
            }],
        }
        result = search_project_memory("deployment architecture")
        rendered = str(result)
        self.assertNotIn("nested-secret-123456", rendered)
        self.assertIn("endpoint:", rendered)
        self.assertIn("https://example.invalid/api", rendered)
        self.assertIn("next_section:", rendered)
        self.assertIn("keep-me", rendered)


    def test_redacts_continuation_line_yaml_block_scalars(self):
        cases = [
            (
                "api_key:\n"
                "  |\n"
                "    multiline-header-secret-123456\n"
                "    continuation-secret-123456\n"
                "endpoint: keep-me\n",
                [
                    "multiline-header-secret-123456",
                    "continuation-secret-123456",
                ],
            ),
            (
                "api_key:\n"
                "  >\n"
                "    folded-header-secret-123456\n"
                "    folded-continuation-secret-123456\n"
                "endpoint: keep-me\n",
                [
                    "folded-header-secret-123456",
                    "folded-continuation-secret-123456",
                ],
            ),
            (
                "? api_key\n"
                ":\n"
                "  |\n"
                "    explicit-key-secret-123456\n"
                "    explicit-key-continuation-secret-123456\n"
                "endpoint: keep-me\n",
                [
                    "explicit-key-secret-123456",
                    "explicit-key-continuation-secret-123456",
                ],
            ),
        ]

        for source, secrets in cases:
            with self.subTest(source=source):
                rendered = _redact(source)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn("endpoint: keep-me", rendered)

    def test_redacts_continuation_headers_properties_and_header_relative_indent(self):
        cases = [
            (
                "settings:\n"
                "  api_key:\n"
                "    &credential !!str |2-\n"
                "      nested-header-secret-123456\n"
                "      nested-continuation-secret-123456\n"
                "  endpoint: https://example.invalid/api\n"
                "next_section: keep-me\n",
                [
                    "nested-header-secret-123456",
                    "nested-continuation-secret-123456",
                ],
            ),
            (
                "settings:\n"
                "  api_key:\n"
                "    !!str &credential >+2\n"
                "      folded-property-secret-123456\n"
                "      folded-property-continuation-123456\n"
                "  endpoint: keep-me\n"
                "next_section: keep-me-too\n",
                [
                    "folded-property-secret-123456",
                    "folded-property-continuation-123456",
                ],
            ),
        ]

        for source, secrets in cases:
            with self.subTest(source=source):
                rendered = _redact(source)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn("endpoint:", rendered)
                self.assertIn("next_section:", rendered)
                self.assertIn("keep-me", rendered)

    def test_redacts_continuation_scalar_with_crlf_and_blank_lines(self):
        source = (
            "settings:\r\n"
            "  api_key:\r\n"
            "    |+\r\n"
            "\r\n"
            "      crlf-first-secret-123456\r\n"
            "      crlf-continuation-secret-123456\r\n"
            "\r\n"
            "  endpoint: keep-me\r\n"
            "  next_section: keep-me-too\r\n"
        )

        rendered = _redact(source)
        self.assertNotIn("crlf-first-secret-123456", rendered)
        self.assertNotIn("crlf-continuation-secret-123456", rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("endpoint: keep-me", rendered)
        self.assertIn("next_section: keep-me-too", rendered)
        self.assertIn("\r\n", rendered)
        self.assertNotIn("\n", rendered.replace("\r\n", ""))

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_continuation_yaml_secrets_do_not_leak_from_complete_memory_retrieval(
        self, get_conversation, list_conversations
    ):
        cases = [
            (
                "api_key:\n"
                "  |\n"
                "    retrieval-header-secret-123456\n"
                "    retrieval-continuation-secret-123456\n"
                "endpoint: keep-me\n"
                "next_section: keep-me-too\n",
                [
                    "retrieval-header-secret-123456",
                    "retrieval-continuation-secret-123456",
                ],
            ),
            (
                "settings:\n"
                "  api_key:\n"
                "    >\n"
                "      retrieval-folded-header-secret-123456\n"
                "      retrieval-folded-continuation-secret-123456\n"
                "  endpoint: keep-me\n"
                "next_section: keep-me-too\n",
                [
                    "retrieval-folded-header-secret-123456",
                    "retrieval-folded-continuation-secret-123456",
                ],
            ),
        ]

        list_conversations.return_value = [{"id": "project"}]
        for yaml_source, secrets in cases:
            with self.subTest(yaml_source=yaml_source):
                get_conversation.return_value = {
                    "title": "Deployment architecture",
                    "updated_at": "2026-12-07",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": (
                            "Deployment architecture details\n"
                            + yaml_source
                            + "Deployment architecture retrieval notes\n"
                        ),
                    }],
                }

                result = search_project_memory("deployment architecture")
                rendered = str(result)

                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertTrue(result["results"])
                self.assertTrue(result["results"][0]["excerpts"])
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn("endpoint: keep-me", rendered)
                self.assertIn("next_section: keep-me-too", rendered)


    def test_redacts_minimum_indentation_continuation_scalars(self):
        cases = [
            (
                "api_key:\n"
                "  |\n"
                "  root-first-secret-100001\n"
                "  root-continuation-secret-100002\n"
                "endpoint: keep-root\n",
                ["root-first-secret-100001", "root-continuation-secret-100002"],
                ["endpoint: keep-root"],
            ),
            (
                "api_key:\n"
                "  >\n"
                "  folded-first-secret-200001\n"
                "  folded-continuation-secret-200002\n"
                "endpoint: keep-folded\n",
                ["folded-first-secret-200001", "folded-continuation-secret-200002"],
                ["endpoint: keep-folded"],
            ),
            (
                "settings:\n"
                "  api_key:\n"
                "    |\n"
                "    nested-first-secret-300001\n"
                "    nested-continuation-secret-300002\n"
                "  endpoint: keep-nested\n"
                "next_section: keep-next\n",
                ["nested-first-secret-300001", "nested-continuation-secret-300002"],
                ["endpoint: keep-nested", "next_section: keep-next"],
            ),
            (
                "settings:\n"
                "  api_key:\n"
                "    >\n"
                "    nested-folded-first-secret-400001\n"
                "    nested-folded-continuation-secret-400002\n"
                "  endpoint: keep-folded-nested\n"
                "next_section: keep-folded-next\n",
                [
                    "nested-folded-first-secret-400001",
                    "nested-folded-continuation-secret-400002",
                ],
                ["endpoint: keep-folded-nested", "next_section: keep-folded-next"],
            ),
            (
                "api_key:\n"
                "  |2\n"
                "  explicit-first-secret-500001\n"
                "  explicit-continuation-secret-500002\n"
                "endpoint: keep-explicit\n",
                ["explicit-first-secret-500001", "explicit-continuation-secret-500002"],
                ["endpoint: keep-explicit"],
            ),
            (
                "settings:\n"
                "  api_key:\n"
                "    |2\n"
                "    nested-explicit-first-secret-600001\n"
                "    nested-explicit-continuation-secret-600002\n"
                "  endpoint: keep-explicit-nested\n"
                "next_section: keep-explicit-next\n",
                [
                    "nested-explicit-first-secret-600001",
                    "nested-explicit-continuation-secret-600002",
                ],
                ["endpoint: keep-explicit-nested", "next_section: keep-explicit-next"],
            ),
            (
                "settings:\n"
                "  api_key:\n"
                "    &credential !!str |\n"
                "    tagged-first-secret-700001\n"
                "    tagged-continuation-secret-700002\n"
                "  endpoint: keep-tagged\n",
                ["tagged-first-secret-700001", "tagged-continuation-secret-700002"],
                ["endpoint: keep-tagged"],
            ),
            (
                "- api_key:\n"
                "    |\n"
                "    sequence-first-secret-800001\n"
                "    sequence-continuation-secret-800002\n"
                "  endpoint: keep-sequence\n"
                "- name: keep-second-item\n",
                ["sequence-first-secret-800001", "sequence-continuation-secret-800002"],
                ["endpoint: keep-sequence", "keep-second-item"],
            ),
            (
                "? api_key\n"
                ": |\n"
                "  explicit-key-first-secret-900001\n"
                "  explicit-key-continuation-secret-900002\n"
                "endpoint: keep-explicit-key\n",
                [
                    "explicit-key-first-secret-900001",
                    "explicit-key-continuation-secret-900002",
                ],
                ["endpoint: keep-explicit-key"],
            ),
        ]

        for source, secrets, siblings in cases:
            with self.subTest(source=source):
                rendered = _redact(source)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                for sibling in siblings:
                    self.assertIn(sibling, rendered)

    def test_redacts_continuation_scalars_with_crlf_and_blank_lines(self):
        source = (
            "settings:\r\n"
            "  api_key:\r\n"
            "    |+\r\n"
            "\r\n"
            "    crlf-first-secret-100001\r\n"
            "    crlf-continuation-secret-100002\r\n"
            "\r\n"
            "  endpoint: keep-crlf\r\n"
            "  next_section: keep-crlf-next\r\n"
        )
        rendered = _redact(source)
        self.assertNotIn("crlf-first-secret-100001", rendered)
        self.assertNotIn("crlf-continuation-secret-100002", rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("endpoint: keep-crlf", rendered)
        self.assertIn("next_section: keep-crlf-next", rendered)
        self.assertIn("\r\n", rendered)
        self.assertNotIn("\n", rendered.replace("\r\n", ""))

    def test_malformed_continuation_block_headers_fail_closed(self):
        cases = [
            (
                "api_key:\n"
                "  |0\n"
                "    malformed-first-secret-110001\n"
                "    malformed-continuation-secret-110002\n"
                "endpoint: keep-malformed-zero\n",
                ["malformed-first-secret-110001", "malformed-continuation-secret-110002"],
                "endpoint: keep-malformed-zero",
            ),
            (
                "api_key:\n"
                "  > trailing-junk\n"
                "    trailing-first-secret-120001\n"
                "    trailing-continuation-secret-120002\n"
                "endpoint: keep-trailing-junk\n",
                ["trailing-first-secret-120001", "trailing-continuation-secret-120002"],
                "endpoint: keep-trailing-junk",
            ),
        ]

        for source, secrets, sibling in cases:
            with self.subTest(source=source):
                rendered = _redact(source)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn(sibling, rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_minimum_indentation_continuation_secrets_never_reach_retrieval(
        self, get_conversation, list_conversations
    ):
        cases = [
            (
                "api_key:\n"
                "  |\n"
                "  retrieval-minimum-first-secret-130001\n"
                "  retrieval-minimum-continuation-secret-130002\n"
                "endpoint: keep-retrieval\n"
                "next_section: keep-retrieval-next\n",
                [
                    "retrieval-minimum-first-secret-130001",
                    "retrieval-minimum-continuation-secret-130002",
                ],
            ),
            (
                "settings:\n"
                "  api_key:\n"
                "    >2\n"
                "    retrieval-nested-first-secret-140001\n"
                "    retrieval-nested-continuation-secret-140002\n"
                "  endpoint: keep-retrieval-nested\n"
                "next_section: keep-retrieval-nested-next\n",
                [
                    "retrieval-nested-first-secret-140001",
                    "retrieval-nested-continuation-secret-140002",
                ],
            ),
        ]

        list_conversations.return_value = [{"id": "project"}]
        for yaml_source, secrets in cases:
            with self.subTest(yaml_source=yaml_source):
                get_conversation.return_value = {
                    "title": "Deployment architecture",
                    "updated_at": "2026-12-07",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": (
                            "Deployment architecture details\n"
                            + yaml_source
                            + "Deployment architecture retrieval notes\n"
                        ),
                    }],
                }

                result = search_project_memory("deployment architecture")
                rendered = str(result)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertTrue(result["results"])
                self.assertTrue(result["results"][0]["excerpts"])
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn("endpoint:", rendered)
                self.assertIn("next_section:", rendered)


    def test_redacts_explicit_mapping_key_with_continuation_scalar(self):
        source = (
            "? api_key\n"
            ":\n"
            "  |\n"
            "  explicit-continuation-first-secret-150001\n"
            "  explicit-continuation-next-secret-150002\n"
            "endpoint: keep-explicit-continuation\n"
            "next_section: keep-explicit-next\n"
        )
        rendered = _redact(source)
        self.assertNotIn("explicit-continuation-first-secret-150001", rendered)
        self.assertNotIn("explicit-continuation-next-secret-150002", rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("endpoint: keep-explicit-continuation", rendered)
        self.assertIn("next_section: keep-explicit-next", rendered)


    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_explicit_key_continuation_secret_never_reaches_retrieval(
        self, get_conversation, list_conversations
    ):
        list_conversations.return_value = [{"id": "project"}]
        get_conversation.return_value = {
            "title": "Deployment architecture",
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "project_key": "frisbee",
                "content": (
                    "Deployment architecture details\n"
                    "? api_key\n"
                    ":\n"
                    "  >\n"
                    "  explicit-retrieval-first-secret-160001\n"
                    "  explicit-retrieval-next-secret-160002\n"
                    "endpoint: keep-explicit-retrieval\n"
                    "next_section: keep-explicit-retrieval-next\n"
                    "Deployment architecture retrieval notes\n"
                ),
            }],
        }

        result = search_project_memory("deployment architecture")
        rendered = str(result)
        self.assertNotIn("explicit-retrieval-first-secret-160001", rendered)
        self.assertNotIn("explicit-retrieval-next-secret-160002", rendered)
        self.assertTrue(result["results"])
        self.assertTrue(result["results"][0]["excerpts"])
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("endpoint: keep-explicit-retrieval", rendered)
        self.assertIn("next_section: keep-explicit-retrieval-next", rendered)


    def test_redacts_property_only_yaml_continuation_lines(self):
        cases = [
            (
                "api_key:\n"
                "  &credential !!str\n"
                "  |\n"
                "  property-line-first-secret-170001\n"
                "  property-line-next-secret-170002\n"
                "endpoint: keep-property-line\n",
                [
                    "property-line-first-secret-170001",
                    "property-line-next-secret-170002",
                ],
                ["endpoint: keep-property-line"],
            ),
            (
                "settings:\n"
                "  api_key:\n"
                "    !!str\n"
                "    &credential\n"
                "    >\n"
                "    nested-property-first-secret-180001\n"
                "    nested-property-next-secret-180002\n"
                "  endpoint: keep-property-nested\n"
                "next_section: keep-property-next\n",
                [
                    "nested-property-first-secret-180001",
                    "nested-property-next-secret-180002",
                ],
                ["endpoint: keep-property-nested", "next_section: keep-property-next"],
            ),
            (
                "- api_key:\n"
                "    &credential !!str\n"
                "    |\n"
                "    sequence-property-first-secret-190001\n"
                "    sequence-property-next-secret-190002\n"
                "  endpoint: keep-property-sequence\n"
                "- name: keep-property-second-item\n",
                [
                    "sequence-property-first-secret-190001",
                    "sequence-property-next-secret-190002",
                ],
                ["endpoint: keep-property-sequence", "keep-property-second-item"],
            ),
            (
                "? api_key\n"
                ": &credential !!str\n"
                "  |\n"
                "  explicit-property-first-secret-200001\n"
                "  explicit-property-next-secret-200002\n"
                "endpoint: keep-explicit-property\n",
                [
                    "explicit-property-first-secret-200001",
                    "explicit-property-next-secret-200002",
                ],
                ["endpoint: keep-explicit-property"],
            ),
        ]

        for source, secrets, siblings in cases:
            with self.subTest(source=source):
                rendered = _redact(source)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                for sibling in siblings:
                    self.assertIn(sibling, rendered)

    def test_unterminated_verbatim_tag_continuation_fails_closed(self):
        source = (
            "api_key:\n"
            "  !<tag:example.com,2026:secret |\n"
            "    malformed-tag-first-secret-210001\n"
            "    malformed-tag-next-secret-210002\n"
            "endpoint: keep-malformed-tag\n"
        )
        rendered = _redact(source)
        self.assertNotIn("malformed-tag-first-secret-210001", rendered)
        self.assertNotIn("malformed-tag-next-secret-210002", rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("endpoint: keep-malformed-tag", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_property_only_yaml_continuations_never_reach_retrieval(
        self, get_conversation, list_conversations
    ):
        cases = [
            (
                "api_key:\n"
                "  &credential !!str\n"
                "  |\n"
                "  retrieval-property-first-secret-220001\n"
                "  retrieval-property-next-secret-220002\n"
                "endpoint: keep-retrieval-property\n"
                "next_section: keep-retrieval-property-next\n",
                [
                    "retrieval-property-first-secret-220001",
                    "retrieval-property-next-secret-220002",
                ],
            ),
            (
                "? api_key\n"
                ": &credential !!str\n"
                "  >\n"
                "  retrieval-explicit-property-first-secret-230001\n"
                "  retrieval-explicit-property-next-secret-230002\n"
                "endpoint: keep-retrieval-explicit-property\n"
                "next_section: keep-retrieval-explicit-property-next\n",
                [
                    "retrieval-explicit-property-first-secret-230001",
                    "retrieval-explicit-property-next-secret-230002",
                ],
            ),
        ]

        list_conversations.return_value = [{"id": "project"}]
        for yaml_source, secrets in cases:
            with self.subTest(yaml_source=yaml_source):
                get_conversation.return_value = {
                    "title": "Deployment architecture",
                    "updated_at": "2026-12-07",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": (
                            "Deployment architecture details\n"
                            + yaml_source
                            + "Deployment architecture retrieval notes\n"
                        ),
                    }],
                }

                result = search_project_memory("deployment architecture")
                rendered = str(result)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertTrue(result["results"])
                self.assertTrue(result["results"][0]["excerpts"])
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn("endpoint:", rendered)
                self.assertIn("next_section:", rendered)


    def test_redacts_multiline_explicit_credential_keys(self):
        cases = [
            (
                "?\n"
                "  api_key\n"
                ": |\n"
                "  multiline-explicit-first-secret-310001\n"
                "  multiline-explicit-next-secret-310002\n"
                "endpoint: keep-multiline-explicit\n",
                [
                    "multiline-explicit-first-secret-310001",
                    "multiline-explicit-next-secret-310002",
                ],
                "endpoint: keep-multiline-explicit",
            ),
            (
                "- ?\n"
                "    api_key\n"
                "  : |\n"
                "    sequence-multiline-secret-320001\n"
                "    sequence-multiline-next-secret-320002\n"
                "  endpoint: keep-sequence-explicit\n"
                "- name: keep-second-item\n",
                [
                    "sequence-multiline-secret-320001",
                    "sequence-multiline-next-secret-320002",
                ],
                "endpoint: keep-sequence-explicit",
            ),
        ]

        for source, secrets, sibling in cases:
            with self.subTest(source=source):
                rendered = _redact(source)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn(sibling, rendered)

        sequence_result = _redact(cases[1][0])
        self.assertIn("keep-second-item", sequence_result)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_multiline_explicit_credential_keys_never_reach_retrieval(
        self, get_conversation, list_conversations
    ):
        sources = [
            (
                "?\n"
                "  api_key\n"
                ": |\n"
                "  retrieval-multiline-explicit-secret-330001\n"
                "  retrieval-multiline-explicit-next-330002\n"
                "endpoint: keep-retrieval-explicit\n"
            ),
            (
                "- ?\n"
                "    api_key\n"
                "  : |\n"
                "    retrieval-sequence-explicit-secret-340001\n"
                "    retrieval-sequence-explicit-next-340002\n"
                "  endpoint: keep-retrieval-sequence\n"
                "- name: keep-retrieval-second-item\n"
            ),
        ]

        list_conversations.return_value = [{"id": "project"}]

        for yaml_source in sources:
            with self.subTest(yaml_source=yaml_source):
                get_conversation.return_value = {
                    "title": "Deployment architecture",
                    "updated_at": "2026-12-07",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": (
                            "Deployment architecture details\n"
                            + yaml_source
                            + "Deployment architecture retrieval notes\n"
                        ),
                    }],
                }

                result = search_project_memory("deployment architecture")
                rendered = str(result)

                self.assertNotIn("retrieval-multiline-explicit-secret-330001", rendered)
                self.assertNotIn("retrieval-multiline-explicit-next-330002", rendered)
                self.assertNotIn("retrieval-sequence-explicit-secret-340001", rendered)
                self.assertNotIn("retrieval-sequence-explicit-next-340002", rendered)
                self.assertTrue(result["results"])
                self.assertTrue(result["results"][0]["excerpts"])
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    def test_redacts_property_only_plain_scalar_values(self):
        cases = [
            (
                "api_key:\n"
                "  &credential\n"
                "  plain-anchor-secret-350001\n"
                "endpoint: keep-plain-anchor\n",
                ["plain-anchor-secret-350001"],
                "endpoint: keep-plain-anchor",
            ),
            (
                "api_key:\n"
                "  !!str\n"
                "  plain-tag-secret-360001\n"
                "endpoint: keep-plain-tag\n",
                ["plain-tag-secret-360001"],
                "endpoint: keep-plain-tag",
            ),
            (
                "api_key: &credential inline-property-secret-370001\n"
                "endpoint: keep-inline-property\n",
                ["inline-property-secret-370001"],
                "endpoint: keep-inline-property",
            ),
            (
                "settings:\n"
                "  api_key:\n"
                "    &credential\n"
                "    nested-plain-secret-380001\n"
                "  endpoint: keep-nested-plain\n"
                "next_section: keep-next-section\n",
                ["nested-plain-secret-380001"],
                "endpoint: keep-nested-plain",
            ),
        ]

        for source, secrets, sibling in cases:
            with self.subTest(source=source):
                rendered = _redact(source)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn(sibling, rendered)

        self.assertIn("keep-next-section", _redact(cases[3][0]))

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_property_only_plain_scalars_never_reach_retrieval(
        self, get_conversation, list_conversations
    ):
        cases = [
            (
                "api_key:\n"
                "  &credential\n"
                "  retrieval-plain-anchor-secret-390001\n"
                "endpoint: keep-retrieval-plain-anchor\n",
                "retrieval-plain-anchor-secret-390001",
            ),
            (
                "api_key:\n"
                "  !!str\n"
                "  retrieval-plain-tag-secret-400001\n"
                "endpoint: keep-retrieval-plain-tag\n",
                "retrieval-plain-tag-secret-400001",
            ),
        ]

        list_conversations.return_value = [{"id": "project"}]

        for yaml_source, secret in cases:
            with self.subTest(yaml_source=yaml_source):
                get_conversation.return_value = {
                    "title": "Deployment architecture",
                    "updated_at": "2026-12-07",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": (
                            "Deployment architecture details\n"
                            + yaml_source
                            + "Deployment architecture retrieval notes\n"
                        ),
                    }],
                }

                result = search_project_memory("deployment architecture")
                rendered = str(result)

                self.assertNotIn(secret, rendered)
                self.assertTrue(result["results"])
                self.assertTrue(result["results"][0]["excerpts"])
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    def test_anchor_prefixed_malformed_tag_and_tab_indentation_fail_closed(self):
        malformed = (
            "api_key:\n"
            "  &credential !<tag:example.com,2026:secret |\n"
            "    malformed-anchor-tag-secret-410001\n"
            "endpoint: keep-anchor-tag-sibling\n"
        )
        rendered = _redact(malformed)

        self.assertNotIn("malformed-anchor-tag-secret-410001", rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("endpoint: keep-anchor-tag-sibling", rendered)

        tab_source = (
            "settings:\n"
            "  api_key: |\n"
            "\ttab-indented-secret-420001\n"
            "    tab-following-secret-420002\n"
            "  endpoint: keep-tab-endpoint\n"
            "next_section: keep-tab-next\n"
        )
        rendered = _redact(tab_source)

        self.assertNotIn("tab-indented-secret-420001", rendered)
        self.assertNotIn("tab-following-secret-420002", rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("endpoint: keep-tab-endpoint", rendered)
        self.assertIn("next_section: keep-tab-next", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_malformed_tag_and_tab_indentation_never_reach_retrieval(
        self, get_conversation, list_conversations
    ):
        sources = [
            (
                "api_key:\n"
                "  &credential !<tag:example.com,2026:secret |\n"
                "    retrieval-malformed-anchor-tag-secret-430001\n"
                "endpoint: keep-retrieval-anchor-tag\n",
                "retrieval-malformed-anchor-tag-secret-430001",
            ),
            (
                "settings:\n"
                "  api_key: |\n"
                "\tretrieval-tab-indented-secret-440001\n"
                "    retrieval-tab-following-secret-440002\n"
                "  endpoint: keep-retrieval-tab-endpoint\n"
                "next_section: keep-retrieval-tab-next\n",
                "retrieval-tab-indented-secret-440001",
            ),
        ]

        list_conversations.return_value = [{"id": "project"}]

        for yaml_source, secret in sources:
            with self.subTest(yaml_source=yaml_source):
                get_conversation.return_value = {
                    "title": "Deployment architecture",
                    "updated_at": "2026-12-07",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": (
                            "Deployment architecture details\n"
                            + yaml_source
                            + "Deployment architecture retrieval notes\n"
                        ),
                    }],
                }

                result = search_project_memory("deployment architecture")
                rendered = str(result)

                self.assertNotIn(secret, rendered)
                self.assertNotIn("retrieval-tab-following-secret-440002", rendered)
                self.assertTrue(result["results"])
                self.assertTrue(result["results"][0]["excerpts"])
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)



    def test_redacts_multiline_credential_value_nodes(self):
        cases = [
            (
                "api_key: plain-first-secret-510001\n"
                "  plain-continuation-secret-510002\n"
                "endpoint: keep-plain\n",
                [
                    "plain-first-secret-510001",
                    "plain-continuation-secret-510002",
                ],
                "endpoint: keep-plain",
            ),
            (
                "api_key: &credential anchored-first-secret-520001\n"
                "  anchored-continuation-secret-520002\n"
                "endpoint: keep-anchor\n",
                [
                    "anchored-first-secret-520001",
                    "anchored-continuation-secret-520002",
                ],
                "endpoint: keep-anchor",
            ),
            (
                "api_key: [flow-first-secret-530001,\n"
                "  flow-next-secret-530002]\n"
                "endpoint: keep-flow-sequence\n",
                [
                    "flow-first-secret-530001",
                    "flow-next-secret-530002",
                ],
                "endpoint: keep-flow-sequence",
            ),
            (
                "api_key: {first: flow-map-secret-540001,\n"
                "  second: flow-map-next-secret-540002}\n"
                "endpoint: keep-flow-map\n",
                [
                    "flow-map-secret-540001",
                    "flow-map-next-secret-540002",
                ],
                "endpoint: keep-flow-map",
            ),
            (
                'api_key: "quoted-first-secret-550001\n'
                '  quoted-next-secret-550002"\n'
                "endpoint: keep-quoted\n",
                [
                    "quoted-first-secret-550001",
                    "quoted-next-secret-550002",
                ],
                "endpoint: keep-quoted",
            ),
        ]

        for source, secrets, sibling in cases:
            with self.subTest(source=source):
                rendered = _redact(source)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn(sibling, rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_multiline_credential_value_nodes_never_reach_retrieval(
        self, get_conversation, list_conversations
    ):
        cases = [
            (
                "api_key: plain-first-secret-610001\n"
                "  plain-next-secret-610002\n"
                "endpoint: keep-retrieval-plain\n",
                ["plain-first-secret-610001", "plain-next-secret-610002"],
            ),
            (
                "api_key: [flow-first-secret-620001,\n"
                "  flow-next-secret-620002]\n"
                "endpoint: keep-retrieval-flow\n",
                ["flow-first-secret-620001", "flow-next-secret-620002"],
            ),
            (
                'api_key: "quoted-first-secret-630001\n'
                '  quoted-next-secret-630002"\n'
                "endpoint: keep-retrieval-quoted\n",
                ["quoted-first-secret-630001", "quoted-next-secret-630002"],
            ),
        ]

        list_conversations.return_value = [{"id": "project"}]

        for yaml_source, secrets in cases:
            with self.subTest(yaml_source=yaml_source):
                get_conversation.return_value = {
                    "title": "Deployment architecture",
                    "updated_at": "2026-12-07",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": (
                            "Deployment architecture details\n"
                            + yaml_source
                            + "Deployment architecture retrieval notes\n"
                        ),
                    }],
                }

                result = search_project_memory("deployment architecture")
                rendered = str(result)

                for secret in secrets:
                    self.assertNotIn(secret, rendered)

                self.assertTrue(result["results"])
                self.assertTrue(result["results"][0]["excerpts"])
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    def test_redacts_anchor_definitions_referenced_by_credentials(self):
        cases = [
            (
                "source_value: &credential anchor-definition-secret-560001\n"
                "api_key: *credential\n"
                "endpoint: keep-alias\n",
                ["anchor-definition-secret-560001"],
                ["source_value:", "api_key:", "endpoint: keep-alias"],
            ),
            (
                "source_value:\n"
                "  &credential\n"
                "  anchor-continuation-secret-570001\n"
                "api_key: *credential\n"
                "endpoint: keep-continuation-alias\n",
                ["anchor-continuation-secret-570001"],
                ["source_value:", "api_key:", "endpoint: keep-continuation-alias"],
            ),
        ]

        for source, secrets, preserved in cases:
            with self.subTest(source=source):
                rendered = _redact(source)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                for text in preserved:
                    self.assertIn(text, rendered)
                self.assertGreaterEqual(
                    rendered.count("[REDACTED_YAML_BLOCK]"), 2
                )

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_referenced_anchor_definitions_never_reach_retrieval(
        self, get_conversation, list_conversations
    ):
        sources = [
            (
                "source_value: &credential retrieval-anchor-secret-580001\n"
                "api_key: *credential\n"
                "endpoint: keep-retrieval-alias\n",
                "retrieval-anchor-secret-580001",
            ),
            (
                "source_value:\n"
                "  &credential\n"
                "  retrieval-anchor-continuation-secret-590001\n"
                "api_key: *credential\n"
                "endpoint: keep-retrieval-continuation\n",
                "retrieval-anchor-continuation-secret-590001",
            ),
        ]

        list_conversations.return_value = [{"id": "project"}]

        for yaml_source, secret in sources:
            with self.subTest(yaml_source=yaml_source):
                get_conversation.return_value = {
                    "title": "Deployment architecture",
                    "updated_at": "2026-12-07",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": (
                            "Deployment architecture details\n"
                            + yaml_source
                            + "Deployment architecture retrieval notes\n"
                        ),
                    }],
                }

                result = search_project_memory("deployment architecture")
                rendered = str(result)

                self.assertNotIn(secret, rendered)
                self.assertTrue(result["results"])
                self.assertTrue(result["results"][0]["excerpts"])
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)



    def test_redacts_outdented_flow_collections_and_nested_credential_aliases(self):
        flow_cases = [
            (
                "api_key: [\n"
                "  flow-secret-710001,\n"
                "]\n"
                "endpoint: keep-flow-outdent\n",
                ["flow-secret-710001"],
                "endpoint: keep-flow-outdent",
            ),
            (
                "api_key: {\n"
                "  token: flow-map-secret-720001,\n"
                "}\n"
                "endpoint: keep-map-outdent\n",
                ["flow-map-secret-720001"],
                "endpoint: keep-map-outdent",
            ),
        ]

        alias_cases = [
            (
                "source_value: &credential nested-alias-secret-730001\n"
                "api_key: [*credential]\n"
                "endpoint: keep-nested-alias\n",
                ["nested-alias-secret-730001"],
                "source_value:",
            ),
            (
                "source_value: &credential nested-map-alias-secret-740001\n"
                "api_key: {token: *credential}\n"
                "endpoint: keep-nested-map-alias\n",
                ["nested-map-alias-secret-740001"],
                "source_value:",
            ),
            (
                "source_value: &credential multiline-alias-secret-750001\n"
                "api_key: [\n"
                "  *credential,\n"
                "]\n"
                "endpoint: keep-multiline-alias\n",
                ["multiline-alias-secret-750001"],
                "source_value:",
            ),
            (
                "settings: {source: &credential nested-anchor-secret-760001}\n"
                "api_key: {token: *credential}\n"
                "endpoint: keep-nested-anchor\n",
                ["nested-anchor-secret-760001"],
                "settings:",
            ),
            (
                "settings: [&credential nested-sequence-anchor-secret-770001]\n"
                "api_key: [*credential]\n"
                "endpoint: keep-sequence-anchor\n",
                ["nested-sequence-anchor-secret-770001"],
                "settings:",
            ),
            (
                "- &credential sequence-anchor-secret-780001\n"
                "- api_key: [*credential]\n"
                "  endpoint: keep-sequence-alias\n",
                ["sequence-anchor-secret-780001"],
                '"[REDACTED_YAML_BLOCK]"',
            ),
        ]

        for source, secrets, sibling in flow_cases + alias_cases:
            with self.subTest(source=source):
                rendered = _redact(source)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn(sibling, rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_outdented_flow_and_nested_aliases_never_reach_retrieval(
        self, get_conversation, list_conversations
    ):
        cases = [
            (
                "api_key: [\n"
                "  retrieval-flow-secret-810001,\n"
                "]\n"
                "endpoint: keep-retrieval-flow\n",
                ["retrieval-flow-secret-810001"],
            ),
            (
                "source_value: &credential retrieval-nested-alias-secret-820001\n"
                "api_key: {token: *credential}\n"
                "endpoint: keep-retrieval-nested-alias\n",
                ["retrieval-nested-alias-secret-820001"],
            ),
            (
                "settings: {source: &credential retrieval-flow-anchor-secret-830001}\n"
                "api_key: [*credential]\n"
                "endpoint: keep-retrieval-flow-anchor\n",
                ["retrieval-flow-anchor-secret-830001"],
            ),
        ]

        list_conversations.return_value = [{"id": "project"}]

        for yaml_source, secrets in cases:
            with self.subTest(yaml_source=yaml_source):
                get_conversation.return_value = {
                    "title": "Deployment architecture",
                    "updated_at": "2026-12-07",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": (
                            "Deployment architecture details\n"
                            + yaml_source
                            + "Deployment architecture retrieval notes\n"
                        ),
                    }],
                }

                result = search_project_memory("deployment architecture")
                rendered = str(result)

                for secret in secrets:
                    self.assertNotIn(secret, rendered)

                self.assertTrue(result["results"])
                self.assertTrue(result["results"][0]["excerpts"])
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)



    def test_redacts_continuation_flow_nodes_with_outdented_closers(self):
        cases = [
            (
                "api_key:\n"
                "  [\n"
                "    continuation-flow-secret-910001,\n"
                "]\n"
                "endpoint: keep-continuation-flow\n",
                "continuation-flow-secret-910001",
                "endpoint: keep-continuation-flow",
            ),
            (
                "api_key:\n"
                "  {\n"
                "    token: continuation-map-secret-920001,\n"
                "}\n"
                "endpoint: keep-continuation-map\n",
                "continuation-map-secret-920001",
                "endpoint: keep-continuation-map",
            ),
        ]

        for source, secret, sibling in cases:
            with self.subTest(source=source):
                rendered = _redact(source)
                self.assertNotIn(secret, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn(sibling, rendered)
                self.assertNotIn("\\n]\\n", rendered)
                self.assertNotIn("\\n}\\n", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_continuation_flow_nodes_with_outdented_closers_never_reach_retrieval(
        self, get_conversation, list_conversations
    ):
        cases = [
            (
                "api_key:\n"
                "  [\n"
                "    retrieval-continuation-flow-secret-990001,\n"
                "]\n"
                "endpoint: keep-retrieval-continuation-flow\n",
                "retrieval-continuation-flow-secret-990001",
            ),
            (
                "api_key:\n"
                "  {\n"
                "    token: retrieval-continuation-map-secret-991001,\n"
                "}\n"
                "endpoint: keep-retrieval-continuation-map\n",
                "retrieval-continuation-map-secret-991001",
            ),
        ]

        list_conversations.return_value = [{"id": "project"}]

        for yaml_source, secret in cases:
            with self.subTest(yaml_source=yaml_source):
                get_conversation.return_value = {
                    "title": "Deployment architecture",
                    "updated_at": "2026-12-07",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": (
                            "Deployment architecture details\n"
                            + yaml_source
                            + "Deployment architecture retrieval notes\n"
                        ),
                    }],
                }

                result = search_project_memory("deployment architecture")
                rendered = str(result)

                self.assertNotIn(secret, rendered)
                self.assertTrue(result["results"])
                self.assertTrue(result["results"][0]["excerpts"])
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
                self.assertIn("endpoint:", rendered)



    def test_redacts_multiline_quoted_flow_collection(self):
        source = (
            "deployment: architecture\n"
            "api_key: [\n"
            '  "first\n'
            "  ] still\n"
            "  flow-quoted-secret-20261207\n"
            '  ",\n'
            "  keep-item\n"
            "]\n"
            "notes: deployment architecture retrieval\n"
        )
        rendered = _redact(source)
        self.assertNotIn("flow-quoted-secret-20261207", rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("notes: deployment architecture retrieval", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_multiline_quoted_flow_collection_never_reaches_retrieval(
        self, get_conversation, list_conversations
    ):
        secret = "retrieval-flow-quoted-secret-20261207"
        list_conversations.return_value = [{"id": "project"}]
        get_conversation.return_value = {
            "title": "Deployment architecture",
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "project_key": "frisbee",
                "content": (
                    "deployment: architecture\n"
                    "api_key: [\n"
                    '  "first\n'
                    "  ] still\n"
                    f"  {secret}\n"
                    '  ",\n'
                    "  keep-item\n"
                    "]\n"
                    "notes: deployment architecture retrieval\n"
                ),
            }],
        }
        result = search_project_memory("deployment architecture")
        rendered = str(result)
        self.assertNotIn(secret, rendered)
        self.assertTrue(result["results"])
        self.assertTrue(result["results"][0]["excerpts"])
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    def test_mismatched_flow_delimiters_fail_closed(self):
        source = (
            "deployment: architecture\n"
            "api_key: [\n"
            "} # wrong closer\n"
            "malformed-flow-secret-20261207\n"
            "notes: deployment architecture retrieval\n"
        )
        rendered = _redact(source)
        self.assertNotIn("malformed-flow-secret-20261207", rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertNotIn("notes:", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_mismatched_flow_delimiters_never_reach_retrieval(
        self, get_conversation, list_conversations
    ):
        secret = "retrieval-malformed-flow-secret-20261207"
        list_conversations.return_value = [{"id": "project"}]
        get_conversation.return_value = {
            "title": "Deployment architecture",
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "project_key": "frisbee",
                "content": (
                    "deployment: architecture\n"
                    "api_key: [\n"
                    "} # wrong closer\n"
                    f"{secret}\n"
                    "notes: deployment architecture retrieval\n"
                ),
            }],
        }
        result = search_project_memory("deployment architecture")
        rendered = str(result)
        self.assertNotIn(secret, rendered)
        self.assertTrue(result["results"])
        self.assertTrue(result["results"][0]["excerpts"])
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    def test_redacts_prefixed_yaml_credential_keys(self):
        secrets = [
            "openai-prefixed-secret-20261207",
            "google-prefixed-secret-20261207",
            "provider-prefixed-secret-20261207",
            "x-api-inline-secret-20261207",
            "x-auth-inline-secret-20261207",
            "x-api-block-secret-20261207",
            "x-auth-block-secret-20261207",
        ]
        source = (
            "deployment: architecture\n"
            "openai_api_key: " + secrets[0] + "\n"
            "google_api_key: " + secrets[1] + "\n"
            "provider_api_key: " + secrets[2] + "\n"
            "x-api-key: " + secrets[3] + "\n"
            "x-auth-token: " + secrets[4] + "\n"
            "headers:\n"
            "  x-api-key: |\n"
            "    " + secrets[5] + "\n"
            "  x-auth-token: |\n"
            "    " + secrets[6] + "\n"
            "  endpoint: keep-this-endpoint\n"
            "openai_api_key=" + "generic-assignment-secret-20261207\n"
        )
        rendered = _redact(source)
        for secret in secrets + ["generic-assignment-secret-20261207"]:
            self.assertNotIn(secret, rendered)
        self.assertGreaterEqual(rendered.count("[REDACTED_YAML_BLOCK]"), 7)
        self.assertIn("endpoint: keep-this-endpoint", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_prefixed_yaml_credential_keys_never_reach_retrieval(
        self, get_conversation, list_conversations
    ):
        secrets = [
            "retrieval-openai-prefixed-secret-20261207",
            "retrieval-google-prefixed-secret-20261207",
            "retrieval-provider-prefixed-secret-20261207",
            "retrieval-x-api-block-secret-20261207",
            "retrieval-x-auth-block-secret-20261207",
        ]
        list_conversations.return_value = [{"id": "project"}]
        get_conversation.return_value = {
            "title": "Deployment architecture",
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "project_key": "frisbee",
                "content": (
                    "deployment: architecture\n"
                    f"openai_api_key: {secrets[0]}\n"
                    f"google_api_key: {secrets[1]}\n"
                    f"provider_api_key: {secrets[2]}\n"
                    "headers:\n"
                    "  x-api-key: |\n"
                    f"    {secrets[3]}\n"
                    "  x-auth-token: |\n"
                    f"    {secrets[4]}\n"
                    "  endpoint: keep-retrieval-endpoint\n"
                    "notes: deployment architecture retrieval\n"
                ),
            }],
        }
        result = search_project_memory("deployment architecture")
        rendered = str(result)
        for secret in secrets:
            self.assertNotIn(secret, rendered)
        self.assertTrue(result["results"])
        self.assertTrue(result["results"][0]["excerpts"])
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("endpoint: keep-retrieval-endpoint", rendered)

    def test_multiline_quoted_alias_text_does_not_redact_unrelated_anchor(self):
        source = (
            "source_value: &credential ordinary-source-value-123456\n"
            'api_key: "first\n'
            "  *credential\n"
            '  last"\n'
            "endpoint: keep-unrelated-anchor\n"
        )
        rendered = _redact(source)
        self.assertIn(
            "source_value: &credential ordinary-source-value-123456",
            rendered,
        )
        self.assertNotIn("*credential", rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("endpoint: keep-unrelated-anchor", rendered)


    def test_unexpected_flow_closers_fail_closed(self):
        for closer in ["]", "}"]:
            with self.subTest(closer=closer):
                secret = "unexpected-close-secret-20261207"
                source = (
                    "api_key: " + closer + "\n"
                    + secret + "\n"
                    "endpoint: must-be-discarded\n"
                )
                rendered = _redact(source)
                self.assertNotIn(secret, rendered)
                self.assertNotIn("must-be-discarded", rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_unexpected_flow_closers_never_reach_retrieval(
        self, get_conversation, list_conversations
    ):
        list_conversations.return_value = [{"id": "project"}]
        for closer in ["]", "}"]:
            secret = "retrieval-unexpected-close-secret-20261207"
            get_conversation.return_value = {
                "title": "Deployment architecture",
                "updated_at": "2026-12-07",
                "messages": [{
                    "role": "user",
                    "project_key": "frisbee",
                    "content": (
                        "deployment: architecture\n"
                        "api_key: " + closer + "\n"
                        + secret + "\n"
                        "notes: deployment architecture retrieval\n"
                    ),
                }],
            }
            result = search_project_memory("deployment architecture")
            rendered = str(result)
            self.assertNotIn(secret, rendered)
            self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    def test_redacts_multiline_quoted_explicit_credential_key(self):
        source = (
            '? "openai_' + chr(92) + "\n"
            '  api_key"\n'
            ": multiline-explicit-quoted-key-secret-20261207\n"
            "notes: keep-explicit-key-sibling\n"
        )
        rendered = _redact(source)
        self.assertNotIn("multiline-explicit-quoted-key-secret-20261207", rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("notes: keep-explicit-key-sibling", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_multiline_quoted_explicit_key_never_reaches_retrieval(
        self, get_conversation, list_conversations
    ):
        secret = "retrieval-multiline-explicit-key-secret-20261207"
        list_conversations.return_value = [{"id": "project"}]
        get_conversation.return_value = {
            "title": "Deployment architecture",
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "project_key": "frisbee",
                "content": (
                    "deployment: architecture\n"
                    '? "openai_' + chr(92) + "\n"
                    '  api_key"\n'
                    ": " + secret + "\n"
                    "notes: deployment architecture retrieval\n"
                ),
            }],
        }
        result = search_project_memory("deployment architecture")
        rendered = str(result)
        self.assertNotIn(secret, rendered)
        self.assertTrue(result["results"])
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    def test_redacts_alias_based_explicit_credential_keys(self):
        secret = "alias-explicit-key-secret-20261207"
        source = (
            "credential_key: &k api_key\n"
            "? *k\n"
            ": " + secret + "\n"
            "notes: keep-alias-key-sibling\n"
        )
        rendered = _redact(source)
        self.assertNotIn(secret, rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("notes: keep-alias-key-sibling", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_alias_based_explicit_credential_key_never_reaches_retrieval(
        self, get_conversation, list_conversations
    ):
        secret = "retrieval-alias-explicit-key-secret-20261207"
        list_conversations.return_value = [{"id": "project"}]
        get_conversation.return_value = {
            "title": "Deployment architecture",
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "project_key": "frisbee",
                "content": (
                    "deployment: architecture\n"
                    "credential_key: &k api_key\n"
                    "? *k\n"
                    ": " + secret + "\n"
                    "notes: deployment architecture retrieval\n"
                ),
            }],
        }
        result = search_project_memory("deployment architecture")
        rendered = str(result)
        self.assertNotIn(secret, rendered)
        self.assertTrue(result["results"])
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    def test_anchor_resolution_respects_document_scope_and_redefinitions(self):
        source = (
            "---\n"
            "settings: &shared unrelated-safe-value-111\n"
            "...\n"
            "---\n"
            "source_value: &shared actual-secret-value-222\n"
            "api_key: *shared\n"
            "safe_old: &repeat preserve-old-anchor-333\n"
            "source_new: &repeat actual-new-secret-444\n"
            "refresh_token: *repeat\n"
        )
        rendered = _redact(source)
        self.assertNotIn("actual-secret-value-222", rendered)
        self.assertNotIn("actual-new-secret-444", rendered)
        self.assertIn("unrelated-safe-value-111", rendered)
        self.assertIn("preserve-old-anchor-333", rendered)
        self.assertIn("settings: &shared", rendered)
        self.assertNotIn('settings: "[REDACTED_YAML_BLOCK]"', rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    def test_multiline_quoted_alias_lookalikes_preserve_unrelated_anchor(self):
        cases = [
            (
                'source_value: &credential ordinary-safe-value-111\n'
                'api_key: "first\n'
                '  *credential\n'
                '  last"\n'
                'endpoint: keep-double-quoted-alias\n',
                "ordinary-safe-value-111",
            ),
            (
                "source_value: &credential ordinary-safe-value-222\n"
                "api_key: 'first\n"
                "  *credential\n"
                "  last'\n"
                "endpoint: keep-single-quoted-alias\n",
                "ordinary-safe-value-222",
            ),
        ]
        for source, safe_value in cases:
            with self.subTest(safe_value=safe_value):
                rendered = _redact(source)
                self.assertIn(safe_value, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)


    def test_anchor_resolution_ignores_indented_document_marker_text(self):
        secret = "indented-document-marker-secret-20261207"
        source = (
            "source_value: &credential " + secret + "\n"
            "description: |\n"
            "  ---\n"
            "  ...\n"
            "  preserve-indented-marker-text\n"
            "api_key: *credential\n"
            "endpoint: keep-after-block-scalar\n"
        )
        rendered = _redact(source)
        self.assertNotIn(secret, rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("preserve-indented-marker-text", rendered)
        self.assertIn("endpoint: keep-after-block-scalar", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_indented_document_marker_alias_never_reaches_retrieval(
        self, get_conversation, list_conversations
    ):
        secret = "retrieval-indented-document-marker-secret-20261207"
        list_conversations.return_value = [{"id": "project"}]
        get_conversation.return_value = {
            "title": "Deployment architecture",
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "project_key": "frisbee",
                "content": (
                    "deployment: architecture\n"
                    "source_value: &credential " + secret + "\n"
                    "description: |\n"
                    "  ---\n"
                    "  ...\n"
                    "  preserve-indented-marker-text\n"
                    "api_key: *credential\n"
                    "notes: deployment architecture retrieval\n"
                ),
            }],
        }
        result = search_project_memory("deployment architecture")
        rendered = str(result)
        self.assertNotIn(secret, rendered)
        self.assertTrue(result["results"])
        self.assertIn("preserve-indented-marker-text", rendered)


    def test_anchor_lookalikes_inside_scalar_text_do_not_shadow_real_anchor(self):
        secret = "block-scalar-anchor-shadow-secret-20261207"
        source = (
            "source_value: &credential " + secret + "\n"
            "notes: |\n"
            "  &credential fake-anchor-text\n"
            "  *credential fake-alias-text\n"
            "api_key: *credential\n"
            "endpoint: keep-after-scalar\n"
        )
        rendered = _redact(source)
        self.assertNotIn(secret, rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("&credential fake-anchor-text", rendered)
        self.assertIn("*credential fake-alias-text", rendered)
        self.assertIn("endpoint: keep-after-scalar", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_scalar_anchor_lookalikes_never_leak_credentials_from_retrieval(
        self, get_conversation, list_conversations
    ):
        secret = "retrieval-block-scalar-anchor-shadow-secret-20261207"
        list_conversations.return_value = [{"id": "project"}]
        get_conversation.return_value = {
            "title": "Deployment architecture",
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "project_key": "frisbee",
                "content": (
                    "deployment: architecture\n"
                    "source_value: &credential " + secret + "\n"
                    "notes: |\n"
                    "  &credential fake-anchor-text\n"
                    "  *credential fake-alias-text\n"
                    "api_key: *credential\n"
                    "notes2: deployment architecture retrieval\n"
                ),
            }],
        }
        result = search_project_memory("deployment architecture")
        rendered = str(result)
        self.assertNotIn(secret, rendered)
        self.assertTrue(result["results"])
        self.assertIn("&credential fake-anchor-text", rendered)


    def test_plain_scalar_alias_lookalike_preserves_unrelated_anchor(self):
        source = (
            "source_value: &credential unrelated-safe-value-20261207\n"
            "api_key: first\n"
            "  *credential is continued plain scalar text\n"
            "endpoint: keep-after-plain-scalar\n"
        )
        rendered = _redact(source)
        self.assertIn(
            "source_value: &credential unrelated-safe-value-20261207",
            rendered,
        )
        self.assertNotIn('source_value: "[REDACTED_YAML_BLOCK]"', rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertIn("endpoint: keep-after-plain-scalar", rendered)


    def test_inline_explicit_block_scalar_anchor_text_does_not_shadow_real_anchor(self):
        secret = "explicit-inline-anchor-shadow-secret-20261207"
        source = (
            "source_value: &credential " + secret + "\n"
            "? api_key: |\n"
            "    &credential literal block content not an anchor\n"
            "refresh_token: *credential\n"
        )
        rendered = _redact(source)
        self.assertNotIn(secret, rendered)
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)
        self.assertNotIn("literal block content not an anchor", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_inline_explicit_scalar_anchor_lookalike_never_leaks_retrieval(
        self, get_conversation, list_conversations
    ):
        secret = "retrieval-explicit-inline-anchor-shadow-secret-20261207"
        list_conversations.return_value = [{"id": "project"}]
        get_conversation.return_value = {
            "title": "Deployment architecture",
            "updated_at": "2026-12-07",
            "messages": [{
                "role": "user",
                "project_key": "frisbee",
                "content": (
                    "deployment: architecture\n"
                    "source_value: &credential " + secret + "\n"
                    "? api_key: |\n"
                    "    &credential literal block content not an anchor\n"
                    "refresh_token: *credential\n"
                    "notes: deployment architecture retrieval\n"
                ),
            }],
        }
        result = search_project_memory("deployment architecture")
        rendered = str(result)
        self.assertNotIn(secret, rendered)
        self.assertTrue(result["results"])
        self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    def test_redacts_remaining_b2_yaml_alias_scalar_and_malformed_key_bypasses(self):
        cases = [
            (
                "deployment: architecture\n"
                "credential_key: &k api_key\n"
                "*k: implicit-alias-key-secret-20261207\n"
                "notes: keep-implicit-alias-sibling\n",
                ["implicit-alias-key-secret-20261207"],
                ["notes: keep-implicit-alias-sibling"],
            ),
            (
                "deployment: architecture\n"
                "credential_key: &k api_key\n"
                "config: {*k: flow-map-alias-key-secret-20261207, safe: keep-flow-sibling}\n"
                "notes: keep-flow-map-outer-sibling\n",
                ["flow-map-alias-key-secret-20261207"],
                ["safe: keep-flow-sibling", "notes: keep-flow-map-outer-sibling"],
            ),
            (
                "deployment: architecture\n"
                "credential_key: &k api_key\n"
                "config:\n"
                "  {*k: continuation-flow-alias-key-secret-20261207, safe: keep-continuation-flow-safe}\n"
                "notes: keep-continuation-flow-map-sibling\n",
                ["continuation-flow-alias-key-secret-20261207"],
                ["safe: keep-continuation-flow-safe", "notes: keep-continuation-flow-map-sibling"],
            ),
            (
                "deployment: architecture\n"
                "credential_key: &k api_key\n"
                "config: {*k: same-line-redefinition-secret-20261207, replacement: &k safe_name, safe: keep-redefinition-flow-sibling}\n"
                "notes: keep-same-line-redefinition-sibling\n",
                ["same-line-redefinition-secret-20261207"],
                ["safe: keep-redefinition-flow-sibling", "notes: keep-same-line-redefinition-sibling"],
            ),
            (
                "deployment: architecture\n"
                "source: &credential explicit-plain-shadow-secret-20261207\n"
                "? description\n"
                ": ordinary plain\n"
                "  &credential fake-anchor-text\n"
                "api_key: *credential\n"
                "notes: keep-explicit-plain-sibling\n",
                ["explicit-plain-shadow-secret-20261207"],
                ["notes: keep-explicit-plain-sibling", "&credential fake-anchor-text"],
            ),
            (
                "deployment: architecture\n"
                "source_value: &credential same-line-shadow-secret-20261207\n"
                "description: harmless &credential decoy\n"
                "api_key: *credential\n"
                "notes: keep-same-line-shadow-sibling\n",
                ["same-line-shadow-secret-20261207"],
                ["description: harmless &credential decoy", "notes: keep-same-line-shadow-sibling"],
            ),
            (
                "deployment: architecture\n"
                '? "api_key\n'
                ": malformed-explicit-key-secret-20261207\n"
                "notes: keep-malformed-key-sibling\n",
                ["malformed-explicit-key-secret-20261207"],
                ["notes: keep-malformed-key-sibling"],
            ),
            (
                "deployment: architecture\n"
                "api_key: |\n"
                "unindented-block-secret-20261207\n"
                "notes: ambiguous-malformed-tail\n",
                ["unindented-block-secret-20261207"],
                [],
            ),
            (
                "deployment: architecture\n"
                "api_key: |\n"
                "- dash-prefixed-block-secret-20261207\n"
                "notes: ambiguous-dash-tail\n",
                ["dash-prefixed-block-secret-20261207"],
                [],
            ),
            (
                "deployment: architecture\n"
                "token: bare-token-secret-20261207\n"
                "secret: bare-secret-value-20261207\n"
                "github_token: vendor-token-secret-20261207\n"
                "oauth_token: oauth-token-secret-20261207\n"
                "notes: keep-generic-token-sibling\n",
                [
                    "bare-token-secret-20261207",
                    "bare-secret-value-20261207",
                    "vendor-token-secret-20261207",
                    "oauth-token-secret-20261207",
                ],
                ["notes: keep-generic-token-sibling"],
            ),
            (
                "deployment: architecture\n"
                '"api key": whitespace-key-secret-20261207\n'
                '"api.key": dotted-key-secret-20261207\n'
                "notes: keep-normalized-key-sibling\n",
                [
                    "whitespace-key-secret-20261207",
                    "dotted-key-secret-20261207",
                ],
                ["notes: keep-normalized-key-sibling"],
            ),
        ]

        for source, secrets, preserved in cases:
            with self.subTest(secrets=secrets):
                rendered = _redact(source)
                for secret in secrets:
                    self.assertNotIn(secret, rendered)
                for text in preserved:
                    self.assertIn(text, rendered)
                self.assertIn("[REDACTED_YAML_BLOCK]", rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_remaining_b2_yaml_bypasses_never_reach_memory_retrieval(
        self, get_conversation, list_conversations
    ):
        fixtures = [
            (
                "implicit-alias",
                "deployment: architecture\n"
                "credential_key: &k api_key\n"
                "*k: retrieval-implicit-alias-secret-20261207\n"
                "notes: keep-retrieval-implicit-alias\n",
                "retrieval-implicit-alias-secret-20261207",
                "keep-retrieval-implicit-alias",
            ),
            (
                "flow-map-alias",
                "deployment: architecture\n"
                "credential_key: &k api_key\n"
                "config: {*k: retrieval-flow-map-alias-secret-20261207, safe: keep-flow-map-safe-value}\n"
                "notes: keep-retrieval-flow-map-sibling\n",
                "retrieval-flow-map-alias-secret-20261207",
                ("keep-flow-map-safe-value", "keep-retrieval-flow-map-sibling"),
            ),
            (
                "continuation-flow-map-alias",
                "deployment: architecture\n"
                "credential_key: &k api_key\n"
                "config:\n"
                "  {*k: retrieval-continuation-flow-map-secret-20261207, safe: keep-continuation-flow-map-safe}\n"
                "notes: keep-retrieval-continuation-flow-map-sibling\n",
                "retrieval-continuation-flow-map-secret-20261207",
                ("keep-continuation-flow-map-safe", "keep-retrieval-continuation-flow-map-sibling"),
            ),
            (
                "same-line-flow-redefinition",
                "deployment: architecture\n"
                "credential_key: &k api_key\n"
                "config: {*k: retrieval-same-line-redefinition-secret-20261207, replacement: &k safe_name, safe: keep-retrieval-redefinition-flow-sibling}\n"
                "notes: keep-retrieval-same-line-redefinition\n",
                "retrieval-same-line-redefinition-secret-20261207",
                ("keep-retrieval-redefinition-flow-sibling", "keep-retrieval-same-line-redefinition"),
            ),
            (
                "explicit-plain-shadow",
                "deployment: architecture\n"
                "source: &credential retrieval-explicit-plain-shadow-secret-20261207\n"
                "? description\n"
                ": ordinary plain\n"
                "  &credential fake-anchor-text\n"
                "api_key: *credential\n"
                "notes: keep-retrieval-explicit-plain-sibling\n",
                "retrieval-explicit-plain-shadow-secret-20261207",
                "keep-retrieval-explicit-plain-sibling",
            ),
            (
                "same-line-plain-shadow",
                "deployment: architecture\n"
                "source_value: &credential retrieval-same-line-shadow-secret-20261207\n"
                "description: harmless &credential decoy\n"
                "api_key: *credential\n"
                "notes: keep-retrieval-same-line-description\n",
                "retrieval-same-line-shadow-secret-20261207",
                ("description: harmless &credential decoy", "keep-retrieval-same-line-description"),
            ),
            (
                "malformed-explicit-key",
                "deployment: architecture\n"
                '? "api_key\n'
                ": retrieval-malformed-explicit-key-secret-20261207\n"
                "notes: keep-retrieval-malformed-key-sibling\n",
                "retrieval-malformed-explicit-key-secret-20261207",
                "keep-retrieval-malformed-key-sibling",
            ),
            (
                "malformed-block-scalar",
                "deployment: architecture\n"
                "api_key: |\n"
                "retrieval-unindented-block-secret-20261207\n"
                "notes: ambiguous-malformed-retrieval-tail\n",
                "retrieval-unindented-block-secret-20261207",
                None,
            ),
            (
                "malformed-dash-block-scalar",
                "deployment: architecture\n"
                "api_key: |\n"
                "- retrieval-dash-prefixed-block-secret-20261207\n"
                "notes: ambiguous-dash-retrieval-tail\n",
                "retrieval-dash-prefixed-block-secret-20261207",
                None,
            ),
            (
                "generic-token-secret-keys",
                "deployment: architecture\n"
                "token: retrieval-bare-token-secret-20261207\n"
                "secret: retrieval-bare-secret-value-20261207\n"
                "github_token: retrieval-vendor-token-secret-20261207\n"
                "oauth_token: retrieval-oauth-token-secret-20261207\n"
                "notes: keep-generic-token-retrieval-sibling\n",
                (
                    "retrieval-bare-token-secret-20261207",
                    "retrieval-bare-secret-value-20261207",
                    "retrieval-vendor-token-secret-20261207",
                    "retrieval-oauth-token-secret-20261207",
                ),
                "keep-generic-token-retrieval-sibling",
            ),
            (
                "normalized-keys",
                "deployment: architecture\n"
                '"api key": retrieval-whitespace-key-secret-20261207\n'
                '"api.key": retrieval-dotted-key-secret-20261207\n'
                "notes: keep-retrieval-normalized-key-sibling\n",
                (
                    "retrieval-whitespace-key-secret-20261207",
                    "retrieval-dotted-key-secret-20261207",
                ),
                "keep-retrieval-normalized-key-sibling",
            ),
        ]
        for fixture in fixtures:
            list_conversations.return_value = [{"id": fixture[0]}]
            get_conversation.return_value = {
                "title": "Deployment architecture",
                "updated_at": "2026-12-07",
                "messages": [{
                    "role": "user",
                    "project_key": "frisbee",
                    "content": fixture[1],
                }],
            }

            result = search_project_memory("deployment architecture")
            rendered = str(result)
            secrets = fixture[2]
            for secret in secrets if isinstance(secrets, tuple) else (secrets,):
                self.assertNotIn(secret, rendered)
            preserved = fixture[3]
            if preserved:
                preserved_values = (
                    preserved if isinstance(preserved, (tuple, list))
                    else (preserved,)
                )
                for preserved_value in preserved_values:
                    self.assertIn(preserved_value, rendered)
            self.assertTrue(result["results"])
            self.assertIn("[REDACTED_YAML_BLOCK]", rendered)


    def test_redacts_remaining_yaml_anchor_flow_and_malformed_bypasses(self):
        fixtures = [
            (
                "continuation plain anchor",
                "deployment: architecture\n"
                "credential_key: &k\n"
                "  api_key\n"
                "*k: continuation-anchor-secret-20261208\n"
                "notes: keep-continuation-anchor-sibling\n",
                "continuation-anchor-secret-20261208",
                "keep-continuation-anchor-sibling",
            ),
            (
                "quoted continuation anchor",
                "deployment: architecture\n"
                "credential_key: &k\n"
                '  "api_key"\n'
                "*k: quoted-continuation-anchor-secret-20261208\n"
                "notes: keep-quoted-continuation-anchor-sibling\n",
                "quoted-continuation-anchor-secret-20261208",
                "keep-quoted-continuation-anchor-sibling",
            ),
            (
                "block scalar anchor",
                "deployment: architecture\n"
                "credential_key: &k |-\n"
                "  api_key\n"
                "*k: block-anchor-secret-20261208\n"
                "notes: keep-block-anchor-sibling\n",
                "block-anchor-secret-20261208",
                "keep-block-anchor-sibling",
            ),
            (
                "folded block scalar anchor in flow map",
                "deployment: architecture\n"
                "credential_key: &k >-\n"
                "  api_key\n"
                "config: {*k: flow-block-anchor-secret-20261208, safe: keep-flow-block-anchor-sibling}\n",
                "flow-block-anchor-secret-20261208",
                "keep-flow-block-anchor-sibling",
            ),
            (
                "nested ordinary flow credential",
                "deployment: architecture\n"
                "config: {api_key: {nested: flow-nested-secret-20261208}, safe: keep-nested-flow-sibling}\n",
                "flow-nested-secret-20261208",
                "keep-nested-flow-sibling",
            ),
            (
                "alias-backed ordinary flow value",
                "deployment: architecture\n"
                "source: &credential flow-alias-target-secret-20261208\n"
                "config: {api_key: *credential, safe: keep-alias-flow-sibling}\n",
                "flow-alias-target-secret-20261208",
                "keep-alias-flow-sibling",
            ),
            (
                "flow scalar anchor lookalike",
                "deployment: architecture\n"
                "source_value: &credential flow-scalar-shadow-secret-20261208\n"
                "config: {description: harmless &credential decoy}\n"
                "api_key: *credential\n"
                "notes: keep-flow-description\n",
                "flow-scalar-shadow-secret-20261208",
                "description: harmless &credential decoy",
            ),
            (
                "flow alias-key value alias target",
                "deployment: architecture\n"
                "credential_key: &k api_key\n"
                "secret_source: &s flow-alias-key-target-secret-20261208\n"
                "config: {*k: *s, safe: keep-alias-key-value-sibling}\n",
                "flow-alias-key-target-secret-20261208",
                "keep-alias-key-value-sibling",
            ),
            (
                "mismatched flow delimiters",
                "deployment: architecture\n"
                "credential_key: &k api_key\n"
                "config: {broken: ] *k: malformed-flow-secret-20261208}\n"
                "notes: tail-after-malformed-flow\n",
                "malformed-flow-secret-20261208",
                None,
            ),
            (
                "invalid escape in explicit credential key",
                "deployment: architecture\n"
                '? "api_key\\q"\n'
                ": malformed-escaped-key-secret-20261208\n"
                "notes: keep-malformed-escape-sibling\n",
                "malformed-escaped-key-secret-20261208",
                "keep-malformed-escape-sibling",
            ),
            (
                "colon-prefixed malformed scalar tail",
                "deployment: architecture\n"
                "api_key: |\n"
                ": malformed-colon-tail-secret-20261208\n"
                "notes: tail-after-colon-malformation\n",
                "malformed-colon-tail-secret-20261208",
                None,
            ),
            (
                "valid sequence siblings after empty scalar",
                "deployment: architecture\n"
                "items:\n"
                "  - api_key: |\n"
                "  - notes: keep-valid-sequence-note\n"
                "  - config: keep-valid-sequence-config\n",
                None,
                ("keep-valid-sequence-note", "keep-valid-sequence-config"),
            ),
            (
                "negative credential identifier",
                "deployment: architecture\n"
                "not_a_secret: keep-negative-identifier\n"
                "notes: keep-negative-identifier-sibling\n",
                None,
                ("not_a_secret: keep-negative-identifier", "keep-negative-identifier-sibling"),
            ),
        ]
        for label, source, secret, preserved in fixtures:
            with self.subTest(label=label):
                rendered = _redact(source)
                if secret:
                    self.assertNotIn(secret, rendered)
                if preserved:
                    values = preserved if isinstance(preserved, tuple) else (preserved,)
                    for value in values:
                        self.assertIn(value, rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_remaining_yaml_anchor_flow_and_malformed_bypasses_never_reach_retrieval(
        self, get_conversation, list_conversations
    ):
        fixtures = [
            (
                "continuation-anchor",
                "credential_key: &k\n"
                "  api_key\n"
                "*k: retrieval-continuation-anchor-secret-20261208\n"
                "notes: keep-retrieval-continuation-anchor\n",
                "retrieval-continuation-anchor-secret-20261208",
                "keep-retrieval-continuation-anchor",
            ),
            (
                "quoted-continuation-anchor",
                "credential_key: &k\n"
                '  "api_key"\n'
                "*k: retrieval-quoted-continuation-anchor-secret-20261208\n"
                "notes: keep-retrieval-quoted-continuation-anchor\n",
                "retrieval-quoted-continuation-anchor-secret-20261208",
                "keep-retrieval-quoted-continuation-anchor",
            ),
            (
                "block-anchor",
                "credential_key: &k |-\n"
                "  api_key\n"
                "*k: retrieval-block-anchor-secret-20261208\n"
                "notes: keep-retrieval-block-anchor\n",
                "retrieval-block-anchor-secret-20261208",
                "keep-retrieval-block-anchor",
            ),
            (
                "nested-flow",
                "config: {api_key: {nested: retrieval-flow-nested-secret-20261208}, safe: keep-retrieval-flow-safe}\n",
                "retrieval-flow-nested-secret-20261208",
                "keep-retrieval-flow-safe",
            ),
            (
                "alias-flow-value",
                "source: &credential retrieval-flow-alias-target-secret-20261208\n"
                "config: {api_key: *credential, safe: keep-retrieval-alias-flow-safe}\n",
                "retrieval-flow-alias-target-secret-20261208",
                "keep-retrieval-alias-flow-safe",
            ),
            (
                "flow-scalar-shadow",
                "source_value: &credential retrieval-flow-scalar-shadow-secret-20261208\n"
                "config: {description: harmless &credential decoy}\n"
                "api_key: *credential\n"
                "notes: keep-retrieval-flow-description\n",
                "retrieval-flow-scalar-shadow-secret-20261208",
                ("keep-retrieval-flow-description", "description: harmless &credential decoy"),
            ),
            (
                "flow-alias-key-value-target",
                "credential_key: &k api_key\n"
                "secret_source: &s retrieval-flow-alias-key-target-secret-20261208\n"
                "config: {*k: *s, safe: keep-retrieval-alias-key-value-safe}\n",
                "retrieval-flow-alias-key-target-secret-20261208",
                "keep-retrieval-alias-key-value-safe",
            ),
            (
                "mismatched-flow",
                "credential_key: &k api_key\n"
                "config: {broken: ] *k: retrieval-malformed-flow-secret-20261208}\n"
                "notes: tail-after-malformed-flow\n",
                "retrieval-malformed-flow-secret-20261208",
                None,
            ),
            (
                "invalid-explicit-escape",
                '? "api_key\\q"\n'
                ": retrieval-malformed-explicit-escape-secret-20261208\n"
                "notes: keep-retrieval-explicit-escape-sibling\n",
                "retrieval-malformed-explicit-escape-secret-20261208",
                "keep-retrieval-explicit-escape-sibling",
            ),
            (
                "malformed-colon-tail",
                "api_key: |\n"
                ": retrieval-malformed-colon-tail-secret-20261208\n"
                "notes: tail-after-colon-malformation\n",
                "retrieval-malformed-colon-tail-secret-20261208",
                None,
            ),
        ]
        list_conversations.return_value = [{"id": "project"}]
        for label, content, secret, preserved in fixtures:
            with self.subTest(label=label):
                get_conversation.return_value = {
                    "title": "Deployment architecture",
                    "updated_at": "2026-12-08",
                    "messages": [{
                        "role": "user",
                        "project_key": "frisbee",
                        "content": "deployment: architecture\n" + content
                        + "\nDeployment architecture retrieval context.",
                    }],
                }
                rendered = str(search_project_memory("deployment architecture"))
                self.assertNotIn(secret, rendered)
                if preserved:
                    values = preserved if isinstance(preserved, tuple) else (preserved,)
                    for value in values:
                        self.assertIn(value, rendered)

    @patch("storage.list_conversations")
    @patch("storage.get_conversation")
    @with_project_memory_row_adapter
    def test_mixed_scope_conversation_metadata_and_bodies_stay_project_scoped(
        self, get_conversation, list_conversations
    ):
        private_title_old = "PERSONAL_OLD_CONVERSATION_TITLE_SENTINEL"
        private_title_new = "PERSONAL_NEW_CONVERSATION_TITLE_SENTINEL"
        private_body_old = "PERSONAL_OLD_MATCHING_BODY_SENTINEL"
        private_body_new = "PERSONAL_NEW_MATCHING_BODY_SENTINEL"
        list_conversations.return_value = [
            {"id": "older-project-match"},
            {"id": "newer-project-match"},
        ]
        get_conversation.side_effect = [
            {
                "title": private_title_old,
                "updated_at": "2099-12-31T23:59:59+00:00",
                "messages": [
                    {
                        "role": "user",
                        "content": "Private deployment architecture " + private_body_old,
                        "created_at": "2099-12-31T23:59:59+00:00",
                    },
                    {
                        "role": "user",
                        "project_key": "frisbee",
                        "content": "My AI Agent deployment architecture PROJECT_OLDER_MATCH_SENTINEL",
                        "created_at": "2026-12-01T12:00:00+00:00",
                    },
                ],
            },
            {
                "title": private_title_new,
                "updated_at": "2000-01-01T00:00:00+00:00",
                "messages": [
                    {
                        "role": "user",
                        "content": "Private deployment architecture " + private_body_new,
                        "created_at": "2026-12-06T12:00:00+00:00",
                    },
                    {
                        "role": "user",
                        "project_key": "frisbee",
                        "content": "My AI Agent deployment architecture PROJECT_NEWER_MATCH_SENTINEL",
                        "created_at": "2026-12-05T12:00:00+00:00",
                    },
                ],
            },
        ]

        result = search_project_memory("deployment architecture")
        list_conversations.assert_called_once_with(include_metadata=False)

        self.assertEqual(len(result["results"]), 2)
        for memory_result in result["results"]:
            self.assertNotIn("title", memory_result)
            self.assertNotIn("updated_at", memory_result)
            self.assertNotIn("created_at", memory_result)
        rendered = str(result)
        for secret in (
            private_title_old,
            private_title_new,
            private_body_old,
            private_body_new,
        ):
            self.assertNotIn(secret, rendered)
        self.assertIn("PROJECT_NEWER_MATCH_SENTINEL", result["results"][0]["excerpts"][0])
        self.assertIn("PROJECT_OLDER_MATCH_SENTINEL", result["results"][1]["excerpts"][0])


    def test_redacts_multiple_pgp_private_secret_and_subkey_blocks(self):
        armor_blocks = [
            ("PGP PRIVATE KEY BLOCK", "PGP_PRIVATE_KEY_SENTINEL_A"),
            ("PGP SECRET KEY BLOCK", "PGP_SECRET_KEY_SENTINEL_B"),
            ("PGP SECRET SUBKEY BLOCK", "PGP_SECRET_SUBKEY_SENTINEL_C"),
        ]
        source = "SAFE_SIBLING_BEFORE_PGP_BLOCKS\n"
        for label, sentinel in armor_blocks:
            source += (
                "-----BEGIN " + label + "-----\n"
                "Version: OpenPGP test implementation\n"
                "Comment: armor metadata is part of the protected block\n"
                + sentinel + "\n"
                "-----END " + label + "-----\n"
            )
        source += "SAFE_SIBLING_AFTER_PGP_BLOCKS\n"

        rendered = _redact(source)

        self.assertEqual(rendered.count("[REDACTED_PRIVATE_KEY]"), 3)
        self.assertIn("SAFE_SIBLING_BEFORE_PGP_BLOCKS", rendered)
        self.assertIn("SAFE_SIBLING_AFTER_PGP_BLOCKS", rendered)
        for label, sentinel in armor_blocks:
            self.assertNotIn(sentinel, rendered)
            self.assertNotIn("-----BEGIN " + label + "-----", rendered)
            self.assertNotIn("-----END " + label + "-----", rendered)

    def test_unterminated_or_mismatched_pgp_footer_redacts_through_eof(self):
        cases = [
            ("unterminated",
             "prefix\n-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
             "PGP_UNTERMINATED_PRIVATE_SENTINEL\nPGP_UNTERMINATED_TAIL_SENTINEL\n"),
            ("mismatched-footer",
             "prefix\n-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
             "PGP_MISMATCHED_PRIVATE_SENTINEL\n"
             "-----END PGP SECRET KEY BLOCK-----\n"
             "-----END PGP PRIVATE KEY BLOCK-----PGP_MALFORMED_FOOTER_SUFFIX_SENTINEL_PGP_MISMATCHED_TRAILING_SENTINEL\n"),
        ]
        for label, source in cases:
            with self.subTest(label=label):
                rendered = _redact(source)
                self.assertTrue(rendered.endswith("[REDACTED_PRIVATE_KEY]"))
                for sentinel in (
                    "PGP_UNTERMINATED_PRIVATE_SENTINEL",
                    "PGP_UNTERMINATED_TAIL_SENTINEL",
                    "PGP_MISMATCHED_PRIVATE_SENTINEL",
                    "PGP_MISMATCHED_TRAILING_SENTINEL",
                ):
                    self.assertNotIn(sentinel, rendered)

    def test_crlf_pgp_private_armor_is_redacted_and_public_armor_is_preserved(self):
        private = (
            "  -----BEGIN PGP\tPRIVATE KEY BLOCK-----\r\n"
            "Version: OpenPGP test implementation\r\n"
            "PGP_CRLF_PRIVATE_SENTINEL\r\n"
            "  -----END PGP PRIVATE KEY BLOCK-----\r\n"
        )
        public = (
            "-----BEGIN PGP PUBLIC KEY BLOCK-----\r\n"
            "Version: public key fixture\r\n"
            "PGP_PUBLIC_MATERIAL_PRESERVE_SENTINEL\r\n"
            "-----END PGP PUBLIC KEY BLOCK-----\r\n"
        )
        source = "SAFE_BEFORE_CRLF_BLOCK\r\n" + private + "SAFE_BETWEEN_BLOCKS\r\n" + public + "SAFE_AFTER_PUBLIC_BLOCK"
        rendered = _redact(source)

        self.assertNotIn("PGP_CRLF_PRIVATE_SENTINEL", rendered)
        self.assertNotIn(private, rendered)
        self.assertIn(public, rendered)
        self.assertIn("SAFE_BEFORE_CRLF_BLOCK", rendered)
        self.assertIn("SAFE_BETWEEN_BLOCKS", rendered)
        self.assertIn("SAFE_AFTER_PUBLIC_BLOCK", rendered)

    def test_snippet_redacts_pgp_material_before_before_inside_and_after_queries(self):
        payload = "\n".join(
            "PGP_SNIPPET_PRIVATE_SENTINEL_%02d" % index
            for index in range(80)
        )
        source = (
            "BEFORE_QUERY_SENTINEL\n"
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            "Version: OpenPGP test implementation\n"
            + payload + "\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            "AFTER_QUERY_SENTINEL\n"
        )

        before = _snippet(source, ["before_query_sentinel"])
        inside = _snippet(source, ["pgp"])
        after = _snippet(source, ["after_query_sentinel"])

        self.assertIn("BEFORE_QUERY_SENTINEL", before)
        self.assertEqual(inside, "")
        self.assertIn("AFTER_QUERY_SENTINEL", after)
        for snippet in (before, inside, after):
            self.assertNotIn("PGP_SNIPPET_PRIVATE_SENTINEL", snippet)
            self.assertNotIn("BEGIN PGP PRIVATE KEY", snippet)
            self.assertNotIn("END PGP PRIVATE KEY", snippet)

    @patch("workplace_memory.list_project_memory_messages")
    def test_pgp_private_material_never_reaches_final_memory_results(self, messages):
        sentinel = "PGP_FINAL_MEMORY_PRIVATE_SENTINEL_123456789"
        content = (
            "deployment architecture SAFE_PROJECT_CONTEXT_BEFORE\n"
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            "outer material before inner armor\n"
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            "Version: OpenPGP test implementation\n"
            + sentinel + "\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            "PGP_FINAL_MEMORY_OUTER_AFTER_INNER_SENTINEL_987654321\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            "SAFE_PROJECT_CONTEXT_AFTER deployment architecture\n"
        )
        messages.return_value = _retrieval_metadata([{
            "conversation_id": "project-memory",
            "role": "user",
            "content": content,
            "created_at": "2026-12-08T12:00:00+00:00",
        }])

        result = search_project_memory("deployment architecture")
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(sentinel, serialized)
        self.assertNotIn("PGP_FINAL_MEMORY_OUTER_AFTER_INNER_SENTINEL_987654321", serialized)
        self.assertNotIn("BEGIN PGP PRIVATE KEY", serialized)
        self.assertIn("[REDACTED_PRIVATE_KEY]", serialized)
        self.assertIn("SAFE_PROJECT_CONTEXT_BEFORE", serialized)

        header_query_result = search_project_memory("PGP PRIVATE KEY BLOCK")
        header_query_rendered = repr(header_query_result)
        self.assertNotIn(sentinel, header_query_rendered)
        self.assertNotIn("BEGIN PGP PRIVATE KEY", header_query_rendered)
        self.assertNotIn("END PGP PRIVATE KEY", header_query_rendered)
        self.assertIn("[REDACTED_PRIVATE_KEY]", header_query_rendered)


    def test_nested_pgp_private_secret_and_subkey_labels_fail_closed(self):
        labels = (
            "PGP PRIVATE KEY BLOCK",
            "PGP SECRET KEY BLOCK",
            "PGP PRIVATE SUBKEY BLOCK",
            "PGP SECRET SUBKEY BLOCK",
        )
        for index, label in enumerate(labels):
            with self.subTest(label=label):
                outer = f"PGP_NESTED_OUTER_{index}_SENTINEL"
                inner = f"PGP_NESTED_INNER_{index}_SENTINEL"
                after_inner = f"PGP_NESTED_AFTER_INNER_CLOSE_{index}_SENTINEL"
                after_outer = f"PGP_NESTED_AFTER_OUTER_CLOSE_{index}_SENTINEL"
                source = (
                    "SAFE_BEFORE_NESTED_PGP\n"
                    f"-----BEGIN {label}-----\n"
                    + outer + "\n"
                    + f"-----BEGIN {label}-----\n"
                    + inner + "\n"
                    + f"-----END {label}-----\n"
                    + after_inner + "\n"
                    + f"-----END {label}-----\n"
                    + after_outer
                )
                rendered = _redact(source)
                self.assertTrue(rendered.endswith("[REDACTED_PRIVATE_KEY]"))
                self.assertIn("SAFE_BEFORE_NESTED_PGP", rendered)
                for secret in (outer, inner, after_inner, after_outer):
                    self.assertNotIn(secret, rendered)

    def test_mismatched_nested_pgp_private_and_secret_labels_fail_closed(self):
        for outer_kind, inner_kind in (("PRIVATE", "SECRET"), ("SECRET", "PRIVATE")):
            with self.subTest(outer=outer_kind, inner=inner_kind):
                sentinels = (
                    f"PGP_MISMATCHED_NESTED_{outer_kind}_OUTER_SENTINEL",
                    f"PGP_MISMATCHED_NESTED_{inner_kind}_INNER_SENTINEL",
                    f"PGP_MISMATCHED_NESTED_{outer_kind}_TAIL_SENTINEL",
                )
                source = (
                    f"-----BEGIN PGP {outer_kind} KEY BLOCK-----\n"
                    + sentinels[0] + "\n"
                    + f"-----BEGIN PGP {inner_kind} KEY BLOCK-----\n"
                    + sentinels[1] + "\n"
                    + f"-----END PGP {inner_kind} KEY BLOCK-----\n"
                    + sentinels[2] + "\n"
                    + f"-----END PGP {outer_kind} KEY BLOCK-----\n"
                )
                rendered = _redact(source)
                self.assertTrue(rendered.endswith("[REDACTED_PRIVATE_KEY]"))
                for secret in sentinels:
                    self.assertNotIn(secret, rendered)

    def test_premature_matching_pgp_footer_cannot_expose_following_private_material(self):
        first = "PGP_PREMATURE_FOOTER_FIRST_BODY_SENTINEL"
        later = "PGP_PREMATURE_FOOTER_PRIVATE_MATERIAL_AFTER_SENTINEL"
        source = (
            "SAFE_BEFORE_PREMATURE_PGP\n"
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            + first + "\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            + later + "\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            "SAFE_AFTER_PREMATURE_PGP\n"
        )
        rendered = _redact(source)
        self.assertTrue(rendered.endswith("[REDACTED_PRIVATE_KEY]"))
        self.assertIn("SAFE_BEFORE_PREMATURE_PGP", rendered)
        self.assertNotIn(first, rendered)
        self.assertNotIn(later, rendered)
        self.assertNotIn("SAFE_AFTER_PREMATURE_PGP", rendered)

    def test_adjacent_independent_pgp_blocks_preserve_safe_surrounding_text(self):
        first_secret = "PGP_ADJACENT_PRIVATE_SENTINEL_111111"
        second_secret = "PGP_ADJACENT_SECRET_SUBKEY_SENTINEL_222222"
        source = (
            "SAFE_TEXT_BEFORE_ADJACENT_BLOCKS\n"
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            + first_secret + "\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            "SAFE_TEXT_BETWEEN_ADJACENT_BLOCKS\n"
            "-----BEGIN PGP SECRET SUBKEY BLOCK-----\n"
            + second_secret + "\n"
            "-----END PGP SECRET SUBKEY BLOCK-----\n"
            "SAFE_TEXT_AFTER_ADJACENT_BLOCKS\n"
        )
        rendered = _redact(source)
        for secret in (first_secret, second_secret):
            self.assertNotIn(secret, rendered)
        for safe in (
            "SAFE_TEXT_BEFORE_ADJACENT_BLOCKS",
            "SAFE_TEXT_BETWEEN_ADJACENT_BLOCKS",
            "SAFE_TEXT_AFTER_ADJACENT_BLOCKS",
        ):
            self.assertIn(safe, rendered)
        self.assertEqual(rendered.count("[REDACTED_PRIVATE_KEY]"), 2)

    def test_pgp_private_armor_supports_case_and_lf_crlf_and_bare_cr(self):
        variants = (
            ("-----begin pgp private key block-----", "-----END PGP PRIVATE KEY BLOCK-----", "\n"),
            ("-----BEGIN PGP SECRET KEY BLOCK-----", "-----end pgp secret key block-----", "\r\n"),
            ("-----Begin PGP Private Subkey Block-----", "-----eNd PgP pRiVaTe sUbKeY bLoCk-----", "\r"),
        )
        for index, (opening, closing, newline) in enumerate(variants):
            with self.subTest(newline=repr(newline), opening=opening):
                sentinel = f"PGP_NEWLINE_CASE_SENTINEL_{index}_987654"
                source = (
                    "SAFE_BEFORE_ARMOR" + newline + opening + newline
                    + sentinel + newline + closing + newline + "SAFE_AFTER_ARMOR"
                )
                rendered = _redact(source)
                self.assertNotIn(sentinel, rendered)
                self.assertIn("[REDACTED_PRIVATE_KEY]", rendered)
                self.assertIn("SAFE_BEFORE_ARMOR", rendered)
                self.assertIn("SAFE_AFTER_ARMOR", rendered)

    def test_pgp_delimiters_accept_ascii_spaces_tabs_and_fail_closed_on_other_whitespace(self):
        secret = "PGP_HORIZONTAL_WHITESPACE_SECRET_SENTINEL_123456"
        accepted = (
            "SAFE_BEFORE_HSPACE\r\n"
            " \t-----BEGIN\tPGP  PRIVATE\tKEY BLOCK----- \t\r\n"
            + secret + "\r\n"
            "\t-----END\tPGP PRIVATE KEY BLOCK----- \t\r\n"
            "SAFE_AFTER_HSPACE"
        )
        rendered = _redact(accepted)
        self.assertNotIn(secret, rendered)
        self.assertIn("SAFE_BEFORE_HSPACE", rendered)
        self.assertIn("SAFE_AFTER_HSPACE", rendered)

        unsupported_secret = "PGP_UNSUPPORTED_VERTICAL_WHITESPACE_SENTINEL_654321"
        unsupported = (
            "-----BEGIN PGP\vPRIVATE KEY BLOCK-----\n"
            + unsupported_secret + "\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            "SAFE_AFTER_UNSUPPORTED_WHITESPACE"
        )
        rejected = _redact(unsupported)
        self.assertTrue(rejected.endswith("[REDACTED_PRIVATE_KEY]"))
        self.assertNotIn(unsupported_secret, rejected)
        self.assertNotIn("SAFE_AFTER_UNSUPPORTED_WHITESPACE", rejected)

    def test_malformed_embedded_and_suffixed_pgp_footers_fail_closed(self):
        cases = {
            "missing-close-dashes": "-----END PGP PRIVATE KEY BLOCK----\n",
            "unexpected-suffix": "-----END PGP PRIVATE KEY BLOCK-----TRAILING_JUNK\n",
            "embedded-footer": "prefix -----END PGP PRIVATE KEY BLOCK----- suffix\n",
            "mismatched-public-footer": "-----END PGP PUBLIC KEY BLOCK-----\n",
        }
        for name, footer in cases.items():
            with self.subTest(name=name):
                secret = f"PGP_MALFORMED_FOOTER_{name}_SENTINEL"
                source = (
                    "SAFE_BEFORE_MALFORMED_FOOTER\n"
                    "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
                    + secret + "\n" + footer
                    + "PGP_MALFORMED_FOOTER_TAIL_SENTINEL\n"
                    "SAFE_AFTER_MALFORMED_FOOTER"
                )
                rendered = _redact(source)
                self.assertTrue(rendered.endswith("[REDACTED_PRIVATE_KEY]"))
                self.assertIn("SAFE_BEFORE_MALFORMED_FOOTER", rendered)
                self.assertNotIn(secret, rendered)
                self.assertNotIn("PGP_MALFORMED_FOOTER_TAIL_SENTINEL", rendered)
                self.assertNotIn("SAFE_AFTER_MALFORMED_FOOTER", rendered)

    def test_fail_closed_on_later_malformed_block_preserves_prior_redactions(self):
        first_secret = "PGP_FIRST_VALID_BLOCK_SECRET_SENTINEL_123456"
        second_secret = "PGP_SECOND_NESTED_BLOCK_SECRET_SENTINEL_654321"
        third_secret = "PGP_SECOND_BLOCK_AFTER_INNER_CLOSE_SENTINEL_abcdef"
        source = (
            "SAFE_BEFORE_BOTH_BLOCKS\n"
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            + first_secret + "\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            "SAFE_BETWEEN_BLOCKS\n"
            "-----BEGIN PGP SECRET KEY BLOCK-----\n"
            + second_secret + "\n"
            "-----BEGIN PGP SECRET KEY BLOCK-----\n"
            "inner material\n"
            "-----END PGP SECRET KEY BLOCK-----\n"
            + third_secret + "\n"
            "-----END PGP SECRET KEY BLOCK-----\n"
        )
        rendered = _redact(source)
        self.assertIn("SAFE_BEFORE_BOTH_BLOCKS", rendered)
        self.assertIn("SAFE_BETWEEN_BLOCKS", rendered)
        for secret in (first_secret, second_secret, third_secret):
            self.assertNotIn(secret, rendered)
        self.assertEqual(rendered.count("[REDACTED_PRIVATE_KEY]"), 2)


    def test_malformed_second_footer_after_premature_valid_footer_fails_closed(self):
        first = "PGP_FIRST_VALID_FOOTER_BODY_SENTINEL_123456"
        later = "PGP_PRIVATE_MATERIAL_AFTER_PREMATURE_FOOTER_SENTINEL_654321"
        source = (
            "SAFE_BEFORE_PREMATURE_FOOTER\n"
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            + first + "\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            + later + "\n"
            "-----END PGPP PRIVATE KEY BLOCK-----\n"
            "SAFE_AFTER_MALFORMED_SECOND_FOOTER\n"
        )
        rendered = _redact(source)
        self.assertTrue(rendered.endswith("[REDACTED_PRIVATE_KEY]"))
        self.assertIn("SAFE_BEFORE_PREMATURE_FOOTER", rendered)
        self.assertNotIn(first, rendered)
        self.assertNotIn(later, rendered)
        self.assertNotIn("SAFE_AFTER_MALFORMED_SECOND_FOOTER", rendered)

        malformed_openers = (
            ("missing-space-after-begin", "-----BEGINPGP PRIVATE KEY BLOCK-----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
            ("missing-space-after-pgp", "-----BEGIN PGPPRIVATE KEY BLOCK-----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
            ("no-begin-dashes", "BEGIN PGP PRIVATE KEY BLOCK-----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
            ("short-begin-dashes", "----BEGIN PGP PRIVATE KEY BLOCK-----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
            ("long-begin-dashes", "------BEGIN PGP PRIVATE KEY BLOCK-----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
            ("short-end-dashes", "-----BEGIN PGP PRIVATE KEY BLOCK----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
            ("private-key-separator", "-----BEGIN PGP PRIVATEKEY BLOCK-----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
            ("secret-key-separator", "-----BEGIN PGP SECRET-KEY BLOCK-----",
             "-----END PGP SECRET KEY BLOCK-----"),
            ("private-subkey-separator", "-----BEGIN PGP PRIVATE SUBKEYBLOCK-----",
             "-----END PGP PRIVATE SUBKEY BLOCK-----"),
            ("secret-subkey-separator", "-----BEGIN PGP SECRET SUB-KEY BLOCK-----",
             "-----END PGP SECRET SUBKEY BLOCK-----"),
            ("pgp-internal-period", "-----BEGIN P.G.P PRIVATE KEY BLOCK-----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
            ("private-internal-period", "-----BEGIN PGP PRIV.ATE KEY BLOCK-----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
            ("key-internal-underscore", "-----BEGIN PGP PRIVATE K_EY BLOCK-----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
            ("private-internal-space", "-----BEGIN PGP PRIV ATE KEY BLOCK-----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
            ("block-internal-period", "-----BEGIN PGP PRIVATE KEY BL.OCK-----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
            ("secret-mixed-case-punctuation", "-----bEgIn P@G#P sE.CRET S_U BKEY BL.OCK-----",
             "-----eNd PgP SeCrEt SuBkEy BlOcK-----"),
            ("private-subkey-internal-spaces", "-----BEGIN P G P P R I V A T E S U B K E Y B L O C K-----",
             "-----END PGP PRIVATE SUBKEY BLOCK-----"),
            ("private-internal-tab", "-----BEGIN PGP PRIV\tATE KEY BLOCK-----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
            ("block-internal-form-feed", "-----BEGIN PGP PRIVATE KEY BLO\fCK-----",
             "-----END PGP PRIVATE KEY BLOCK-----"),
        )
        public_material = "PGP_MALFORMED_BEGIN_PUBLIC_MATERIAL_PRESERVE_SENTINEL"
        public_block = (
            "-----BEGIN PGP PUBLIC KEY BLOCK-----\n"
            + public_material + "\n"
            "-----END PGP PUBLIC KEY BLOCK-----\n"
        )

        for name, opening, footer in malformed_openers:
            with self.subTest(malformed_opening=name):
                private = "PGP_MALFORMED_BEGIN_%s_PRIVATE_SENTINEL_123456" % name.upper()
                after_footer = "PGP_MALFORMED_BEGIN_%s_AFTER_FOOTER_SENTINEL_654321" % name.upper()
                safe_before = "SAFE_BEFORE_MALFORMED_BEGIN_" + name.upper()
                safe_after = "SAFE_AFTER_MALFORMED_BEGIN_" + name.upper()
                source = (
                    safe_before + "\n" + public_block + opening + "\n"
                    + private + "\n" + footer + "\n"
                    + after_footer + "\n" + safe_after
                )

                redacted = _redact(source)
                self.assertTrue(redacted.endswith("[REDACTED_PRIVATE_KEY]"))
                self.assertIn(safe_before, redacted)
                self.assertIn(public_block, redacted)
                self.assertIn(public_material, redacted)
                for secret in (opening, private, after_footer, safe_after):
                    self.assertNotIn(secret, redacted)

                before_excerpt = _snippet(source, [safe_before.casefold()])
                inside_excerpt = _snippet(source, [private.casefold()])
                after_excerpt = _snippet(source, [after_footer.casefold()])
                self.assertIn(safe_before, before_excerpt)
                self.assertIn(public_material, before_excerpt)
                self.assertEqual(inside_excerpt, "")
                self.assertEqual(after_excerpt, "")
                for snippet in (before_excerpt, inside_excerpt, after_excerpt):
                    self.assertNotIn(private, snippet)
                    self.assertNotIn(after_footer, snippet)
                    self.assertNotIn(safe_after, snippet)

                memory_content = "deployment architecture " + source
                with patch(
                    "workplace_memory.list_project_memory_messages",
                    return_value=_retrieval_metadata([{
                        "conversation_id": "malformed-pgp-project-memory",
                        "role": "user",
                        "content": memory_content,
                        "created_at": "2026-12-08T12:30:00+00:00",
                    }]),
                ):
                    result = search_project_memory("deployment architecture")
                serialized = json.dumps(result, ensure_ascii=False)
                self.assertIn(safe_before, serialized)
                self.assertIn(public_material, serialized)
                self.assertIn("[REDACTED_PRIVATE_KEY]", serialized)
                for secret in (opening, private, after_footer, safe_after):
                    self.assertNotIn(secret, serialized)


        # A malformed nested BEGIN with any dash count is a nesting signal,
        # not a replacement closing delimiter for the original private block.
        public_material = "PGP_NESTED_DASH_PUBLIC_MATERIAL_PRESERVE_SENTINEL"
        public_block = (
            "-----BEGIN PGP PUBLIC KEY BLOCK-----\n"
            + public_material + "\n"
            "-----END PGP PUBLIC KEY BLOCK-----\n"
        )
        for dash_count in (0, 1, 2, 3, 4, 6):
            with self.subTest(nested_begin_dash_count=dash_count):
                before = f"SAFE_BEFORE_NESTED_DASH_{dash_count}"
                outer = f"PGP_NESTED_DASH_OUTER_{dash_count}_PRIVATE_SENTINEL"
                inner = f"PGP_NESTED_DASH_INNER_{dash_count}_PRIVATE_SENTINEL"
                after_inner = f"PGP_NESTED_DASH_AFTER_INNER_{dash_count}_PRIVATE_SENTINEL"
                after_outer = f"PGP_NESTED_DASH_AFTER_OUTER_{dash_count}_PRIVATE_SENTINEL"
                following = f"PGP_NESTED_DASH_FOLLOWING_{dash_count}_SENTINEL"
                nested_opening = "-" * dash_count + "BEGIN PGP PRIVATE KEY BLOCK-----"
                source = (
                    before + "\n" + public_block
                    + "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
                    + outer + "\n" + nested_opening + "\n"
                    + inner + "\n"
                    "-----END PGP PRIVATE KEY BLOCK-----\n"
                    + after_inner + "\n"
                    "-----END PGP PRIVATE KEY BLOCK-----\n"
                    + after_outer + "\n" + following
                )

                rendered = _redact(source)
                self.assertTrue(rendered.endswith("[REDACTED_PRIVATE_KEY]"))
                self.assertIn(before, rendered)
                self.assertIn(public_material, rendered)
                for secret in (outer, inner, after_inner, after_outer, following):
                    self.assertNotIn(secret, rendered)

                before_excerpt = _snippet(source, [before.casefold()])
                self.assertIn(before, before_excerpt)
                self.assertIn(public_material, before_excerpt)
                self.assertEqual(_snippet(source, [inner.casefold()]), "")
                self.assertEqual(_snippet(source, [following.casefold()]), "")
                for secret in (outer, inner, after_inner, after_outer, following):
                    self.assertNotIn(secret, before_excerpt)

                with patch(
                    "workplace_memory.list_project_memory_messages",
                    return_value=_retrieval_metadata([{
                        "conversation_id": f"nested-dash-{dash_count}",
                        "role": "user",
                        "content": "deployment architecture " + source,
                        "created_at": "2026-12-08T12:45:00+00:00",
                    }]),
                ):
                    result = search_project_memory("deployment architecture")
                serialized = json.dumps(result, ensure_ascii=False)
                self.assertIn(before, serialized)
                self.assertIn(public_material, serialized)
                self.assertIn("[REDACTED_PRIVATE_KEY]", serialized)
                for secret in (outer, inner, after_inner, after_outer, following):
                    self.assertNotIn(secret, serialized)

        # LF, CRLF and bare CR keep the same conservative candidate behavior.
        for newline in ("\n", "\r\n", "\r"):
            private = "PGP_OBFUSCATED_NEWLINE_PRIVATE_SENTINEL_" + str(len(newline))
            tail = "PGP_OBFUSCATED_NEWLINE_TAIL_SENTINEL_" + str(len(newline))
            opening = " \t----BEGIN P.G.P PRIV.ATE K_EY BL.OCK----- \t"
            source = (
                "SAFE_BEFORE_OBFUSCATED_NEWLINE" + newline
                + opening + newline + private + newline
                + "-----END PGP PRIVATE KEY BLOCK-----" + newline + tail
            )
            rendered = _redact(source)
            self.assertIn("SAFE_BEFORE_OBFUSCATED_NEWLINE", rendered)
            self.assertNotIn(private, rendered)
            self.assertNotIn(tail, rendered)
            self.assertTrue(rendered.endswith("[REDACTED_PRIVATE_KEY]"))

        # Preserve public armor before and after an earlier valid private block.
        # Public armor following a malformed candidate is in its fail-closed
        # EOF region, and is deliberately not returned.
        public_before_material = "PGP_PUBLIC_BEFORE_MALFORMED_SENTINEL"
        public_after_valid_material = "PGP_PUBLIC_AFTER_VALID_PRIVATE_SENTINEL"
        public_after_malformed_material = "PGP_PUBLIC_AFTER_MALFORMED_PRIVATE_SENTINEL"
        public_before = (
            "-----BEGIN PGP PUBLIC KEY BLOCK-----\n" + public_before_material + "\n"
            "-----END PGP PUBLIC KEY BLOCK-----\n"
        )
        valid_private = (
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            "PGP_VALID_PRIVATE_BEFORE_MALFORMED_SENTINEL\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
        )
        public_after_valid = (
            "-----BEGIN PGP PUBLIC KEY BLOCK-----\n" + public_after_valid_material + "\n"
            "-----END PGP PUBLIC KEY BLOCK-----\n"
        )
        malformed_private = (
            "-----BEGIN PGP PRIVATE K_EY BLOCK-----\n"
            "PGP_MULTIPLE_MALFORMED_BLOCKS_FIRST_SENTINEL\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            "-----BEGIN P.G.P SECRET SUBKEY BLOCK-----\n"
            "PGP_MULTIPLE_MALFORMED_BLOCKS_SECOND_SENTINEL\n"
        )
        public_after_malformed = (
            "-----BEGIN PGP PUBLIC KEY BLOCK-----\n" + public_after_malformed_material + "\n"
            "-----END PGP PUBLIC KEY BLOCK-----\n"
        )
        source = (
            public_before + valid_private + public_after_valid
            + malformed_private + public_after_malformed + "SAFE_AFTER_MALFORMED_PUBLIC"
        )
        rendered = _redact(source)
        for preserved in (public_before_material, public_after_valid_material):
            self.assertIn(preserved, rendered)
        for hidden in (
            "PGP_VALID_PRIVATE_BEFORE_MALFORMED_SENTINEL",
            "PGP_MULTIPLE_MALFORMED_BLOCKS_FIRST_SENTINEL",
            "PGP_MULTIPLE_MALFORMED_BLOCKS_SECOND_SENTINEL",
            public_after_malformed_material,
            "SAFE_AFTER_MALFORMED_PUBLIC",
        ):
            self.assertNotIn(hidden, rendered)


        # Ordinary words that merely start with BEGIN or END are not armor
        # delimiters. They remain private body text; the real footer preserves
        # the unambiguous safe text that follows the closed block.
        body_beginner = "PGP_BODY_BEGINNER_WORD_PRIVATE_SENTINEL"
        body_end_user = "PGP_BODY_END_USER_WORD_PRIVATE_SENTINEL"
        safe_after_words = "SAFE_AFTER_PRIVATE_WITH_BEGINNER_AND_END_USER_WORDS"
        source = (
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            + body_beginner + "\n"
            + "BEGINNER is an ordinary word, not an armor opener.\n"
            + body_end_user + "\n"
            + "END user documentation is ordinary text, not an armor footer.\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            + safe_after_words
        )
        rendered = _redact(source)
        self.assertNotIn(body_beginner, rendered)
        self.assertNotIn(body_end_user, rendered)
        self.assertIn("[REDACTED_PRIVATE_KEY]", rendered)
        self.assertIn(safe_after_words, rendered)

        # The conservative candidate parser must catch these forms even though
        # the strict supported-syntax validator rejects each complete line.
        from workplace_memory import _PGP_PRIVATE_OPEN_LINE
        separator_cases = (
            ("priv-hyphen", "-----BEGIN PGP PRIV-ATE KEY BLOCK-----"),
            ("pgp-periods", "-----BEGIN P.G.P PRIVATE KEY BLOCK-----"),
            ("block-period", "-----BEGIN PGP PRIVATE KEY BL.OCK-----"),
            ("pgp-duplicate-periods", "-----BEGIN P..G..P PRIVATE KEY BLOCK-----"),
            ("priv-duplicate-hyphens", "-----BEGIN PGP PRIV--ATE KEY BLOCK-----"),
            ("key-duplicate-underscores", "-----BEGIN PGP PRIVATE K__EY BLOCK-----"),
            ("block-duplicate-periods", "-----BEGIN PGP PRIVATE KEY BL..OCK-----"),
        )
        for index, (name, opening) in enumerate(separator_cases):
            with self.subTest(separator_case=name):
                before = f"SAFE_BEFORE_SEPARATOR_{index}_UNIQUE"
                private = f"PGP_SEPARATOR_{index}_PRIVATE_SENTINEL_123456"
                after = f"PGP_SEPARATOR_{index}_FOOTERPROBE_AFTER_FOOTER_SENTINEL_234567"
                after_second = f"PGP_SEPARATOR_{index}_AFTER_SECOND_FOOTER_SENTINEL_345678"
                trailing = f"PGP_SEPARATOR_{index}_TRAILING_SENTINEL_456789"
                self.assertIsNone(_PGP_PRIVATE_OPEN_LINE.fullmatch(opening))
                source = (
                    before + "\n" + opening + "\n" + private + "\n"
                    "-----END PGP PRIVATE KEY BLOCK-----\n"
                    + after + "\n-----END PGP PRIVATE KEY BLOCK-----\n"
                    + after_second + "\n" + trailing
                )
                redacted = _redact(source)
                self.assertTrue(redacted.endswith("[REDACTED_PRIVATE_KEY]"))
                self.assertIn(before, redacted)
                for secret in (opening, private, after, after_second, trailing):
                    self.assertNotIn(secret, redacted)
                before_snippet = _snippet(source, [before.casefold()])
                self.assertIn(before, before_snippet)
                self.assertEqual(_snippet(source, [after.casefold()]), "")
                self.assertEqual(_snippet(source, [trailing.casefold()]), "")
                for secret in (private, after, after_second, trailing):
                    self.assertNotIn(secret, before_snippet)
                with patch(
                    "workplace_memory.list_project_memory_messages",
                    return_value=_retrieval_metadata([{
                        "conversation_id": f"separator-{index}",
                        "role": "user",
                        "content": "deployment architecture " + source,
                        "created_at": "2026-12-08T13:00:00+00:00",
                    }]),
                ):
                    result = search_project_memory("deployment architecture")
                    after_result = search_project_memory("footerprobe")
                rendered_result = json.dumps(result, ensure_ascii=False)
                self.assertIn(before, rendered_result)
                self.assertIn("[REDACTED_PRIVATE_KEY]", rendered_result)
                for secret in (opening, private, after, after_second, trailing):
                    self.assertNotIn(secret, rendered_result)
                self.assertEqual(after_result["results"], [])

        # Two nested malformed BEGIN candidates with different dash counts and
        # punctuation keep the complete outer private region redacted through EOF.
        nested_before = "SAFE_BEFORE_MULTIPLE_NESTED_SENTINEL"
        nested_outer = "PGP_MULTI_NESTED_OUTER_PRIVATE_SENTINEL_111111"
        nested_one = "PGP_MULTI_NESTED_FIRST_PRIVATE_SENTINEL_222222"
        nested_two = "PGP_MULTI_NESTED_SECOND_PRIVATE_SENTINEL_333333"
        nested_after_inner = "PGP_MULTI_NESTED_AFTER_INNER_FOOTER_SENTINEL_444444"
        nested_after_footers = "PGP_MULTI_NESTED_AFTER_SUBSEQUENT_FOOTERPROBE_SENTINEL_555555"
        nested_tail = "PGP_MULTI_NESTED_TRAILING_SENTINEL_666666"
        nested_opening_one = "--BEGIN P..G..P SECRET KEY BL..OCK-----"
        nested_opening_two = "------BEGIN PGP PRIV--ATE SUBKEY BLOCK-----"
        self.assertIsNone(_PGP_PRIVATE_OPEN_LINE.fullmatch(nested_opening_one))
        self.assertIsNone(_PGP_PRIVATE_OPEN_LINE.fullmatch(nested_opening_two))
        nested_source = (
            nested_before + "\n-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            + nested_outer + "\n" + nested_opening_one + "\n"
            + nested_one + "\n" + nested_opening_two + "\n" + nested_two + "\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            + nested_after_inner + "\n"
            "-----END PGP SECRET KEY BLOCK-----\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            + nested_after_footers + "\n" + nested_tail
        )
        nested_secrets = (
            nested_outer, nested_one, nested_two, nested_after_inner,
            nested_after_footers, nested_tail, nested_opening_one, nested_opening_two,
        )
        nested_redacted = _redact(nested_source)
        self.assertTrue(nested_redacted.endswith("[REDACTED_PRIVATE_KEY]"))
        self.assertIn(nested_before, nested_redacted)
        for secret in nested_secrets:
            self.assertNotIn(secret, nested_redacted)
        self.assertIn(nested_before, _snippet(nested_source, [nested_before.casefold()]))
        for secret in nested_secrets:
            self.assertNotIn(secret, _snippet(nested_source, [nested_before.casefold()]))
        for secret in (nested_outer, nested_one, nested_two, nested_after_inner,
                       nested_after_footers, nested_tail):
            self.assertEqual(_snippet(nested_source, [secret.casefold()]), "")
        with patch(
            "workplace_memory.list_project_memory_messages",
            return_value=_retrieval_metadata([{
                "conversation_id": "multiple-nested",
                "role": "assistant",
                "content": "deployment architecture " + nested_source,
                "created_at": "2026-12-08T13:05:00+00:00",
            }]),
        ):
            nested_result = search_project_memory("deployment architecture")
            nested_after_result = search_project_memory("footerprobe")
        nested_json = json.dumps(nested_result, ensure_ascii=False)
        self.assertIn(nested_before, nested_json)
        self.assertIn("[REDACTED_PRIVATE_KEY]", nested_json)
        for secret in nested_secrets:
            self.assertNotIn(secret, nested_json)
        self.assertEqual(nested_after_result["results"], [])

        # Independent LF, CRLF and bare-CR fixtures exercise redaction, snippets,
        # retrieval and JSON serialization on both sides of malformed nested armor.
        for newline_index, newline in enumerate(("\n", "\r\n", "\r")):
            with self.subTest(newline=repr(newline)):
                before = f"SAFE_BEFORE_NEWLINE_{newline_index}_UNIQUE"
                outer = f"PGP_NEWLINE_{newline_index}_OUTER_PRIVATE_SENTINEL_111111"
                inner = f"PGP_NEWLINE_{newline_index}_INNER_PRIVATE_SENTINEL_222222"
                after_inner = f"PGP_NEWLINE_{newline_index}_AFTER_INNER_FOOTER_SENTINEL_333333"
                after_footer = f"PGP_NEWLINE_{newline_index}_AFTER_SUBSEQUENT_FOOTER_SENTINEL_444444"
                tail = f"PGP_NEWLINE_{newline_index}_POSTFOOTER_LEAKCHECK_UNIQUE_555555"
                malformed_nested = "--BEGIN P.G.P PRIV-ATE K__EY BL..OCK-----"
                source = (
                    before + newline + "-----BEGIN PGP PRIVATE KEY BLOCK-----" + newline
                    + outer + newline + malformed_nested + newline + inner + newline
                    + "-----END PGP PRIVATE KEY BLOCK-----" + newline + after_inner + newline
                    + "-----END PGP SECRET KEY BLOCK-----" + newline + after_footer + newline
                    + "-----END PGP PRIVATE KEY BLOCK-----" + newline + tail
                )
                hidden = (outer, inner, after_inner, after_footer, tail, malformed_nested)
                redacted = _redact(source)
                self.assertTrue(redacted.endswith("[REDACTED_PRIVATE_KEY]"))
                self.assertIn(before, redacted)
                for secret in hidden:
                    self.assertNotIn(secret, redacted)
                before_snippet = _snippet(source, [before.casefold()])
                after_snippet = _snippet(source, [tail.casefold()])
                self.assertIn(before, before_snippet)
                self.assertEqual(after_snippet, "")
                for secret in hidden:
                    self.assertNotIn(secret, before_snippet)
                    self.assertNotIn(secret, after_snippet)
                with patch(
                    "workplace_memory.list_project_memory_messages",
                    return_value=_retrieval_metadata([{
                        "conversation_id": f"newline-{newline_index}",
                        "role": "user",
                        "content": "deployment architecture " + source,
                        "created_at": "2026-12-08T13:10:00+00:00",
                    }]),
                ):
                    result = search_project_memory("deployment architecture")
                    after_result = search_project_memory("leakcheck")
                result_json = json.dumps(result, ensure_ascii=False)
                self.assertIn(before, result_json)
                self.assertIn("[REDACTED_PRIVATE_KEY]", result_json)
                for secret in hidden:
                    self.assertNotIn(secret, result_json)
                self.assertEqual(after_result["results"], [])
                self.assertNotIn(tail, json.dumps(after_result, ensure_ascii=False))


    def test_f01_shortened_dash_nested_begin_with_single_footer_fails_closed(self):
        # F-01 discriminating reproducer: the shortened-dash nested BEGIN is
        # followed by exactly one canonical END. The old parser missed the
        # nested opener and therefore stopped at this only footer, exposing
        # the outer payload and all text after it.
        f01_public_material = "F01_PUBLIC_KEY_MATERIAL_PRESERVE_SENTINEL"
        f01_public_block = (
            "-----BEGIN PGP PUBLIC KEY BLOCK-----\n"
            + f01_public_material + "\n"
            "-----END PGP PUBLIC KEY BLOCK-----\n"
        )
        f01_private_region = (
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            "F01_OUTER_PRIVATE_BEFORE_NESTED\n"
            "----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            "F01_NESTED_PRIVATE_MATERIAL\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            "F01_OUTER_PRIVATE_AFTER_INNER_FOOTER\n"
            "F01_TRAILING_POST_FOOTER\n"
        )
        self.assertEqual(
            f01_private_region.count("-----END PGP PRIVATE KEY BLOCK-----"), 1
        )
        f01_source = "SAFE_BEFORE_F01\n" + f01_public_block + f01_private_region
        f01_private_sentinels = (
            "F01_OUTER_PRIVATE_BEFORE_NESTED",
            "F01_NESTED_PRIVATE_MATERIAL",
            "F01_OUTER_PRIVATE_AFTER_INNER_FOOTER",
            "F01_TRAILING_POST_FOOTER",
        )

        f01_redacted = _redact(f01_source)
        self.assertIn("SAFE_BEFORE_F01", f01_redacted)
        self.assertIn(f01_public_block, f01_redacted)
        self.assertTrue(f01_redacted.endswith("[REDACTED_PRIVATE_KEY]"))
        for sentinel in f01_private_sentinels:
            self.assertNotIn(sentinel, f01_redacted)

        f01_before_snippet = _snippet(f01_source, ["safe_before_f01"])
        f01_nested_snippet = _snippet(
            f01_source, ["f01_nested_private_material"]
        )
        f01_after_footer_snippet = _snippet(
            f01_source, ["f01_outer_private_after_inner_footer"]
        )
        f01_trailing_snippet = _snippet(
            f01_source, ["f01_trailing_post_footer"]
        )
        self.assertIn("SAFE_BEFORE_F01", f01_before_snippet)
        self.assertIn(f01_public_material, f01_before_snippet)
        self.assertEqual(f01_nested_snippet, "")
        self.assertEqual(f01_after_footer_snippet, "")
        self.assertEqual(f01_trailing_snippet, "")
        for snippet in (
            f01_before_snippet,
            f01_nested_snippet,
            f01_after_footer_snippet,
            f01_trailing_snippet,
        ):
            for sentinel in f01_private_sentinels:
                self.assertNotIn(sentinel, snippet)

        with patch(
            "workplace_memory.list_project_memory_messages",
            return_value=_retrieval_metadata([{
                "conversation_id": "f01-shortened-dash-single-footer",
                "role": "user",
                "content": "deployment architecture " + f01_source,
                "created_at": "2026-12-08T13:30:00+00:00",
            }]),
        ):
            f01_result = search_project_memory("deployment architecture")
        f01_result_rendered = repr(f01_result)
        f01_serialized = json.dumps(f01_result, ensure_ascii=False)
        for sentinel in f01_private_sentinels:
            self.assertNotIn(sentinel, f01_result_rendered)
        self.assertIn("SAFE_BEFORE_F01", f01_result_rendered)
        self.assertIn("SAFE_BEFORE_F01", f01_serialized)
        self.assertIn(f01_public_material, f01_serialized)
        self.assertIn("-----BEGIN PGP PUBLIC KEY BLOCK-----", f01_serialized)
        self.assertIn("-----END PGP PUBLIC KEY BLOCK-----", f01_serialized)
        self.assertIn("[REDACTED_PRIVATE_KEY]", f01_serialized)
        for sentinel in f01_private_sentinels:
            self.assertNotIn(sentinel, f01_serialized)


    def _assert_pgp_fixture_retrieval_boundaries(self, selected):
        for fixture in selected:
            with self.subTest(pgp_fixture=fixture["name"]):
                source = fixture["content"]
                redacted = _redact(source)
                excerpt = _snippet(source, ["adversarial", "architecture"])
                with patch(
                    "workplace_memory.list_project_memory_messages",
                    return_value=_retrieval_metadata([{
                        "conversation_id": "pgp-adversarial-" + fixture["name"],
                        "role": "user",
                        "content": source,
                        "created_at": "2026-12-08T20:00:00+00:00",
                    }]),
                ):
                    result = search_project_memory("adversarial architecture")
                rendered = repr(result)
                serialized = json.dumps(result, ensure_ascii=False)

                self.assertTrue(result["results"], fixture["name"])
                self.assertIn("[REDACTED_PRIVATE_KEY]", redacted)
                self.assertIn("[REDACTED_PRIVATE_KEY]", excerpt + serialized)
                for safe in fixture["retained"]:
                    self.assertIn(safe, redacted)
                for sensitive in fixture["hidden"]:
                    if any(sensitive in safe for safe in fixture["retained"]):
                        continue
                    for boundary, value in (
                        ("_redact", redacted),
                        ("_snippet", excerpt),
                        ("repr", rendered),
                        ("json", serialized),
                    ):
                        self.assertNotIn(
                            sensitive, value,
                            f"{fixture['name']} leaked at {boundary}",
                        )
                    if not any(sensitive in safe for safe in fixture["retained"]):
                        self.assertEqual(
                            _snippet(source, [sensitive.casefold()]), "",
                            f"{fixture['name']} remained searchable at _snippet",
                        )
                if fixture["public_material"]:
                    self.assertIn(fixture["public_material"], redacted)
                    self.assertIn(fixture["public_material"], serialized)
                for safe in fixture["retained"][:5]:
                    self.assertIn(safe, serialized)

    def test_pgp_adversarial_private_key_types_at_all_retrieval_boundaries(self):
        fixtures = [
            item for item in adversarial_pgp_fixtures()
            if item["name"].startswith("type-")
        ]
        self._assert_pgp_fixture_retrieval_boundaries(fixtures)

    def test_pgp_adversarial_delimiter_and_truncated_header_matrix_at_all_boundaries(self):
        fixtures = [
            item for item in adversarial_pgp_fixtures()
            if item["name"].startswith("delimiter-")
        ]
        self._assert_pgp_fixture_retrieval_boundaries(fixtures)

    def test_pgp_adversarial_nested_armor_matrix_at_all_retrieval_boundaries(self):
        fixtures = [
            item for item in adversarial_pgp_fixtures()
            if item["name"].startswith("nested-")
        ]
        self._assert_pgp_fixture_retrieval_boundaries(fixtures)

    def test_pgp_adversarial_end_delimiter_matrix_at_all_retrieval_boundaries(self):
        fixtures = [
            item for item in adversarial_pgp_fixtures()
            if item["name"].startswith("end-")
        ]
        self._assert_pgp_fixture_retrieval_boundaries(fixtures)

    def test_pgp_adversarial_post_footer_boundary_matrix_at_all_retrieval_boundaries(self):
        fixtures = [
            item for item in adversarial_pgp_fixtures()
            if item["name"].startswith("post-footer-")
        ]
        self._assert_pgp_fixture_retrieval_boundaries(fixtures)

    def test_pgp_adversarial_line_ending_and_ordering_matrix_at_all_retrieval_boundaries(self):
        fixtures = [
            item for item in adversarial_pgp_fixtures()
            if item["name"].startswith("ordering-")
        ]
        self._assert_pgp_fixture_retrieval_boundaries(fixtures)


    def test_pgp_markdown_fence_invalid_closers_remain_fenced_and_fail_closed(self):
        fixtures = [
            item for item in adversarial_pgp_fixtures()
            if item["name"].startswith("post-footer-fence-invalid-")
        ]
        self.assertGreaterEqual(len(fixtures), 8)

        for fixture in fixtures:
            with self.subTest(pgp_fixture=fixture["name"]):
                source = fixture["content"]
                spans = _pgp_line_spans(source)
                lines = [source[start:end] for start, end, _ in spans]
                opening_index = next(
                    index for index, line in enumerate(lines)
                    if _PGP_PRIVATE_OPEN_LINE.fullmatch(line) is not None
                )
                fenced_lines = _pgp_markdown_fenced_lines(source, spans)
                begin_lines = _pgp_candidate_lines(
                    _PGP_ANY_BEGIN_CANDIDATE, source, spans
                )
                end_lines = _pgp_candidate_lines(
                    _PGP_ANY_END_CANDIDATE, source, spans
                )
                private_end_indices = [
                    index for index in end_lines
                    if index > opening_index
                    and _PGP_PRIVATE_CLOSE_LINE.fullmatch(lines[index]) is not None
                ]
                self.assertEqual(len(private_end_indices), 1)
                fenced_end_index = private_end_indices[0]
                fence_open_index = next(
                    index for index in range(opening_index + 1, fenced_end_index)
                    if lines[index].endswith("text")
                    and (
                        lines[index].lstrip(" ").startswith(chr(96) * 3)
                        or lines[index].lstrip(" ").startswith("~~~")
                    )
                )
                self.assertTrue(
                    all(
                        index in fenced_lines
                        for index in range(fence_open_index, fenced_end_index + 1)
                    ),
                    "an invalid closer or the PGP END candidate escaped the active fence",
                )
                self.assertIn(
                    fenced_end_index, fenced_lines,
                    "malformed closer candidate cleared the Markdown fence",
                )
                self.assertIsNone(
                    _pgp_parse_independent_armor(
                        source, spans, opening_index, begin_lines,
                        end_lines, fenced_lines,
                    ),
                    "a fenced END candidate was accepted as a PGP footer",
                )

                redacted = _redact(source)
                self.assertIn("[REDACTED_PRIVATE_KEY]", redacted)
                for sentinel in fixture["hidden"]:
                    self.assertNotIn(sentinel, redacted)
                for safe in fixture["retained"]:
                    self.assertIn(safe, redacted)

    def test_pgp_markdown_fence_valid_longer_closers_allow_later_real_footer(self):
        fixtures = [
            item for item in adversarial_pgp_fixtures()
            if item["name"] in {
                "post-footer-fence-closed-valid-longer",
                "post-footer-fence-closed-valid-after-invalid-candidates",
            }
        ]
        self.assertEqual(len(fixtures), 2)

        for fixture in fixtures:
            with self.subTest(pgp_fixture=fixture["name"]):
                source = fixture["content"]
                spans = _pgp_line_spans(source)
                lines = [source[start:end] for start, end, _ in spans]
                opening_index = next(
                    index for index, line in enumerate(lines)
                    if _PGP_PRIVATE_OPEN_LINE.fullmatch(line) is not None
                )
                fenced_lines = _pgp_markdown_fenced_lines(source, spans)
                begin_lines = _pgp_candidate_lines(
                    _PGP_ANY_BEGIN_CANDIDATE, source, spans
                )
                end_lines = _pgp_candidate_lines(
                    _PGP_ANY_END_CANDIDATE, source, spans
                )
                private_end_indices = [
                    index for index in end_lines
                    if index > opening_index
                    and _PGP_PRIVATE_CLOSE_LINE.fullmatch(lines[index]) is not None
                ]
                self.assertEqual(len(private_end_indices), 2)
                self.assertIn(private_end_indices[0], fenced_lines)
                self.assertNotIn(private_end_indices[1], fenced_lines)
                self.assertEqual(
                    _pgp_parse_independent_armor(
                        source, spans, opening_index, begin_lines,
                        end_lines, fenced_lines,
                    ),
                    private_end_indices[1],
                )
                redacted = _redact(source)
                for sentinel in fixture["hidden"]:
                    self.assertNotIn(sentinel, redacted)
                for safe in fixture["retained"]:
                    self.assertIn(safe, redacted)



    def test_pgp_markdown_fence_opening_requires_valid_delimiter_and_indentation(self):
        ticks = chr(96) * 3
        valid = (
            "   " + ticks + "text\n"
            "inside-valid-fence\n"
            "   " + ticks + "\n"
        )
        valid_spans = _pgp_line_spans(valid)
        self.assertEqual(
            _pgp_markdown_fenced_lines(valid, valid_spans),
            {0, 1, 2},
        )

        invalid_openers = (
            "    " + ticks + "text\ninside-indented-code\n" + ticks + "\n",
            ticks + "text" + chr(96) + "invalid-info\ninside-invalid-opener\n" + ticks + "\n",
            "\t" + ticks + "text\ninside-tab-indented-code\n" + ticks + "\n",
        )
        for source in invalid_openers:
            with self.subTest(source=source):
                spans = _pgp_line_spans(source)
                fenced = _pgp_markdown_fenced_lines(source, spans)
                self.assertNotIn(0, fenced)


    def test_pgp_markdown_indented_code_end_candidates_fail_closed_at_all_boundaries(self):
        fixtures = [
            item for item in adversarial_pgp_fixtures()
            if item["name"].startswith("post-footer-indented-code-")
        ]
        self.assertGreaterEqual(len(fixtures), 6)

        for fixture in fixtures:
            with self.subTest(pgp_fixture=fixture["name"]):
                source = fixture["content"]
                spans = _pgp_line_spans(source)
                lines = [source[start:end] for start, end, _ in spans]
                fenced_lines = _pgp_markdown_fenced_lines(source, spans)
                indented_lines = _pgp_markdown_indented_code_lines(
                    source, spans, fenced_lines
                )
                markdown_code_lines = fenced_lines | indented_lines
                opening_index = next(
                    index for index, line in enumerate(lines)
                    if _PGP_PRIVATE_OPEN_LINE.fullmatch(line) is not None
                )
                end_lines = _pgp_candidate_lines(
                    _PGP_ANY_END_CANDIDATE, source, spans
                )
                private_footer_indices = [
                    index for index in end_lines
                    if index > opening_index
                    and _PGP_PRIVATE_CLOSE_LINE.fullmatch(lines[index]) is not None
                ]
                self.assertTrue(private_footer_indices)
                for footer_index in private_footer_indices:
                    self.assertIn(
                        footer_index, indented_lines,
                        "four-column PGP END candidate was not classified as indented code",
                    )
                begin_lines = _pgp_candidate_lines(
                    _PGP_ANY_BEGIN_CANDIDATE, source, spans
                )
                self.assertIsNone(
                    _pgp_parse_independent_armor(
                        source, spans, opening_index, begin_lines, end_lines,
                        markdown_code_lines,
                    ),
                    "an indented-code PGP END candidate was accepted as a footer",
                )

                redacted = _redact(source)
                self.assertIn("[REDACTED_PRIVATE_KEY]", redacted)
                for sensitive in fixture["hidden"]:
                    self.assertNotIn(sensitive, redacted)
                for safe in fixture["retained"]:
                    self.assertIn(safe, redacted)
                self.assertIn(fixture["baseline_public_material"], redacted)
                self.assertIn("-----BEGIN PGP PUBLIC KEY BLOCK-----", redacted)
                self.assertIn("-----END PGP PUBLIC KEY BLOCK-----", redacted)

    def test_pgp_markdown_indented_classifier_respects_commonmark_boundaries(self):
        heading_source = (
            "# A heading\n"
            "    indented code after heading\n"
            "    another code line\n"
            "ordinary paragraph\n"
            "    paragraph continuation, not code\n"
        )
        spans = _pgp_line_spans(heading_source)
        self.assertEqual(
            _pgp_markdown_indented_code_lines(
                heading_source, spans, _pgp_markdown_fenced_lines(heading_source, spans)
            ),
            {1, 2},
        )

        blank_chunk_source = (
            "paragraph\n\n"
            "    first chunk\n"
            "\n"
            "      second chunk\n"
            "\n"
            "following paragraph\n"
        )
        spans = _pgp_line_spans(blank_chunk_source)
        code_lines = _pgp_markdown_indented_code_lines(
            blank_chunk_source, spans, _pgp_markdown_fenced_lines(blank_chunk_source, spans)
        )
        self.assertEqual(code_lines, {2, 3, 4})

    def test_pgp_markdown_list_item_first_indented_code_blocks_use_marker_relative_indent(self):
        samples = (
            (
                "bullet",
                "-     first block is indented code\n"
                "      -----END PGP PRIVATE KEY BLOCK-----\n"
                "      PRIVATE_AFTER_BULLET_LIST_CODE_SENTINEL\n",
                0,
                1,
            ),
            (
                "ordered",
                "10.     first ordered block is code\n"
                "        -----END PGP PRIVATE KEY BLOCK-----\n"
                "        PRIVATE_AFTER_ORDERED_LIST_CODE_SENTINEL\n",
                0,
                1,
            ),
            (
                "nested-list",
                "- parent list item\n"
                "  -     first nested-list block is code\n"
                "        -----END PGP PRIVATE KEY BLOCK-----\n"
                "        PRIVATE_AFTER_NESTED_LIST_CODE_SENTINEL\n",
                1,
                2,
            ),
            (
                "tab-padding-and-continuation",
                "-\t    first tab-padded list block is code\n"
                "\t  -----END PGP PRIVATE KEY BLOCK-----\n"
                "\t  PRIVATE_AFTER_TAB_LIST_CODE_SENTINEL\n",
                0,
                1,
            ),
            (
                "extra-marker-padding",
                "-      extra marker padding remains code content\n"
                "      -----END PGP PRIVATE KEY BLOCK-----\n"
                "      PRIVATE_AFTER_EXTRA_PADDING_SENTINEL\n",
                0,
                1,
            ),
            (
                "deeply-nested-list",
                "- outer list item\n"
                "    - middle nested list item\n"
                "      -     first deeply nested block is code\n"
                "            -----END PGP PRIVATE KEY BLOCK-----\n"
                "            PRIVATE_AFTER_DEEPLY_NESTED_LIST_CODE_SENTINEL\n",
                2,
                3,
            ),
        )
        for name, source, opener_index, footer_index in samples:
            with self.subTest(list_case=name):
                spans = _pgp_line_spans(source)
                lines = [source[start:end] for start, end, _ in spans]
                code_lines = _pgp_markdown_indented_code_lines(
                    source, spans, _pgp_markdown_fenced_lines(source, spans)
                )
                self.assertIn(opener_index, code_lines)
                self.assertIn(footer_index, code_lines)
                self.assertIn(footer_index + 1, code_lines)
                end_candidates = _pgp_candidate_lines(
                    _PGP_ANY_END_CANDIDATE, source, spans
                )
                self.assertIn(footer_index, end_candidates)
                expected_footer = {
                    "ordered": "        -----END PGP PRIVATE KEY BLOCK-----",
                    "nested-list": "        -----END PGP PRIVATE KEY BLOCK-----",
                    "deeply-nested-list": "            -----END PGP PRIVATE KEY BLOCK-----",
                    "tab-padding-and-continuation": "\t  -----END PGP PRIVATE KEY BLOCK-----",
                    "bullet": "      -----END PGP PRIVATE KEY BLOCK-----",
                    "extra-marker-padding": "      -----END PGP PRIVATE KEY BLOCK-----",
                }[name]
                self.assertEqual(lines[footer_index], expected_footer)

    def test_pgp_indentation_inside_open_paragraph_is_not_indented_code(self):
        source = (
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            "PRIVATE_INDENTED_PARAGRAPH_BEFORE_SENTINEL\n"
            "    -----END PGP PRIVATE KEY BLOCK-----\n"
            "SAFE_AFTER_INDENTED_PARAGRAPH_FOOTER\n"
        )
        spans = _pgp_line_spans(source)
        fenced = _pgp_markdown_fenced_lines(source, spans)
        indented = _pgp_markdown_indented_code_lines(source, spans, fenced)
        lines = [source[start:end] for start, end, _ in spans]
        footer_index = next(
            index for index, line in enumerate(lines)
            if _PGP_PRIVATE_CLOSE_LINE.fullmatch(line) is not None
        )
        self.assertNotIn(footer_index, indented)
        redacted = _redact(source)
        self.assertNotIn("PRIVATE_INDENTED_PARAGRAPH_BEFORE_SENTINEL", redacted)
        self.assertIn("SAFE_AFTER_INDENTED_PARAGRAPH_FOOTER", redacted)

        public_source = (
            "-----BEGIN PGP PUBLIC KEY BLOCK-----\n"
            "PUBLIC_INDENTED_PARAGRAPH_MATERIAL_PRESERVE_SENTINEL\n"
            "    -----END PGP PUBLIC KEY BLOCK-----\n"
            "SAFE_AFTER_PUBLIC_INDENTED_PARAGRAPH_FOOTER\n"
        )
        public_spans = _pgp_line_spans(public_source)
        public_fenced = _pgp_markdown_fenced_lines(public_source, public_spans)
        public_indented = _pgp_markdown_indented_code_lines(
            public_source, public_spans, public_fenced
        )
        self.assertEqual(public_indented, set())
        self.assertEqual(_redact(public_source), public_source)




    def test_pgp_markdown_classification_matches_independent_commonmark_parser(self):
        # The production parser and this independent reference parser must
        # agree on the physical source lines occupied by every code block.
        cases = [
            (
                "H-02 ordered sibling after first-block indented code",
                "1.     first code block\n"
                "       first continuation\n"
                "2.     sibling first code block\n"
                "       sibling continuation\n",
            ),
            (
                "H-03 nested heading followed by indented code",
                "- parent\n"
                "  - child\n"
                "    # nested heading\n"
                "        nested code\n",
            ),
            (
                "root heading followed by indented code and paragraph continuation",
                "# root heading\n"
                "    root code\n"
                "ordinary paragraph\n"
                "    continuation, not code\n",
            ),
            (
                "nested list and heading inside blockquote",
                "> - parent\n"
                ">   - child\n"
                ">     ### nested heading\n"
                ">         nested code\n",
            ),
            (
                "blockquote inside list with heading and code",
                "- parent\n"
                "  > ## nested quote heading\n"
                "  >     quote code\n",
            ),
            (
                "nested blockquotes and ordered list",
                "> > 10.     nested ordered code\n"
                "> >          nested continuation\n",
            ),
            (
                "thematic break followed by indented code",
                "paragraph before break\n\n"
                "---\n\n"
                "    code after thematic break\n",
            ),
            (
                "fences and invalid apparent closer",
                "~~~text\n"
                "inside fence\n"
                "~~~not-a-closer\n"
                "still inside fence\n"
                "~~~~~\n"
                "    indented code after fence\n",
            ),
            (
                "blank-line-separated indented blocks",
                "paragraph\n\n"
                "    first code chunk\n\n"
                "      second code chunk\n\n"
                "following paragraph\n",
            ),
            (
                "tab expansion and mixed indentation",
                "-\t    first tab-padded block\n"
                "\t  tab continuation\n"
                "\n"
                "  10.  nested ordered item\n"
                "          nested code\n",
            ),
            (
                "CRLF source mapping",
                "## heading\r\n"
                "    CRLF code\r\n"
                "paragraph\r\n"
                "    CRLF paragraph continuation\r\n",
            ),
            (
                "bare CR source mapping",
                "> heading\r"
                ">     bare CR code\r",
            ),
            (
                "invalid ten-digit ordered marker",
                "1234567890. not a list item\n"
                "    ordinary paragraph continuation\n",
            ),
            (
                "setext heading followed by code",
                "setext heading\n"
                "--------------\n"
                "    code after setext heading\n",
            ),
            (
                "HTML block is not indented or fenced code",
                "<div>\n"
                "    HTML content\n"
                "</div>\n",
            ),
        ]

        # Deterministic bounded combinations of marker kinds, widths,
        # numbers, delimiters, and loose/tight sibling transitions.
        ordered_pairs = (
            ("-", "-"),
            ("+", "+"),
            ("*", "*"),
            ("1.", "9."),
            ("10.", "2."),
            ("123456789.", "1."),
            ("0)", "8)"),
            ("1.", "2)"),
        )
        for case_index, (first_marker, second_marker) in enumerate(ordered_pairs):
            first_indent = " " * (len(first_marker) + 5)
            second_indent = " " * (len(second_marker) + 5)
            separator = "\n\n" if case_index % 2 else "\n"
            cases.append((
                "generated marker transition " + str(case_index),
                first_marker + "     FIRST_CODE_SENTINEL\n"
                + first_indent + "FIRST_CONTINUATION_SENTINEL" + separator
                + second_marker + "     SECOND_CODE_SENTINEL\n"
                + second_indent + "SECOND_CONTINUATION_SENTINEL\n",
            ))

        # Ordered marker padding and continuation tabs are evaluated at
        # physical tab stops, including when the list is nested in a quote.
        cases.extend([
            (
                "mixed tab and space list padding",
                "10.\t    first code\n"
                "\t\t        continuation\n",
            ),
            (
                "blockquote list nested with a different ordered marker",
                "> 1.     first code\n"
                ">        continuation\n"
                "> 7.     sibling code\n"
                ">        sibling continuation\n",
            ),
            (
                "list in blockquote and nested blockquote in list",
                "> - parent\n"
                ">   > 2)     nested code\n"
                ">   >        nested continuation\n",
            ),
        ])

        # Every generated PGP fixture is also compared against the
        # independent parser, not just the standalone grammar samples.
        cases.extend(
            (fixture["name"], fixture["content"])
            for fixture in adversarial_pgp_fixtures()
            if fixture["name"].startswith("markdown-generated-container-")
        )

        crlf_source = next(
            source for name, source in cases if name == "CRLF source mapping"
        )
        bare_cr_source = next(
            source for name, source in cases if name == "bare CR source mapping"
        )
        self.assertIn("\r\n", crlf_source)
        self.assertNotIn("\\r", crlf_source)
        self.assertIn("\r", bare_cr_source)
        self.assertNotIn("\n", bare_cr_source)
        self.assertNotIn("\\r", bare_cr_source)

        for name, source in cases:
            with self.subTest(commonmark_case=name):
                spans = _pgp_line_spans(source)
                fenced = _pgp_markdown_fenced_lines(source, spans)
                indented = _pgp_markdown_indented_code_lines(
                    source, spans, fenced
                )
                source_lines = source.splitlines()
                actual = {
                    line_index
                    for line_index in (fenced | indented)
                    if (
                        line_index < len(source_lines)
                        and source_lines[line_index].strip(" \\t")
                    )
                }

                expected = set()
                document = CommonMarkParser().parse(source)
                for node, entering in document.walker():
                    if (
                        entering
                        and node.t == "code_block"
                        and node.sourcepos is not None
                    ):
                        first_line = node.sourcepos[0][0]
                        last_line = node.sourcepos[1][0]
                        # The legacy reference AST includes trailing blank
                        # separators in some code-block source ranges, while
                        # markdown-it-py excludes them. They contain no
                        # delimiter candidate, so compare substantive lines.
                        expected.update(
                            line_index
                            for line_index in range(first_line - 1, last_line)
                            if (
                                line_index < len(source_lines)
                                and source_lines[line_index].strip(" \\t")
                            )
                        )

                self.assertEqual(
                    actual,
                    expected,
                    "Markdown source-line map differs from independent "
                    f"CommonMark interpretation for {name}: {source!r}",
                )

    def test_pgp_markdown_h02_h03_h04_and_generated_container_cases_fail_closed(self):
        required = {
            "markdown-h02-ordered-list-sibling-transition",
            "markdown-h03-nested-heading-followed-by-code",
        }
        selected = [
            fixture for fixture in adversarial_pgp_fixtures()
            if fixture["name"] in required
            or fixture["name"].startswith("markdown-generated-container-")
        ]
        self.assertTrue(required.issubset({fixture["name"] for fixture in selected}))
        self.assertGreater(len(selected), len(required))

        for fixture in selected:
            source = fixture["content"]
            spans = _pgp_line_spans(source)
            fenced = _pgp_markdown_fenced_lines(source, spans)
            indented = _pgp_markdown_indented_code_lines(
                source, spans, fenced
            )
            lines = [source[start:end] for start, end, _ in spans]
            footer_index = next(
                index for index, line in enumerate(lines)
                if line.strip(" \t") == "-----END PGP PRIVATE KEY BLOCK-----"
            )
            self.assertIn(footer_index, indented, fixture["name"])

        self._assert_pgp_fixture_retrieval_boundaries(selected)


        # H-04: inline code spans and raw HTML preformatted content must not
        # allow an embedded PGP END to terminate the enclosing private block.
        h04_fixtures = [
            fixture for fixture in adversarial_pgp_fixtures()
            if fixture["name"].startswith("h04-")
        ]
        self.assertGreaterEqual(len(h04_fixtures), 15)
        closed_fixtures = [
            fixture for fixture in h04_fixtures
            if not fixture["name"].startswith("h04-unclosed-")
        ]
        for fixture in closed_fixtures:
            with self.subTest(h04_fixture=fixture["name"]):
                source = fixture["content"]
                spans = _pgp_line_spans(source)
                lines = [source[start:end] for start, end, _ in spans]
                fenced, indented, additional = _pgp_markdown_code_line_sets(
                    source, spans
                )
                markdown_code = fenced | indented | additional
                opening_index = next(
                    index for index, line in enumerate(lines)
                    if _PGP_PRIVATE_OPEN_LINE.fullmatch(line) is not None
                )
                end_lines = _pgp_candidate_lines(
                    _PGP_ANY_END_CANDIDATE, source, spans
                )
                private_ends = [
                    index for index in end_lines
                    if index > opening_index
                    and _PGP_PRIVATE_CLOSE_LINE.fullmatch(lines[index]) is not None
                ]
                code_ends = [
                    index for index in private_ends if index in markdown_code
                ]
                trusted_ends = [
                    index for index in private_ends if index not in markdown_code
                ]
                self.assertGreaterEqual(len(code_ends), 1, fixture["name"])
                self.assertEqual(len(trusted_ends), 1, fixture["name"])
                begin_lines = _pgp_candidate_lines(
                    _PGP_ANY_BEGIN_CANDIDATE, source, spans
                )
                self.assertEqual(
                    _pgp_parse_independent_armor(
                        source, spans, opening_index, begin_lines, end_lines,
                        markdown_code,
                    ),
                    trusted_ends[0],
                    f"{fixture['name']} accepted a code-contained false footer",
                )
                direct = _redact_pgp_private_key_armor(source)
                rendered = _redact(source)
                for sentinel in fixture["hidden"]:
                    self.assertNotIn(sentinel, direct)
                    self.assertNotIn(sentinel, rendered)
                for safe in fixture["retained"]:
                    self.assertIn(safe, direct)
                    self.assertIn(safe, rendered)

        unclosed_fixtures = [
            fixture for fixture in h04_fixtures
            if fixture["name"].startswith("h04-unclosed-")
        ]
        self.assertGreaterEqual(len(unclosed_fixtures), 6)
        for fixture in unclosed_fixtures:
            source = fixture["content"]
            spans = _pgp_line_spans(source)
            lines = [source[start:end] for start, end, _ in spans]
            fenced, indented, additional = _pgp_markdown_code_line_sets(
                source, spans
            )
            markdown_code = fenced | indented | additional
            opening_index = next(
                index for index, line in enumerate(lines)
                if _PGP_PRIVATE_OPEN_LINE.fullmatch(line) is not None
            )
            end_lines = _pgp_candidate_lines(
                _PGP_ANY_END_CANDIDATE, source, spans
            )
            for index in end_lines:
                if index > opening_index:
                    self.assertIn(index, markdown_code, fixture["name"])
            rendered = _redact_pgp_private_key_armor(source)
            self.assertTrue(rendered.endswith("[REDACTED_PRIVATE_KEY]"))
            for sentinel in fixture["hidden"]:
                self.assertNotIn(sentinel, rendered)
            for safe in fixture["retained"][:3]:
                self.assertIn(safe, rendered)

        self._assert_pgp_fixture_retrieval_boundaries(h04_fixtures)

        # Parser exceptions and unavailable source maps remain fail-closed.
        parser_failure_source = closed_fixtures[0]["content"]
        with patch(
            "markdown_it.MarkdownIt.parse",
            side_effect=RuntimeError("injected CommonMark parser failure"),
        ):
            parser_failure_result = _redact_pgp_private_key_armor(
                parser_failure_source
            )
        self.assertTrue(
            parser_failure_result.endswith("[REDACTED_PRIVATE_KEY]")
        )
        self.assertIn(
            closed_fixtures[0]["baseline_public_material"],
            parser_failure_result,
        )
        for sentinel in closed_fixtures[0]["hidden"]:
            self.assertNotIn(sentinel, parser_failure_result)



    def test_pgp_markdown_missing_and_malformed_block_maps_fail_closed(self):
        source = (
            "safe parser-map fixture context\n"
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n"
            "R2_PRIVATE_MATERIAL_BEFORE_FALSE_FOOTER_SENTINEL\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            "R2_PRIVATE_MATERIAL_AFTER_FALSE_FOOTER_SENTINEL\n"
            "-----END PGP PRIVATE KEY BLOCK-----\n"
            "R2_SAFE_CONTENT_AFTER_ONLY_TEXTUAL_FOOTER_SENTINEL\n"
        )
        spans = _pgp_line_spans(source)
        all_lines = set(range(len(spans)))
        malformed_maps = (
            None,
            (),
            (0,),
            (0, 0),
            (2, 1),
            (-1, 2),
            (0, len(spans) + 1),
            ("0", 2),
            (0, 1.5),
            {"start": 0, "end": 2},
            "0,2",
        )

        for token_type in ("fence", "code_block"):
            for source_map in malformed_maps:
                with self.subTest(token_type=token_type, source_map=source_map):
                    fake_token = SimpleNamespace(
                        type=token_type,
                        map=source_map,
                        children=None,
                    )
                    with patch(
                        "markdown_it.MarkdownIt.parse",
                        return_value=_retrieval_metadata([fake_token]),
                    ):
                        classifications = _pgp_markdown_code_line_sets(
                            source, spans
                        )
                        self.assertEqual(
                            classifications,
                            (all_lines, all_lines, all_lines),
                        )
                        rendered = _redact_pgp_private_key_armor(source)

                    self.assertTrue(
                        rendered.endswith("[REDACTED_PRIVATE_KEY]")
                    )
                    self.assertNotIn(
                        "R2_PRIVATE_MATERIAL_BEFORE_FALSE_FOOTER_SENTINEL",
                        rendered,
                    )
                    self.assertNotIn(
                        "R2_PRIVATE_MATERIAL_AFTER_FALSE_FOOTER_SENTINEL",
                        rendered,
                    )
                    self.assertNotIn(
                        "R2_SAFE_CONTENT_AFTER_ONLY_TEXTUAL_FOOTER_SENTINEL",
                        rendered,
                    )
                    self.assertIn("safe parser-map fixture context", rendered)



if __name__ == "__main__":
    unittest.main()

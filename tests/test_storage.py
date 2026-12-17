import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import storage


class ConversationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = patch.object(storage, "DB_PATH", Path(directory.name) / "test.db")
        database.start()
        self.addCleanup(database.stop)
        storage.init_db()

    def test_saved_conversation_retains_title_and_message_order(self):
        conversation = storage.create_conversation()
        storage.save_message(conversation, "user", "First question")
        storage.save_message(conversation, "assistant", "First answer")
        storage.save_message(conversation, "user", "Follow-up")

        result = storage.get_conversation(conversation)
        self.assertEqual(result["title"], "First question")
        self.assertEqual(
            [(m["role"], m["content"]) for m in result["messages"]],
            [("user", "First question"), ("assistant", "First answer"), ("user", "Follow-up")],
        )
        self.assertEqual([c["id"] for c in storage.list_conversations()], [conversation])

    def test_version_two_database_runs_compact_title_migration(self):
        text = "A long opening question " * 8 + "\n最後の質問"
        compact = " ".join(text.split()).split(".")[0]
        if len(compact) > 60:
            compact = compact[:57].rstrip() + "…"

        conversation = storage.create_conversation()
        storage.save_message(
            conversation, "user", text, project_key="frisbee"
        )
        with storage.connect() as db:
            db.execute(
                "UPDATE conversations SET title = ? WHERE id = ?",
                (" ".join(text.split())[:45], conversation),
            )
            db.execute("PRAGMA user_version = 2")

        storage.init_db()

        stored = storage.get_conversation(conversation)
        internal = storage.get_conversation(
            conversation, include_project_metadata=True
        )
        self.assertEqual(stored["title"], compact)
        self.assertEqual(internal["messages"][0]["project_key"], "frisbee")
        with storage.connect() as db:
            self.assertEqual(
                db.execute("PRAGMA user_version").fetchone()[0], 3
            )

    def test_legacy_project_key_migrates_to_frisbee(self):
        conversation = storage.create_conversation()
        storage.save_message(
            conversation, "user", "Legacy project-scoped message.",
            project_key="frisbee",
        )
        storage.save_message(
            conversation, "assistant", "Unassociated historical message."
        )

        with storage.connect() as db:
            db.execute(
                "UPDATE messages SET project_key = ? WHERE conversation_id = ? AND role = 'user'",
                ("my-ai-agent", conversation),
            )

        storage.init_db()
        internal = storage.get_conversation(
            conversation, include_project_metadata=True
        )
        self.assertEqual(
            [message["project_key"] for message in internal["messages"]],
            ["frisbee", None],
        )

    def test_legacy_opening_prompts_migrate_to_concise_titles(self):
        text = "A long opening question " * 8 + "\n最後の質問"
        compact = " ".join(text.split()).split(".")[0]
        if len(compact) > 60:
            compact = compact[:57].rstrip() + "…"
        legacy = storage.create_conversation()
        custom = storage.create_conversation()
        for cid in (legacy, custom):
            storage.save_message(cid, "user", text)
        with storage.connect() as db:
            db.execute("UPDATE conversations SET title = ? WHERE id = ?", (" ".join(text.split())[:45], legacy))
            db.execute("UPDATE conversations SET title = ? WHERE id = ?", ("x" * 45, custom))
            db.execute("PRAGMA user_version = 0")
        storage.init_db()
        storage.init_db()
        self.assertEqual(storage.get_conversation(legacy)["title"], compact)
        self.assertEqual(storage.get_conversation(custom)["title"], "x" * 45)

    def test_model_summary_updates_conversation_title(self):
        conversation = storage.create_conversation()
        storage.save_message(conversation, "user", "Help me plan a study routine.",
                             title="Create a study routine")
        storage.save_message(conversation, "assistant", "Here is a weekly plan.")
        storage.save_message(conversation, "user", "Add exam preparation too.",
                             title="Plan study and exam preparation")
        self.assertEqual(
            storage.get_conversation(conversation)["title"],
            "Plan study and exam preparation",
        )

    def test_list_history_removes_only_empty_refresh_placeholders(self):
        empty = storage.create_conversation()
        real = storage.create_conversation()
        storage.save_message(real, "user", "Keep this conversation")
        self.assertEqual(
            [item["id"] for item in storage.list_conversations()],
            [real],
        )
        self.assertIsNone(storage.get_conversation(empty))

    def test_document_attachment_persists_privately_across_conversation_reads(self):
        conversation = storage.create_conversation()
        document = {
            "path": "essays/draft.txt",
            "content": "Original essay text.",
        }
        storage.save_message(
            conversation, "user", "Correct my essay.", document=document
        )

        public_result = storage.get_conversation(conversation)
        self.assertNotIn("document", public_result["messages"][0])

        execution_result = storage.get_conversation(
            conversation, include_documents=True
        )
        self.assertEqual(execution_result["messages"][0]["document"], document)

    def test_unknown_conversation(self):
        self.assertIsNone(storage.get_conversation("missing"))

    def test_usage_distinguishes_reference_api_and_unknown_limits(self):
        storage.record_provider_request("gemini", "gemini-3.5-flash-lite", input_tokens=10)
        storage.record_usage("gemini", "unlisted-model", tokens_used=10)
        storage.record_usage("groq", "openai/gpt-oss-120b", requests_limit=1000, tokens_limit=8000)
        rows = {item["model"]: item for item in storage.get_daily_usage()}
        self.assertEqual(rows["gemini-3.5-flash-lite"]["quota_sources"]["rpd"], "Free-plan reference")
        self.assertEqual(rows["unlisted-model"]["quota_sources"]["rpd"], "Limit unknown")
        groq = rows["openai/gpt-oss-120b"]["quota_sources"]
        self.assertEqual(groq["rpd"], "Provider API")
        self.assertEqual(groq["tpd"], "Free-plan reference")

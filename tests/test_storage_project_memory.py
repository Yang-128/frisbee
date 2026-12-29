import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import storage
import workplace_memory


class StorageProjectMemoryTests(unittest.TestCase):
    def test_message_project_association_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "memory.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id,
                    "user",
                    "Project-scoped content",
                    project_key="frisbee",
                )
                stored = storage.get_conversation(conversation_id, include_project_metadata=True)
        self.assertEqual(stored["messages"][0]["project_key"], "frisbee")

    def test_unassociated_message_defaults_to_no_project(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "memory.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(conversation_id, "user", "Personal content")
                stored = storage.get_conversation(conversation_id, include_project_metadata=True)
        self.assertIsNone(stored["messages"][0]["project_key"])


    def test_migration_adds_project_key_without_losing_existing_message_data(self):
        import json
        import sqlite3

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "legacy.sqlite3"
            connection = sqlite3.connect(database)
            connection.executescript("""
                CREATE TABLE conversations (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    images TEXT NOT NULL DEFAULT '[]',
                    document TEXT NOT NULL DEFAULT 'null'
                );
                PRAGMA user_version = 1;
            """)
            connection.execute(
                "INSERT INTO conversations VALUES (?, ?, ?, ?)",
                ("legacy-conversation", "Existing project notes", "created", "updated"),
            )
            images = ["data:image/png;base64,AA=="]
            document = {"path": "notes.txt", "content": "Existing document body"}
            connection.execute(
                "INSERT INTO messages (conversation_id, role, content, created_at, images, document) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("legacy-conversation", "user", "Existing message", "created",
                 json.dumps(images), json.dumps(document)),
            )
            connection.commit()
            connection.close()

            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                existing = storage.get_conversation("legacy-conversation", include_documents=True, include_project_metadata=True)

        self.assertEqual(existing["messages"][0]["content"], "Existing message")
        self.assertEqual(existing["messages"][0]["images"], images)
        self.assertEqual(existing["messages"][0]["document"], document)
        self.assertIsNone(existing["messages"][0]["project_key"])

    def test_project_metadata_is_not_exposed_by_default_conversation_projection(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "memory.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", "Scoped content",
                    project_key="frisbee",
                )
                ordinary = storage.get_conversation(conversation_id)
                internal = storage.get_conversation(
                    conversation_id, include_project_metadata=True
                )
                ids_only = storage.list_conversations(include_metadata=False)
        self.assertNotIn("project_key", ordinary["messages"][0])
        self.assertNotIn("created_at", ordinary["messages"][0])
        self.assertEqual(internal["messages"][0]["project_key"], "frisbee")
        self.assertIn("created_at", internal["messages"][0])
        self.assertNotIn("title", internal)
        self.assertNotIn("updated_at", internal)
        self.assertEqual(ids_only, [{"id": conversation_id}])

    def test_project_conversation_loads_only_project_messages(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "memory.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", "PERSONAL_BODY_SENTINEL",
                    images=["PERSONAL_IMAGE_SENTINEL"],
                    document={"path": "personal.txt", "content": "PERSONAL_DOCUMENT_SENTINEL"},
                )
                storage.save_message(
                    conversation_id, "user", "Project-associated prompt",
                    images=["PROJECT_IMAGE_SENTINEL"],
                    document={"path": "project.txt", "content": "PROJECT_DOCUMENT_SENTINEL"},
                    project_key="frisbee",
                )
                scoped = storage.get_project_conversation(
                    conversation_id, "frisbee", include_documents=True
                )
        self.assertEqual(len(scoped["messages"]), 1)
        self.assertEqual(scoped["messages"][0]["content"], "Project-associated prompt")
        self.assertEqual(scoped["messages"][0]["images"], ["PROJECT_IMAGE_SENTINEL"])
        self.assertEqual(scoped["messages"][0]["document"]["content"], "PROJECT_DOCUMENT_SENTINEL")
        self.assertNotIn("PERSONAL_BODY_SENTINEL", str(scoped))
        self.assertNotIn("PERSONAL_IMAGE_SENTINEL", str(scoped))
        self.assertNotIn("PERSONAL_DOCUMENT_SENTINEL", str(scoped))

    def test_unscoped_chat_loader_rejects_mixed_scope_before_loading_attachments(self):
        from storage import ProjectScopeRequiredError

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(storage, "DB_PATH", Path(directory) / "mixed-chat.sqlite3"):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", "PERSONAL_CHAT_SENTINEL",
                    images=["PERSONAL_IMAGE_SENTINEL"],
                    document={"path": "personal.txt", "content": "PERSONAL_DOCUMENT_SENTINEL"},
                )
                storage.save_message(
                    conversation_id, "user", "PROJECT_CHAT_SENTINEL",
                    images=["PROJECT_IMAGE_SENTINEL"],
                    document={"path": "project.txt", "content": "PROJECT_DOCUMENT_SENTINEL"},
                    project_key="frisbee",
                )
                with self.assertRaises(ProjectScopeRequiredError):
                    storage.get_chat_conversation(conversation_id, include_documents=True)

    def test_project_chat_loader_excludes_personal_text_images_and_documents(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(storage, "DB_PATH", Path(directory) / "scoped-chat.sqlite3"):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", "PERSONAL_CHAT_BODY_SENTINEL",
                    images=["PERSONAL_CHAT_IMAGE_SENTINEL"],
                    document={"path": "personal.txt", "content": "PERSONAL_CHAT_DOCUMENT_SENTINEL"},
                )
                storage.save_message(
                    conversation_id, "user", "PROJECT_CHAT_BODY_SENTINEL",
                    images=["PROJECT_CHAT_IMAGE_SENTINEL"],
                    document={"path": "project.txt", "content": "PROJECT_CHAT_DOCUMENT_SENTINEL"},
                    project_key="frisbee",
                )
                scoped = storage.get_chat_conversation(
                    conversation_id, project_key="frisbee", include_documents=True
                )
        rendered = repr(scoped)
        self.assertIn("PROJECT_CHAT_BODY_SENTINEL", rendered)
        self.assertIn("PROJECT_CHAT_IMAGE_SENTINEL", rendered)
        self.assertIn("PROJECT_CHAT_DOCUMENT_SENTINEL", rendered)
        self.assertNotIn("PERSONAL_CHAT_BODY_SENTINEL", rendered)
        self.assertNotIn("PERSONAL_CHAT_IMAGE_SENTINEL", rendered)
        self.assertNotIn("PERSONAL_CHAT_DOCUMENT_SENTINEL", rendered)

    def test_unscoped_retry_rejects_mixed_conversation_even_for_personal_target(self):
        from storage import ProjectScopeRequiredError

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(storage, "DB_PATH", Path(directory) / "mixed-retry.sqlite3"):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(conversation_id, "user", "PERSONAL_OLD")
                storage.save_message(
                    conversation_id, "user", "PROJECT_MIDDLE", project_key="frisbee"
                )
                storage.save_message(conversation_id, "user", "PERSONAL_LATEST")
                latest = storage.get_latest_user_message(conversation_id)
                self.assertIsNone(latest["project_key"])
                with self.assertRaises(ProjectScopeRequiredError):
                    storage.get_conversation_for_retry(
                        conversation_id, latest["id"], project_key=None
                    )

    def test_retry_reservation_rechecks_unscoped_project_associations(self):
        from storage import ProjectScopeRequiredError

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(storage, "DB_PATH", Path(directory) / "retry-scope-race.sqlite3"):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(conversation_id, "user", "PERSONAL_LATEST")
                target = storage.get_latest_user_message(conversation_id)
                snapshot = storage.get_conversation_for_retry(
                    conversation_id, target["id"], project_key=None
                )
                storage.save_message(
                    conversation_id, "user", "PROJECT_INSERTED_AFTER_READ",
                    project_key="frisbee",
                )
                with self.assertRaises(ProjectScopeRequiredError):
                    storage.reserve_retry_snapshot(
                        conversation_id, target["id"], project_key=None,
                        expected_conversation=snapshot,
                    )

    def test_project_scoped_retry_excludes_personal_messages_and_attachments(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(storage, "DB_PATH", Path(directory) / "project-retry.sqlite3"):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", "PERSONAL_RETRY_SENTINEL",
                    images=["PERSONAL_RETRY_IMAGE"],
                    document={"path": "personal.txt", "content": "PERSONAL_RETRY_DOCUMENT"},
                )
                storage.save_message(
                    conversation_id, "user", "PROJECT_RETRY_SENTINEL",
                    images=["PROJECT_RETRY_IMAGE"],
                    document={"path": "project.txt", "content": "PROJECT_RETRY_DOCUMENT"},
                    project_key="frisbee",
                )
                target = storage.get_latest_user_message(conversation_id)
                transcript = storage.get_conversation_for_retry(
                    conversation_id, target["id"], project_key="frisbee"
                )
        rendered = repr(transcript)
        self.assertIn("PROJECT_RETRY_SENTINEL", rendered)
        self.assertIn("PROJECT_RETRY_IMAGE", rendered)
        self.assertIn("PROJECT_RETRY_DOCUMENT", rendered)
        self.assertNotIn("PERSONAL_RETRY_SENTINEL", rendered)
        self.assertNotIn("PERSONAL_RETRY_IMAGE", rendered)
        self.assertNotIn("PERSONAL_RETRY_DOCUMENT", rendered)

    def test_retry_rejects_unrecognized_persisted_project_key(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(storage, "DB_PATH", Path(directory) / "unknown-retry-scope.sqlite3"):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", "UNRECOGNIZED_SCOPE_SENTINEL",
                    project_key="frisbee",
                )
                with storage.connect() as db:
                    db.execute(
                        "UPDATE messages SET project_key = ? WHERE conversation_id = ?",
                        ("another-project", conversation_id),
                    )
                target = storage.get_latest_user_message(conversation_id)
                self.assertEqual(target["content"], "UNRECOGNIZED_SCOPE_SENTINEL")
                self.assertEqual(target["project_key"], "another-project")
                with self.assertRaises(ValueError):
                    storage.get_conversation_for_retry(
                        conversation_id, target["id"], project_key="another-project"
                    )

    def test_project_memory_projection_returns_only_scoped_text_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "memory.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", "PERSONAL_MEMORY_SENTINEL",
                    images=["PERSONAL_IMAGE_DATA_URL"],
                    document={"path": "private.txt", "content": "PERSONAL_DOCUMENT_SENTINEL"},
                )
                storage.save_message(
                    conversation_id, "user", "PROJECT_MEMORY_MATCH_SENTINEL",
                    images=["PROJECT_IMAGE_DATA_URL"],
                    document={"path": "project.txt", "content": "PROJECT_DOCUMENT_SENTINEL"},
                    project_key="frisbee",
                )
                rows = storage.list_project_memory_messages("frisbee")
                with storage.connect() as db:
                    index_names = {
                        row["name"] for row in db.execute("PRAGMA index_list(messages)")
                    }
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["conversation_id"], conversation_id)
        self.assertEqual(rows[0]["content"], "PROJECT_MEMORY_MATCH_SENTINEL")
        self.assertEqual(set(rows[0]), {"conversation_id", "role", "content", "created_at"})
        self.assertNotIn("PERSONAL_MEMORY_SENTINEL", str(rows))
        self.assertNotIn("IMAGE_DATA_URL", str(rows))
        self.assertNotIn("DOCUMENT_SENTINEL", str(rows))
        self.assertIn("idx_messages_project_scope", index_names)

    def test_memory_search_uses_the_filtered_sql_projection(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "memory.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user",
                    "PERSONAL_DEPLOYMENT_PRIVATE_SENTINEL",
                    images=["PERSONAL_IMAGE_SENTINEL"],
                    document={"path": "personal.txt", "content": "PERSONAL_DOCUMENT_SENTINEL"},
                )
                storage.save_message(
                    conversation_id, "user",
                    "PROJECT_DEPLOYMENT_MATCH_SENTINEL",
                    project_key="frisbee",
                )
                results = workplace_memory.search_project_memory("deployment")
        self.assertEqual(len(results["results"]), 1)
        rendered = str(results)
        self.assertIn("PROJECT_DEPLOYMENT_MATCH_SENTINEL", rendered)
        self.assertNotIn("PERSONAL_DEPLOYMENT_PRIVATE_SENTINEL", rendered)
        self.assertNotIn("PERSONAL_IMAGE_SENTINEL", rendered)
        self.assertNotIn("PERSONAL_DOCUMENT_SENTINEL", rendered)

    def test_latest_user_message_returns_only_latest_user_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "memory.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(conversation_id, "user", "Earlier user message")
                storage.save_message(conversation_id, "assistant", "Assistant reply")
                document = {"path": "latest.txt", "content": "LATEST_DOCUMENT"}
                images = ["LATEST_IMAGE"]
                storage.save_message(
                    conversation_id, "user", "Latest user message",
                    images=images, document=document, project_key="frisbee",
                )
                latest = storage.get_latest_user_message(conversation_id)
        self.assertEqual(latest["id"], 3)
        self.assertEqual(latest["content"], "Latest user message")
        self.assertEqual(latest["images"], images)
        self.assertEqual(latest["document"], document)
        self.assertEqual(latest["project_key"], "frisbee")

    def test_legacy_project_key_migrates_to_frisbee_without_losing_message_data(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "memory.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                images = ["data:image/png;base64,AA=="]
                document = {"path": "project.txt", "content": "Preserve this document"}
                storage.save_message(
                    conversation_id, "user", "Legacy associated message",
                    images=images, document=document,
                    project_key="frisbee",
                )
                storage.save_message(
                    conversation_id, "user", "Unassociated personal message",
                )
                with storage.connect() as db:
                    db.execute(
                        "UPDATE messages SET project_key = ? "
                        "WHERE conversation_id = ? AND content = ?",
                        ("my-ai-agent", conversation_id, "Legacy associated message"),
                    )

                # Run twice to prove the migration is idempotent.
                storage.init_db()
                storage.init_db()

                stored = storage.get_conversation(
                    conversation_id,
                    include_documents=True,
                    include_project_metadata=True,
                )
                scoped = storage.get_project_conversation(
                    conversation_id, "frisbee", include_documents=True,
                )
                memory_rows = storage.list_project_memory_messages("frisbee")

        associated, unassociated = stored["messages"]
        self.assertEqual(associated["project_key"], "frisbee")
        self.assertEqual(associated["content"], "Legacy associated message")
        self.assertEqual(associated["images"], images)
        self.assertEqual(associated["document"], document)
        self.assertIsNone(unassociated["project_key"])
        self.assertEqual(len(scoped["messages"]), 1)
        self.assertEqual(scoped["messages"][0]["content"], "Legacy associated message")
        self.assertEqual(scoped["messages"][0]["images"], images)
        self.assertEqual(scoped["messages"][0]["document"], document)
        self.assertEqual(len(memory_rows), 1)
        self.assertEqual(memory_rows[0]["content"], "Legacy associated message")
        self.assertEqual(
            set(memory_rows[0]),
            {"conversation_id", "role", "content", "created_at"},
        )


    def test_retry_transcript_rejects_a_newer_project_user_message(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "retry.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(conversation_id, "user", "Target A", project_key="frisbee")
                target = storage.get_latest_user_message(conversation_id)
                storage.save_message(conversation_id, "user", "Newer target B", project_key="frisbee")
                transcript = storage.get_conversation_for_retry(
                    conversation_id, target["id"], project_key="frisbee",
                )
        self.assertIsNone(transcript)

    def test_project_memory_retrieval_enforces_row_and_content_budgets(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "bounded-memory.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                with storage.connect() as db:
                    db.executemany(
                        """INSERT INTO messages
                           (conversation_id, role, content, created_at, project_key)
                           VALUES (?, 'user', ?, ?, ?)""",
                        [
                            (conversation_id, "x" * 40, f"2026-12-{index + 1:02d}", "frisbee")
                            for index in range(12)
                        ],
                    )
                    db.execute(
                        """INSERT INTO messages
                           (conversation_id, role, content, created_at, project_key)
                           VALUES (?, 'user', ?, ?, NULL)""",
                        (conversation_id, "UNASSOCIATED_SENTINEL", "2026-12-20"),
                    )
                with (
                    patch.object(storage, "PROJECT_MEMORY_MAX_MESSAGES_SCANNED", 5),
                    patch.object(storage, "PROJECT_MEMORY_MAX_CONTENT_CHARS", 125),
                ):
                    content_limited = storage.list_project_memory_messages("frisbee", with_metadata=True)
                self.assertEqual(len(content_limited["messages"]), 3)
                self.assertEqual(content_limited["messages_scanned"], 4)
                self.assertEqual(content_limited["content_chars_processed"], 120)
                self.assertTrue(content_limited["budget_exhausted"])
                with (
                    patch.object(storage, "PROJECT_MEMORY_MAX_MESSAGES_SCANNED", 5),
                    patch.object(storage, "PROJECT_MEMORY_MAX_CONTENT_CHARS", 1_000),
                ):
                    row_limited = storage.list_project_memory_messages("frisbee", with_metadata=True)
                self.assertEqual(len(row_limited["messages"]), 5)
                self.assertEqual(row_limited["messages_scanned"], 5)
                self.assertEqual(row_limited["content_chars_processed"], 200)
                self.assertTrue(row_limited["budget_exhausted"])
                for row in row_limited["messages"]:
                    self.assertEqual(set(row), {"conversation_id", "role", "content", "created_at"})
                    self.assertNotIn("UNASSOCIATED_SENTINEL", row["content"])


    def test_project_memory_rejects_single_oversized_message_without_clipping(self):
        oversized_secret = "OVERSIZED_PGP_SOURCE_SENTINEL"
        content = oversized_secret + ("x" * 250_001)
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "oversized-message.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", content, project_key="frisbee",
                )
                retrieval = storage.list_project_memory_messages(
                    "frisbee", with_metadata=True,
                )
        self.assertEqual(retrieval["messages"], [])
        self.assertEqual(retrieval["messages_scanned"], 1)
        self.assertEqual(retrieval["content_chars_processed"], 0)
        self.assertTrue(retrieval["budget_exhausted"])
        self.assertNotIn(oversized_secret, str(retrieval))

    def test_legacy_project_key_is_rejected_for_new_scope_operations(self):
        with self.assertRaisesRegex(ValueError, "Unsupported message project association"):
            storage.save_message(
                "unused", "user", "content", project_key="my-ai-agent",
            )
        with self.assertRaisesRegex(ValueError, "Unsupported project scope"):
            storage.get_project_conversation("unused", "my-ai-agent")
        with self.assertRaisesRegex(ValueError, "Unsupported project scope"):
            storage.list_project_memory_messages("my-ai-agent")

    def test_unknown_project_association_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unsupported message project association"):
            storage.save_message("unused", "user", "content", project_key="other-project")


    def test_embedded_nul_oversized_messages_are_rejected_before_full_body_materialization(self):
        cases = (
            ("at-start", "\0" + "X" * 250_001),
            ("in-middle", "prefix\0" + "X" * 250_001),
            ("large-on-both-sides", "X" * 125_001 + "\0" + "Y" * 125_001),
            ("at-end", "X" * 250_000 + "\0"),
        )
        for label, content in cases:
            with self.subTest(position=label), tempfile.TemporaryDirectory() as directory:
                database = Path(directory) / "nul-content.sqlite3"
                with patch.object(storage, "DB_PATH", database):
                    storage.init_db()
                    conversation_id = storage.create_conversation()
                    storage.save_message(
                        conversation_id, "user", content, project_key="frisbee",
                    )
                    with storage.connect() as db:
                        sqlite_length = db.execute(
                            "SELECT length(content) FROM messages WHERE conversation_id = ?",
                            (conversation_id,),
                        ).fetchone()[0]

                    statements = []
                    original_connect = storage.connect
                    with patch.object(
                        storage,
                        "connect",
                        side_effect=lambda: _TrackingConnection(original_connect(), statements),
                    ):
                        retrieval = storage.list_project_memory_messages(
                            "frisbee", with_metadata=True,
                        )

                self.assertLessEqual(sqlite_length, storage.PROJECT_MEMORY_MAX_CONTENT_CHARS)
                self.assertGreater(len(content), storage.PROJECT_MEMORY_MAX_CONTENT_CHARS)
                self.assertEqual(retrieval["messages"], [])
                self.assertEqual(retrieval["messages_scanned"], 1)
                self.assertEqual(retrieval["content_chars_processed"], 0)
                self.assertTrue(retrieval["budget_exhausted"])
                complete_body_queries = [
                    query for query in statements
                    if query.startswith(
                        "SELECT conversation_id, role, content, created_at FROM messages"
                    )
                ]
                self.assertEqual(complete_body_queries, [])

    def test_aggregate_budget_rejects_next_body_before_selecting_it(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "aggregate-budget.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                with storage.connect() as db:
                    db.executemany(
                        """INSERT INTO messages
                           (conversation_id, role, content, created_at, project_key)
                           VALUES (?, 'user', ?, ?, 'frisbee')""",
                        [
                            (conversation_id, "A" * 40, "2026-12-14T00:00:01Z"),
                            (conversation_id, "B" * 40, "2026-12-14T00:00:02Z"),
                            (conversation_id, "C" * 40, "2026-12-14T00:00:03Z"),
                            (conversation_id, "REJECTED123", "2026-12-14T00:00:04Z"),
                        ],
                    )

                statements = []
                original_connect = storage.connect
                with (
                    patch.object(storage, "PROJECT_MEMORY_MAX_CONTENT_CHARS", 125),
                    patch.object(
                        storage,
                        "connect",
                        side_effect=lambda: _TrackingConnection(original_connect(), statements),
                    ),
                ):
                    retrieval = storage.list_project_memory_messages(
                        "frisbee", with_metadata=True,
                    )

        self.assertEqual(len(retrieval["messages"]), 3)
        self.assertEqual(retrieval["messages_scanned"], 4)
        self.assertEqual(retrieval["content_chars_processed"], 120)
        self.assertTrue(retrieval["budget_exhausted"])
        self.assertNotIn("REJECTED123", str(retrieval))
        complete_body_queries = [
            query for query in statements
            if query.startswith(
                "SELECT conversation_id, role, content, created_at FROM messages"
            )
        ]
        self.assertEqual(len(complete_body_queries), 3)

    def test_exact_250000_character_unicode_message_is_accepted(self):
        content = ("a" * 249_999) + "🙂"
        self.assertEqual(len(content), 250_000)
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "unicode-boundary.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", content, project_key="frisbee",
                )
                retrieval = storage.list_project_memory_messages(
                    "frisbee", with_metadata=True,
                )

        self.assertEqual(len(retrieval["messages"]), 1)
        self.assertEqual(retrieval["messages"][0]["content"], content)
        self.assertEqual(retrieval["messages_scanned"], 1)
        self.assertEqual(retrieval["content_chars_processed"], 250_000)
        self.assertFalse(retrieval["budget_exhausted"])

    def test_500_matching_row_boundary_reports_additional_history(self):
        for has_additional_row in (False, True):
            with self.subTest(has_additional_row=has_additional_row), tempfile.TemporaryDirectory() as directory:
                database = Path(directory) / "row-boundary.sqlite3"
                with patch.object(storage, "DB_PATH", database):
                    storage.init_db()
                    conversation_id = storage.create_conversation()
                    row_count = 501 if has_additional_row else 500
                    with storage.connect() as db:
                        db.executemany(
                            """INSERT INTO messages
                               (conversation_id, role, content, created_at, project_key)
                               VALUES (?, ?, 'x', ?, 'frisbee')""",
                            [
                                (
                                    conversation_id,
                                    "user" if index % 2 == 0 else "assistant",
                                    f"2026-12-14T00:{index // 60:02d}:{index % 60:02d}Z",
                                )
                                for index in range(row_count)
                            ],
                        )
                    retrieval = storage.list_project_memory_messages(
                        "frisbee", with_metadata=True,
                    )

                self.assertEqual(len(retrieval["messages"]), 500)
                self.assertEqual(retrieval["messages_scanned"], 500)
                self.assertEqual(retrieval["content_chars_processed"], 500)
                self.assertEqual(retrieval["budget_exhausted"], has_additional_row)



    def test_save_message_rejects_non_string_content(self):
        invalid_values = (b"message bytes", bytearray(b"mutable bytes"), {"text": "value"})
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "writer-contract.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                for value in invalid_values:
                    with self.subTest(value_type=type(value).__name__):
                        with self.assertRaisesRegex(TypeError, "Message content must be a string"):
                            storage.save_message(conversation_id, "user", value)
                with storage.connect() as db:
                    count = db.execute(
                        "SELECT COUNT(*) FROM messages WHERE conversation_id = ?",
                        (conversation_id,),
                    ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_sqlite_triggers_enforce_text_storage_class_for_insert_and_update(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "text-triggers.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(conversation_id, "user", "existing text")
                with storage.connect() as db:
                    message_id = db.execute(
                        "SELECT id FROM messages WHERE conversation_id = ?",
                        (conversation_id,),
                    ).fetchone()["id"]
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(
                            """INSERT INTO messages
                               (conversation_id, role, content, created_at, project_key)
                               VALUES (?, 'user', ?, 'created', 'frisbee')""",
                            (conversation_id, sqlite3.Binary(b"blob insert")),
                        )
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(
                            "UPDATE messages SET content = ? WHERE id = ?",
                            (sqlite3.Binary(b"blob update"), message_id),
                        )
                    stored = db.execute(
                        "SELECT typeof(content) FROM messages WHERE id = ?",
                        (message_id,),
                    ).fetchone()[0]
        self.assertEqual(stored, "text")

    def test_blob_and_malformed_utf8_legacy_values_are_rejected_before_body_fetch(self):
        cases = (
            ("large-continuation-only-blob", b"\x80" * 300_000, "blob"),
            ("large-ascii-looking-blob", b"A" * 300_001, "blob"),
            ("valid-utf8-blob", "valid UTF-8 ✓".encode("utf-8"), "blob"),
            ("invalid-continuation-text", b"\x80", "text"),
            ("malformed-leading-byte-text", b"\xF5", "text"),
            ("malformed-continuation-text", b"\xE2\x28\xA1", "text"),
            ("truncated-multibyte-text", b"\xE2\x82", "text"),
            ("overlong-sequence-text", b"\xC0\xAF", "text"),
        )
        for label, raw_content, expected_storage_class in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as directory:
                database = Path(directory) / "legacy-content.sqlite3"
                with patch.object(storage, "DB_PATH", database):
                    storage.init_db()
                    conversation_id = storage.create_conversation()
                    with storage.connect() as db:
                        if expected_storage_class == "blob":
                            # Model a historical row written before the storage
                            # contract triggers existed.
                            db.execute(
                                "DROP TRIGGER IF EXISTS messages_content_text_insert"
                            )
                            expression = "?"
                            bound_content = sqlite3.Binary(raw_content)
                        else:
                            # SQLite can store invalid UTF-8 bytes with TEXT
                            # storage class through an explicit CAST.
                            expression = "CAST(? AS TEXT)"
                            bound_content = sqlite3.Binary(raw_content)
                        db.execute(
                            f"""INSERT INTO messages
                                (conversation_id, role, content, created_at, project_key)
                                VALUES (?, 'user', {expression}, 'created', 'frisbee')""",
                            (conversation_id, bound_content),
                        )

                    # Reinstall the writer triggers after inserting a legacy row.
                    storage.init_db()
                    with storage.connect() as db:
                        storage_class = db.execute(
                            "SELECT typeof(content) FROM messages WHERE conversation_id = ?",
                            (conversation_id,),
                        ).fetchone()[0]
                    self.assertEqual(storage_class, expected_storage_class)

                    statements = []
                    calls = []
                    chunk_lengths = []
                    original_connect = storage.connect
                    with patch.object(
                        storage,
                        "connect",
                        side_effect=lambda: _TrackingConnection(
                            original_connect(), statements, calls, chunk_lengths
                        ),
                    ):
                        retrieval = storage.list_project_memory_messages(
                            "frisbee", with_metadata=True,
                        )

                complete_body_queries = [
                    sql for sql in statements
                    if sql.startswith(
                        "SELECT conversation_id, role, content, created_at FROM messages"
                    )
                ]
                self.assertEqual(complete_body_queries, [])
                self.assertFalse(any("substr(CAST(content AS BLOB)" in sql for sql in statements))
                if expected_storage_class == "blob":
                    self.assertEqual(chunk_lengths, [])
                else:
                    self.assertTrue(all(0 < size <= 8192 for size in chunk_lengths))
                self.assertEqual(retrieval["messages"], [])
                self.assertEqual(retrieval["messages_scanned"], 1)
                self.assertEqual(retrieval["content_chars_processed"], 0)
                self.assertTrue(retrieval["budget_exhausted"])

    def test_utf8_decoder_handles_multibyte_codepoints_across_consecutive_chunks(self):
        content = (
            ("a" * 8191) + "¢"
            + ("b" * 8190) + "€"
            + ("c" * 8189) + "🙂"
        )
        self.assertEqual(len(content), 24_573)
        self.assertEqual(len(content.encode("utf-8")), 24_579)

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "chunk-boundaries.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(conversation_id, "user", content, project_key="frisbee")
                with storage.connect() as db:
                    message_id = db.execute(
                        "SELECT id FROM messages WHERE conversation_id = ?",
                        (conversation_id,),
                    ).fetchone()["id"]

                statements = []
                calls = []
                chunk_lengths = []
                original_connect = storage.connect
                with patch.object(
                    storage,
                    "connect",
                    side_effect=lambda: _TrackingConnection(
                        original_connect(), statements, calls, chunk_lengths
                    ),
                ):
                    retrieval = storage.list_project_memory_messages(
                        "frisbee", with_metadata=True,
                    )

        metadata_calls = [
            (sql, params) for sql, params in calls
            if sql.startswith("SELECT id, conversation_id, role,")
        ]
        self.assertFalse(any("substr(CAST(content AS BLOB)" in sql for sql, _ in calls))
        complete_body_calls = [
            (sql, params) for sql, params in calls
            if sql.startswith(
                "SELECT conversation_id, role, content, created_at FROM messages"
            )
        ]
        self.assertEqual(len(metadata_calls), 1)
        self.assertEqual(metadata_calls[0][1], ("frisbee", 500))
        self.assertEqual(len(complete_body_calls), 1)
        self.assertEqual(complete_body_calls[0][1], (message_id, "frisbee"))
        self.assertIn("typeof(content) AS content_storage_class", metadata_calls[0][0])
        self.assertIn("typeof(content_bytes) AS mirror_storage_class", metadata_calls[0][0])
        self.assertEqual(chunk_lengths, [8192, 8192, 8192, 3])
        self.assertIn("AND typeof(content) = 'text'", complete_body_calls[0][0])
        self.assertEqual(retrieval["messages"][0]["content"], content)
        self.assertEqual(retrieval["messages_scanned"], 1)
        self.assertEqual(retrieval["content_chars_processed"], len(content))
        self.assertFalse(retrieval["budget_exhausted"])

    def test_aggregate_budget_accepts_249999_plus_one_and_rejects_two(self):
        cases = (
            ("one-character-fills-budget", "X", 2, 3, 250_000, 2),
            ("two-characters-exceed-budget", "YZ", 1, 2, 249_999, 1),
        )
        for label, second_content, expected_messages, expected_scanned, expected_chars, expected_body_queries in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as directory:
                database = Path(directory) / "aggregate-exact.sqlite3"
                with patch.object(storage, "DB_PATH", database):
                    storage.init_db()
                    conversation_id = storage.create_conversation()
                    with storage.connect() as db:
                        db.executemany(
                            """INSERT INTO messages
                               (conversation_id, role, content, created_at, project_key)
                               VALUES (?, 'user', ?, ?, 'frisbee')""",
                            [
                                (conversation_id, "A" * 249_999, "2026-12-14T00:00:01Z"),
                                (conversation_id, second_content, "2026-12-14T00:00:02Z"),
                            ] + (
                                [(conversation_id, "Q", "2026-12-14T00:00:03Z")]
                                if second_content == "X" else []
                            ),
                        )

                    statements = []
                    calls = []
                    chunk_lengths = []
                    original_connect = storage.connect
                    with patch.object(
                        storage,
                        "connect",
                        side_effect=lambda: _TrackingConnection(
                            original_connect(), statements, calls, chunk_lengths
                        ),
                    ):
                        retrieval = storage.list_project_memory_messages(
                            "frisbee", with_metadata=True,
                        )

                complete_body_queries = [
                    sql for sql in statements
                    if sql.startswith(
                        "SELECT conversation_id, role, content, created_at FROM messages"
                    )
                ]
                self.assertEqual(len(retrieval["messages"]), expected_messages)
                self.assertEqual(retrieval["messages_scanned"], expected_scanned)
                self.assertEqual(retrieval["content_chars_processed"], expected_chars)
                self.assertTrue(retrieval["budget_exhausted"])
                self.assertEqual(len(complete_body_queries), expected_body_queries)

    def test_empty_messages_and_multibyte_character_budget_accounting(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "empty-and-multibyte.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                with storage.connect() as db:
                    db.executemany(
                        """INSERT INTO messages
                           (conversation_id, role, content, created_at, project_key)
                           VALUES (?, 'user', ?, ?, 'frisbee')""",
                        [
                            (conversation_id, "", "2026-12-14T00:00:01Z"),
                            (conversation_id, "🙂", "2026-12-14T00:00:02Z"),
                            (conversation_id, "🙂🙂", "2026-12-14T00:00:03Z"),
                        ],
                    )

                statements = []
                calls = []
                chunk_lengths = []
                original_connect = storage.connect
                with (
                    patch.object(storage, "PROJECT_MEMORY_MAX_CONTENT_CHARS", 1),
                    patch.object(
                        storage,
                        "connect",
                        side_effect=lambda: _TrackingConnection(
                            original_connect(), statements, calls, chunk_lengths
                        ),
                    ),
                ):
                    retrieval = storage.list_project_memory_messages(
                        "frisbee", with_metadata=True,
                    )

        complete_body_queries = [
            sql for sql in statements
            if sql.startswith(
                "SELECT conversation_id, role, content, created_at FROM messages"
            )
        ]
        self.assertFalse(any("substr(CAST(content AS BLOB)" in sql for sql, _ in calls))
        self.assertEqual([item["content"] for item in retrieval["messages"]], ["", "🙂"])
        self.assertEqual(retrieval["messages_scanned"], 3)
        self.assertEqual(retrieval["content_chars_processed"], 1)
        self.assertTrue(retrieval["budget_exhausted"])
        self.assertEqual(len(complete_body_queries), 2)
        # The first emoji is four bytes but one Python code point. The final
        # two-emoji candidate is rejected by the byte lower bound at 0 remaining.
        self.assertEqual(chunk_lengths, [4])

    def test_storage_class_change_after_metadata_cannot_cross_read_snapshot(self):
        content = "stable snapshot text"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "storage-class-race.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", content, project_key="frisbee",
                )
                with storage.connect() as db:
                    self.assertEqual(
                        db.execute("PRAGMA journal_mode = WAL").fetchone()[0].lower(),
                        "wal",
                    )
                    db.execute(
                        "DROP TRIGGER IF EXISTS messages_content_text_update"
                    )
                    message_id = db.execute(
                        "SELECT id FROM messages WHERE conversation_id = ?",
                        (conversation_id,),
                    ).fetchone()["id"]

                statements = []
                calls = []
                chunk_lengths = []
                original_connect = storage.connect

                def mutate_after_metadata():
                    # Simulate a legacy/direct SQL writer changing the row to
                    # BLOB after the reader has established its snapshot.
                    with original_connect() as writer:
                        writer.execute(
                            "UPDATE messages SET content = ? WHERE id = ?",
                            (sqlite3.Binary(b"\x80" * 300_000), message_id),
                        )

                tracked = _TrackingConnection(
                    original_connect(),
                    statements,
                    calls,
                    chunk_lengths,
                    after_metadata=mutate_after_metadata,
                )
                with patch.object(storage, "connect", return_value=tracked):
                    retrieval = storage.list_project_memory_messages(
                        "frisbee", with_metadata=True,
                    )

                with original_connect() as db:
                    current_storage_class = db.execute(
                        "SELECT typeof(content) FROM messages WHERE id = ?",
                        (message_id,),
                    ).fetchone()[0]

        body_calls = [
            (sql, params) for sql, params in calls
            if sql.startswith(
                "SELECT conversation_id, role, content, created_at FROM messages"
            )
        ]
        self.assertEqual(current_storage_class, "blob")
        self.assertEqual(len(body_calls), 1)
        self.assertEqual(body_calls[0][1], (message_id, "frisbee"))
        self.assertIn("AND typeof(content) = 'text'", body_calls[0][0])
        self.assertEqual(retrieval["messages"][0]["content"], content)
        self.assertEqual(retrieval["messages_scanned"], 1)
        self.assertEqual(retrieval["content_chars_processed"], len(content))
        self.assertFalse(retrieval["budget_exhausted"])

    def test_wal_writer_after_incremental_validation_cannot_change_admitted_body(self):
        content = "read-snapshot-stays-stable" * 1000
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "wal-after-validation.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(conversation_id, "user", content, project_key="frisbee")
                with storage.connect() as db:
                    self.assertEqual(db.execute("PRAGMA journal_mode = WAL").fetchone()[0].lower(), "wal")
                    db.execute("DROP TRIGGER IF EXISTS messages_content_text_update")
                    message_id = db.execute(
                        "SELECT id FROM messages WHERE conversation_id = ?", (conversation_id,),
                    ).fetchone()["id"]
                original_counter = storage._count_project_memory_utf8_codepoints
                writer_ran = []
                def validate_then_mutate(db, row_id, project_key=None, byte_length=None, character_budget=None):
                    result = original_counter(
                        db, row_id, project_key, byte_length, character_budget,
                    )
                    if not writer_ran:
                        with storage.connect() as writer:
                            writer.execute(
                                "UPDATE messages SET content = ? WHERE id = ?",
                                (sqlite3.Binary(b"\x80" * 300_000), message_id),
                            )
                        writer_ran.append(True)
                    return result
                with patch.object(storage, "_count_project_memory_utf8_codepoints", side_effect=validate_then_mutate):
                    retrieval = storage.list_project_memory_messages("frisbee", with_metadata=True)
                with storage.connect() as db:
                    stored_class = db.execute(
                        "SELECT typeof(content) FROM messages WHERE id = ?", (message_id,),
                    ).fetchone()[0]
        self.assertEqual(stored_class, "blob")
        self.assertEqual(retrieval["messages"][0]["content"], content)
        self.assertFalse(retrieval["budget_exhausted"])

    def test_legacy_title_migrations_skip_blob_invalid_text_and_preserve_large_text(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "legacy-title-content.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                blob_conversation = storage.create_conversation()
                invalid_conversation = storage.create_conversation()
                valid_conversation = storage.create_conversation()
                custom_conversation = storage.create_conversation()
                valid_content = "C" * 45 + ". opening text " + "\0" + "V" * 20_000 + "\0"
                custom_content = "Custom opening. " + "M" * 20_000
                images = '["data:image/png;base64,AA=="]'
                document = '{"path":"legacy.txt","content":"preserve me"}'
                with storage.connect() as db:
                    db.execute(
                        "UPDATE conversations SET title = ? WHERE id = ?",
                        ("A" * 45, blob_conversation),
                    )
                    db.execute(
                        "UPDATE conversations SET title = ? WHERE id = ?",
                        ("B" * 45, invalid_conversation),
                    )
                    db.execute(
                        "UPDATE conversations SET title = ? WHERE id = ?",
                        ("C" * 45, valid_conversation),
                    )
                    db.execute(
                        "UPDATE conversations SET title = ? WHERE id = ?",
                        ("My customized title", custom_conversation),
                    )
                    db.execute("DROP TRIGGER IF EXISTS messages_content_text_insert")
                    db.execute(
                        """INSERT INTO messages
                           (conversation_id, role, content, created_at, project_key)
                           VALUES (?, 'user', ?, 'created', 'frisbee')""",
                        (blob_conversation, sqlite3.Binary(b"\x80" * 300_000)),
                    )
                    db.execute(
                        """INSERT INTO messages
                           (conversation_id, role, content, created_at, project_key)
                           VALUES (?, 'user', CAST(? AS TEXT), 'created', 'frisbee')""",
                        (invalid_conversation, sqlite3.Binary(b"\x80\xFF")),
                    )
                    db.execute(
                        """INSERT INTO messages
                           (conversation_id, role, content, created_at, images, document, project_key)
                           VALUES (?, 'user', ?, 'created-valid', ?, ?, 'frisbee')""",
                        (valid_conversation, valid_content, images, document),
                    )
                    db.execute(
                        """INSERT INTO messages
                           (conversation_id, role, content, created_at, project_key)
                           VALUES (?, 'user', ?, 'created-custom', 'frisbee')""",
                        (custom_conversation, custom_content),
                    )
                    db.execute("PRAGMA user_version = 0")

                statements = []
                chunk_lengths = []
                original_connect = storage.connect
                with patch.object(
                    storage,
                    "connect",
                    side_effect=lambda: _TrackingConnection(
                        original_connect(), statements, [], chunk_lengths
                    ),
                ):
                    storage.init_db()

                with storage.connect() as db:
                    titles = {
                        row["id"]: row["title"]
                        for row in db.execute(
                            "SELECT id, title FROM conversations WHERE id IN (?, ?, ?, ?)",
                            (blob_conversation, invalid_conversation, valid_conversation, custom_conversation),
                        )
                    }
                    messages = {
                        row["conversation_id"]: dict(row)
                        for row in db.execute(
                            """SELECT conversation_id, hex(content) AS content_hex,
                                      created_at, images, document
                               FROM messages WHERE conversation_id IN (?, ?, ?, ?)""",
                            (blob_conversation, invalid_conversation, valid_conversation, custom_conversation),
                        )
                    }
                    storage_classes = [
                        row["storage_class"]
                        for row in db.execute(
                            """SELECT typeof(content) AS storage_class FROM messages
                               WHERE conversation_id IN (?, ?, ?, ?) ORDER BY id""",
                            (blob_conversation, invalid_conversation, valid_conversation, custom_conversation),
                        )
                    ]

        self.assertEqual(titles[blob_conversation], "A" * 45)
        self.assertEqual(titles[invalid_conversation], "B" * 45)
        self.assertEqual(titles[valid_conversation], "C" * 45 + ".")
        self.assertEqual(titles[custom_conversation], "My customized title")
        self.assertEqual(storage_classes, ["blob", "text", "text", "text"])
        self.assertEqual(messages[blob_conversation]["content_hex"], "80" * 300_000)
        self.assertEqual(messages[invalid_conversation]["content_hex"], "80FF")
        self.assertEqual(messages[valid_conversation]["content_hex"], valid_content.encode("utf-8").hex().upper())
        self.assertEqual(messages[valid_conversation]["created_at"], "created-valid")
        self.assertEqual(messages[valid_conversation]["images"], images)
        self.assertEqual(messages[valid_conversation]["document"], document)
        self.assertEqual(messages[custom_conversation]["content_hex"], custom_content.encode("utf-8").hex().upper())
        self.assertFalse(any("substr(CAST(m.content AS BLOB)" in sql for sql in statements))
        self.assertTrue(all(0 < size <= 512 for size in chunk_lengths))


    def test_retry_reservation_blocks_message_mutations_until_release(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "retry-reservation.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", "Retry target", project_key="frisbee",
                    images=["image-a"], document={"path": "a.txt", "content": "doc-a"},
                )
                selected = storage.get_latest_user_message(conversation_id)
                snapshot = storage.get_conversation_for_retry(
                    conversation_id, selected["id"], project_key="frisbee",
                )
                reservation = storage.reserve_retry_snapshot(
                    conversation_id, selected["id"], project_key="frisbee",
                    expected_conversation=snapshot,
                )
                self.assertIsNotNone(reservation)
                with self.assertRaises(storage.RetryReservationConflict):
                    storage.save_message(
                        conversation_id, "user", "Newer project turn", project_key="frisbee",
                    )
                with storage.connect() as db:
                    for statement, parameters in (
                        ("UPDATE messages SET content = ? WHERE id = ?", ("edited", selected["id"])),
                        ("UPDATE messages SET images = ? WHERE id = ?", ('["changed"]', selected["id"])),
                        ("UPDATE messages SET document = ? WHERE id = ?", ('{"content":"changed"}', selected["id"])),
                        ("UPDATE messages SET project_key = NULL WHERE id = ?", (selected["id"],)),
                        ("DELETE FROM messages WHERE id = ?", (selected["id"],)),
                    ):
                        with self.assertRaises(sqlite3.IntegrityError):
                            db.execute(statement, parameters)
                reservation.release()
                storage.save_message(
                    conversation_id, "user", "Allowed after release", project_key="frisbee",
                )

    def test_retry_completion_persists_assistant_before_releasing_for_next_turn(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "retry-completion.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", "Retry target", project_key="frisbee",
                )
                selected = storage.get_latest_user_message(conversation_id)
                snapshot = storage.get_conversation_for_retry(
                    conversation_id, selected["id"], project_key="frisbee",
                )
                reservation = storage.reserve_retry_snapshot(
                    conversation_id, selected["id"], project_key="frisbee",
                    expected_conversation=snapshot,
                )
                self.assertIsNotNone(reservation)

                self.assertTrue(reservation.complete_assistant_message(
                    conversation_id, "Retry answer", project_key="frisbee",
                ))
                self.assertIsNone(reservation.token)

                # The next writer can proceed only after the assistant row has
                # committed, so the logical transcript order remains stable.
                storage.save_message(
                    conversation_id, "user", "Newer user turn", project_key="frisbee",
                )
                stored = storage.get_conversation(
                    conversation_id, include_project_metadata=True,
                )
                with storage.connect() as db:
                    reservation_count = db.execute(
                        "SELECT COUNT(*) FROM retry_reservations WHERE conversation_id = ?",
                        (conversation_id,),
                    ).fetchone()[0]

        self.assertEqual(
            [(row["role"], row["content"]) for row in stored["messages"]],
            [
                ("user", "Retry target"),
                ("assistant", "Retry answer"),
                ("user", "Newer user turn"),
            ],
        )
        self.assertEqual(
            [row["project_key"] for row in stored["messages"]],
            ["frisbee", "frisbee", "frisbee"],
        )
        self.assertEqual(reservation_count, 0)

    def test_retry_completion_rolls_back_release_when_assistant_insert_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "retry-completion-rollback.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", "Retry target", project_key="frisbee",
                )
                selected = storage.get_latest_user_message(conversation_id)
                snapshot = storage.get_conversation_for_retry(
                    conversation_id, selected["id"], project_key="frisbee",
                )
                reservation = storage.reserve_retry_snapshot(
                    conversation_id, selected["id"], project_key="frisbee",
                    expected_conversation=snapshot,
                )
                self.assertIsNotNone(reservation)

                with storage.connect() as db:
                    db.execute(
                        """CREATE TRIGGER reject_retry_assistant
                           BEFORE INSERT ON messages
                           WHEN NEW.role = 'assistant'
                           BEGIN
                               SELECT RAISE(ABORT, 'injected assistant persistence failure');
                           END"""
                    )

                with self.assertRaisesRegex(
                    sqlite3.IntegrityError, "injected assistant persistence failure",
                ):
                    reservation.complete_assistant_message(
                        conversation_id, "Retry answer", project_key="frisbee",
                    )

                self.assertIsNotNone(reservation.token)
                with storage.connect() as db:
                    reserved = db.execute(
                        """SELECT COUNT(*) FROM retry_reservations
                           WHERE token = ? AND owner_instance = ?""",
                        (reservation.token, storage.PROCESS_INSTANCE_ID),
                    ).fetchone()[0]
                    assistant_count = db.execute(
                        """SELECT COUNT(*) FROM messages
                           WHERE conversation_id = ? AND role = 'assistant'""",
                        (conversation_id,),
                    ).fetchone()[0]
                    db.execute("DROP TRIGGER reject_retry_assistant")

                self.assertEqual(reserved, 1)
                self.assertEqual(assistant_count, 0)
                self.assertTrue(reservation.complete_assistant_message(
                    conversation_id, "Retry answer", project_key="frisbee",
                ))
                stored = storage.get_conversation(conversation_id)
                self.assertEqual(
                    [(row["role"], row["content"]) for row in stored["messages"]],
                    [("user", "Retry target"), ("assistant", "Retry answer")],
                )

    def test_retry_completion_rejects_invalid_owner_and_conversation_without_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "retry-completion-identity.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                other_conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", "Retry target", project_key="frisbee",
                )
                selected = storage.get_latest_user_message(conversation_id)
                snapshot = storage.get_conversation_for_retry(
                    conversation_id, selected["id"], project_key="frisbee",
                )
                reservation = storage.reserve_retry_snapshot(
                    conversation_id, selected["id"], project_key="frisbee",
                    expected_conversation=snapshot,
                )
                self.assertIsNotNone(reservation)
                token = reservation.token

                self.assertFalse(storage.complete_retry_reservation(
                    "missing-token", conversation_id, "Invalid answer",
                    project_key="frisbee",
                ))
                self.assertFalse(storage.complete_retry_reservation(
                    token, other_conversation_id, "Wrong-conversation answer",
                    project_key="frisbee",
                ))

                with storage.connect() as db:
                    db.execute(
                        """UPDATE retry_reservations SET owner_instance = ?
                           WHERE token = ?""",
                        ("another-process", token),
                    )

                self.assertFalse(reservation.complete_assistant_message(
                    conversation_id, "Foreign-owner answer", project_key="frisbee",
                ))
                self.assertEqual(reservation.token, token)
                with storage.connect() as db:
                    row = db.execute(
                        """SELECT conversation_id, owner_instance
                           FROM retry_reservations WHERE token = ?""",
                        (token,),
                    ).fetchone()
                    assistant_count = db.execute(
                        """SELECT COUNT(*) FROM messages
                           WHERE conversation_id = ? AND role = 'assistant'""",
                        (conversation_id,),
                    ).fetchone()[0]
                    self.assertEqual(row["conversation_id"], conversation_id)
                    self.assertEqual(row["owner_instance"], "another-process")
                    self.assertEqual(assistant_count, 0)
                    db.execute(
                        """UPDATE retry_reservations SET owner_instance = ?
                           WHERE token = ?""",
                        (storage.PROCESS_INSTANCE_ID, token),
                    )

                self.assertTrue(reservation.complete_assistant_message(
                    conversation_id, "Authorized retry answer", project_key="frisbee",
                ))
                stored = storage.get_conversation(conversation_id)
                self.assertEqual(
                    [(row["role"], row["content"]) for row in stored["messages"]],
                    [("user", "Retry target"), ("assistant", "Authorized retry answer")],
                )
                self.assertIsNone(reservation.token)

    def test_retry_reservation_cleanup_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "retry-cleanup-idempotent.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", "Retry target", project_key="frisbee",
                )
                selected = storage.get_latest_user_message(conversation_id)
                snapshot = storage.get_conversation_for_retry(
                    conversation_id, selected["id"], project_key="frisbee",
                )
                reservation = storage.reserve_retry_snapshot(
                    conversation_id, selected["id"], project_key="frisbee",
                    expected_conversation=snapshot,
                )
                self.assertIsNotNone(reservation)

                reservation.release()
                reservation.release()
                reservation.release()

                with storage.connect() as db:
                    count = db.execute(
                        """SELECT COUNT(*) FROM retry_reservations
                           WHERE conversation_id = ?""",
                        (conversation_id,),
                    ).fetchone()[0]

                self.assertIsNone(reservation.token)
                self.assertEqual(count, 0)
                storage.save_message(
                    conversation_id, "user", "Allowed after repeated cleanup.",
                    project_key="frisbee",
                )

    def test_every_conversation_reader_rejects_legacy_blob_and_invalid_utf8(self):
        cases = (
            ("blob", sqlite3.Binary(b"A" * 200_000)),
            ("invalid-text", sqlite3.Binary(b"\xF0\x28\x8C\x28")),
        )
        for label, raw in cases:
            with self.subTest(case=label), tempfile.TemporaryDirectory() as directory:
                database = Path(directory) / "alternate-readers.sqlite3"
                with patch.object(storage, "DB_PATH", database):
                    storage.init_db()
                    conversation_id = storage.create_conversation()
                    storage.save_message(conversation_id, "user", "seed", project_key="frisbee")
                    with storage.connect() as db:
                        db.execute("DROP TRIGGER IF EXISTS messages_content_text_update")
                        if label == "blob":
                            db.execute(
                                "UPDATE messages SET content = ? WHERE conversation_id = ?",
                                (raw, conversation_id),
                            )
                        else:
                            db.execute(
                                "UPDATE messages SET content = CAST(? AS TEXT) WHERE conversation_id = ?",
                                (raw, conversation_id),
                            )
                    with self.assertRaises(storage.StoredMessageContentError):
                        storage.get_conversation(conversation_id, include_documents=True)
                    with self.assertRaises(storage.StoredMessageContentError):
                        storage.get_latest_user_message(conversation_id)
                    with self.assertRaises(storage.StoredMessageContentError):
                        storage.get_conversation_for_retry(
                            conversation_id, 1, project_key="frisbee",
                        )
                    with self.assertRaises(storage.StoredMessageContentError):
                        storage.get_project_conversation(
                            conversation_id, "frisbee", include_documents=True,
                        )
                    memory = storage.list_project_memory_messages("frisbee", with_metadata=True)
                    self.assertEqual(memory["messages"], [])
                    self.assertTrue(memory["budget_exhausted"])

    def test_retry_reservation_detects_mutation_after_snapshot_before_acquisition(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "retry-reservation-stale.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(conversation_id, "user", "Original", project_key="frisbee")
                selected = storage.get_latest_user_message(conversation_id)
                snapshot = storage.get_conversation_for_retry(
                    conversation_id, selected["id"], project_key="frisbee",
                )
                storage.save_message(
                    conversation_id, "user", "Newer unassociated", project_key=None,
                )
                reservation = storage.reserve_retry_snapshot(
                    conversation_id, selected["id"], project_key="frisbee",
                    expected_conversation=snapshot,
                )
                self.assertIsNone(reservation)

    def test_user_version_one_title_migration_uses_bounded_prefix_and_preserves_custom_titles(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "legacy-title-v1.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                automatic = storage.create_conversation()
                customized = storage.create_conversation()
                split_utf8 = storage.create_conversation()
                with storage.connect() as db:
                    db.execute(
                        "UPDATE conversations SET title = 'New conversation' WHERE id = ?",
                        (automatic,),
                    )
                    db.execute(
                        "UPDATE conversations SET title = 'My customized title' WHERE id = ?",
                        (customized,),
                    )
                    db.execute(
                        "UPDATE conversations SET title = 'New conversation' WHERE id = ?",
                        (split_utf8,),
                    )
                automatic_content = "Opening title." + "\0" + "x" * 10_000 + "\0"
                customized_content = "Different opening." + "\0" + "y" * 10_000 + "\0"
                split_content = "z" * 511 + "🙂" + "tail" + "\0"
                storage.save_message(automatic, "user", automatic_content)
                storage.save_message(customized, "user", customized_content)
                storage.save_message(split_utf8, "user", split_content)
                with storage.connect() as db:
                    db.execute(
                        "UPDATE conversations SET title = 'New conversation' WHERE id = ?",
                        (automatic,),
                    )
                    db.execute("PRAGMA user_version = 1")
                statements = []
                chunks = []
                original_connect = storage.connect
                with patch.object(
                    storage,
                    "connect",
                    side_effect=lambda: _TrackingConnection(
                        original_connect(), statements, [], chunks,
                    ),
                ):
                    storage.init_db()
                with storage.connect() as db:
                    titles = {
                        row["id"]: row["title"]
                        for row in db.execute(
                            "SELECT id, title FROM conversations WHERE id IN (?, ?, ?)",
                            (automatic, customized, split_utf8),
                        )
                    }
                    bodies = {
                        row["conversation_id"]: row["content"]
                        for row in db.execute(
                            "SELECT conversation_id, content FROM messages WHERE conversation_id IN (?, ?, ?)",
                            (automatic, customized, split_utf8),
                        )
                    }
        self.assertEqual(titles[automatic], "Opening title.")
        self.assertEqual(titles[customized], "My customized title")
        self.assertEqual(titles[split_utf8], "z" * 57 + "…")
        self.assertTrue(all(0 < size <= 512 for size in chunks))
        self.assertNotIn("substr(CAST(content AS BLOB)", " ".join(statements))
        self.assertEqual(bodies[automatic], automatic_content)
        self.assertEqual(bodies[customized], customized_content)
        self.assertEqual(bodies[split_utf8], split_content)

    def test_valid_text_with_multiple_embedded_nuls_is_counted_and_admitted(self):
        content = "\0first\0middle\0last\0"
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "multiple-nul.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", content, project_key="frisbee",
                )
                with storage.connect() as db:
                    message_id = db.execute(
                        "SELECT id FROM messages WHERE conversation_id = ?",
                        (conversation_id,),
                    ).fetchone()["id"]

                statements = []
                calls = []
                original_connect = storage.connect
                with patch.object(
                    storage,
                    "connect",
                    side_effect=lambda: _TrackingConnection(
                        original_connect(), statements, calls
                    ),
                ):
                    retrieval = storage.list_project_memory_messages(
                        "frisbee", with_metadata=True,
                    )

        body_calls = [
            (sql, params) for sql, params in calls
            if sql.startswith(
                "SELECT conversation_id, role, content, created_at FROM messages"
            )
        ]
        self.assertEqual(len(body_calls), 1)
        self.assertEqual(body_calls[0][1], (message_id, "frisbee"))
        self.assertEqual(retrieval["messages"][0]["content"], content)
        self.assertEqual(retrieval["messages_scanned"], 1)
        self.assertEqual(retrieval["content_chars_processed"], len(content))
        self.assertFalse(retrieval["budget_exhausted"])

    def test_utf8_codepoints_split_at_every_chunk_boundary_position(self):
        content_values = []
        for character in ("¢", "€", "🙂"):
            encoded_length = len(character.encode("utf-8"))
            for first_chunk_bytes in range(8192 - encoded_length + 1, 8192):
                content_values.append("a" * first_chunk_bytes + character + "tail")
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "all-utf8-splits.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                for content in content_values:
                    storage.save_message(conversation_id, "user", content, project_key="frisbee")
                retrieval = storage.list_project_memory_messages("frisbee", with_metadata=True)
        self.assertEqual([row["content"] for row in retrieval["messages"]], content_values)
        self.assertEqual(retrieval["content_chars_processed"], sum(map(len, content_values)))
        self.assertFalse(retrieval["budget_exhausted"])

    def test_incremental_blob_api_is_the_only_validation_read_path(self):
        content = "cursor-path-" * 900
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "blobopen-tracking.sqlite3"
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(
                    conversation_id, "user", content, project_key="frisbee",
                )
                with storage.connect() as db:
                    message_id = db.execute(
                        "SELECT id FROM messages WHERE conversation_id = ?",
                        (conversation_id,),
                    ).fetchone()["id"]

                    plan = [
                        row["detail"]
                        for row in db.execute(
                            "EXPLAIN QUERY PLAN SELECT content_bytes FROM messages WHERE id = ?",
                            (message_id,),
                        )
                    ]
                statements = []
                calls = []
                chunk_lengths = []
                original_connect = storage.connect
                tracked = _TrackingConnection(
                    original_connect(), statements, calls, chunk_lengths
                )
                counted = storage._count_project_memory_utf8_codepoints(
                    tracked, message_id, "frisbee", character_budget=len(content),
                )
                tracked.connection.close()

        self.assertTrue(callable(getattr(sqlite3.Connection, "blobopen", None)))
        self.assertGreaterEqual(sqlite3.sqlite_version_info, (3, 6, 11))
        self.assertTrue(any("INTEGER PRIMARY KEY" in detail for detail in plan))
        self.assertEqual(counted, len(content))
        self.assertEqual(sum(chunk_lengths), len(content.encode("utf-8")))
        self.assertTrue(all(0 < size <= 8192 for size in chunk_lengths))
        self.assertFalse(any("CAST(content AS BLOB)" in sql or "substr(" in sql for sql in statements))

    def test_utf16_database_encoding_fails_closed_before_body_fetch(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "utf16.sqlite3"
            connection = sqlite3.connect(database)
            connection.execute("PRAGMA encoding = 'UTF-16le'")
            # SQLite finalizes the new database's text encoding when the first
            # schema object is created; an empty database does not persist it.
            connection.execute("CREATE TABLE encoding_seed (value TEXT)")
            connection.commit()
            connection.close()
            with patch.object(storage, "DB_PATH", database):
                storage.init_db()
                conversation_id = storage.create_conversation()
                storage.save_message(conversation_id, "user", "ordinary text", project_key="frisbee")
                with storage.connect() as db:
                    self.assertEqual(
                        db.execute("PRAGMA encoding").fetchone()[0],
                        "UTF-16le",
                    )
                statements = []
                calls = []
                original_connect = storage.connect
                with patch.object(
                    storage,
                    "connect",
                    side_effect=lambda: _TrackingConnection(original_connect(), statements, calls),
                ):
                    retrieval = storage.list_project_memory_messages(
                        "frisbee", with_metadata=True,
                    )
        self.assertEqual(retrieval["messages"], [])
        self.assertEqual(retrieval["messages_scanned"], 0)
        self.assertEqual(retrieval["content_chars_processed"], 0)
        self.assertTrue(retrieval["budget_exhausted"])
        self.assertFalse(any(
            sql.startswith("SELECT conversation_id, role, content, created_at FROM messages")
            for sql in statements
        ))

class _TrackingCursor:
    def __init__(self, cursor, record, chunk_lengths, after_first_row=None):
        self.cursor = cursor
        self.record = record
        self.chunk_lengths = chunk_lengths
        self.after_first_row = after_first_row
        self.is_chunk_query = False

    def execute(self, sql, parameters=()):
        self.record(sql, parameters)
        self.is_chunk_query = "SELECT substr(CAST(content AS BLOB)" in " ".join(sql.split())
        self.cursor.execute(sql, parameters)
        return self

    def executemany(self, sql, parameters):
        self.record(sql, ())
        self.is_chunk_query = False
        self.cursor.executemany(sql, parameters)
        return self

    def _record_chunk(self, row):
        if self.is_chunk_query and row is not None:
            chunk = row["chunk"]
            if isinstance(chunk, bytes):
                self.chunk_lengths.append(len(chunk))
        return row

    def fetchone(self):
        return self._record_chunk(self.cursor.fetchone())

    def fetchall(self):
        return [self._record_chunk(row) for row in self.cursor.fetchall()]

    def __iter__(self):
        return self

    def __next__(self):
        row = self._record_chunk(next(self.cursor))
        if self.after_first_row is not None:
            callback = self.after_first_row
            self.after_first_row = None
            callback()
        return row

    def __getattr__(self, name):
        return getattr(self.cursor, name)


class _TrackingBlob:
    def __init__(self, blob, chunk_lengths):
        self.blob = blob
        self.chunk_lengths = chunk_lengths

    def read(self, length=-1):
        value = self.blob.read(length)
        if value:
            self.chunk_lengths.append(len(value))
        return value

    def __len__(self):
        return len(self.blob)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.blob.close()


class _TrackingConnection:
    def blobopen(self, table, column, rowid, *, readonly=False, name="main"):
        blob = self.connection.blobopen(
            table, column, rowid, readonly=readonly, name=name,
        )
        return _TrackingBlob(blob, self.chunk_lengths)

    def __init__(
        self, connection, statements, calls=None, chunk_lengths=None,
        after_metadata=None,
    ):
        self.connection = connection
        self.statements = statements
        self.calls = calls if calls is not None else []
        self.chunk_lengths = chunk_lengths if chunk_lengths is not None else []
        self.after_metadata = after_metadata

    def _record(self, sql, parameters=()):
        normalized = " ".join(sql.split())
        self.statements.append(normalized)
        self.calls.append((normalized, tuple(parameters)))

    def __enter__(self):
        self.connection.__enter__()
        return self

    def __exit__(self, *args):
        return self.connection.__exit__(*args)

    def execute(self, sql, parameters=()):
        self._record(sql, parameters)
        cursor = self.connection.execute(sql, parameters)
        after_first_row = None
        if (
            self.after_metadata is not None
            and sql.startswith("SELECT id, conversation_id, role,")
        ):
            after_first_row = self.after_metadata
            self.after_metadata = None
        wrapper = _TrackingCursor(
            cursor, self._record, self.chunk_lengths, after_first_row,
        )
        wrapper.is_chunk_query = "SELECT substr(CAST(content AS BLOB)" in " ".join(sql.split())
        return wrapper

    def executemany(self, sql, parameters):
        self._record(sql, ())
        return self.connection.executemany(sql, parameters)

    def cursor(self, *args, **kwargs):
        return _TrackingCursor(
            self.connection.cursor(*args, **kwargs),
            self._record,
            self.chunk_lengths,
        )

    def __getattr__(self, name):
        return getattr(self.connection, name)




if __name__ == "__main__":
    unittest.main()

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


class _TrackingConnection:
    def __init__(self, connection, statements):
        self.connection = connection
        self.statements = statements

    def __enter__(self):
        self.connection.__enter__()
        return self

    def __exit__(self, *args):
        return self.connection.__exit__(*args)

    def execute(self, sql, parameters=()):
        self.statements.append(" ".join(sql.split()))
        return self.connection.execute(sql, parameters)

    def __getattr__(self, name):
        return getattr(self.connection, name)




if __name__ == "__main__":
    unittest.main()

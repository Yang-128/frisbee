import sqlite3
import codecs
import json
import uuid
import re
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from runtime import DB_PATH

GROQ_REFILL_INTERVAL_SECONDS = 90
PACIFIC_TIMEZONE = ZoneInfo("America/Los_Angeles")
PROJECT_MEMORY_KEY = "frisbee"
LEGACY_PROJECT_MEMORY_KEYS = ("my-ai-agent",)

# Hard ceilings for project-memory retrieval; enforced before excerpt ranking.
PROJECT_MEMORY_MAX_MESSAGES_SCANNED = 500
PROJECT_MEMORY_MAX_CONTENT_CHARS = 250_000

# Unique to this server process. Startup removes reservations left by a prior
# process; live reservations do not expire during a long streaming response.
PROCESS_INSTANCE_ID = str(uuid.uuid4())

# Official Groq Free Tier daily token limits.
GROQ_TPD_LIMITS = {
    "openai/gpt-oss-120b": 200000,
}

# Limits from the Gemini AI Studio Free Tier table you provided.
# Unknown models deliberately have no assumed limits.
GEMINI_LIMITS = {
    # Text generation models
    "gemini-3.8-flash": {"rpm": 5, "tpm": 250000, "rpd": 20},
    "gemini-3.5-flash-lite": {"rpm": 15, "tpm": 250000, "rpd": 500},
    "gemini-2.5-flash": {"rpm": 5, "tpm": 250000, "rpd": 20},
    "gemini-2.5-flash-lite": {"rpm": 10, "tpm": 250000, "rpd": 20},
    "gemini-3-flash": {"rpm": 5, "tpm": 250000, "rpd": 20},
    "gemini-3.1-flash-lite": {"rpm": 15, "tpm": 250000, "rpd": 500},
    "gemini-3.6-flash": {"rpm": 5, "tpm": 250000, "rpd": 20},

    # Gemma models
    "gemma-4-26b": {"rpm": 30, "tpm": 16000, "rpd": 14400},
    "gemma-4-26b-a4b-it": {"rpm": 30, "tpm": 16000, "rpd": 14400},
    "gemma-4-31b": {"rpm": 30, "tpm": 16000, "rpd": 14400},
    "gemma-4-31b-it": {"rpm": 30, "tpm": 16000, "rpd": 14400},

    # Specialized models
    "gemini-2.5-flash-tts": {"rpm": 3, "tpm": 10000, "rpd": 10},
    "gemini-3.1-flash-tts": {"rpm": 3, "tpm": 10000, "rpd": 10},
    "gemini-3.5-transcribe": {"rpm": 3, "tpm": 10000, "rpd": 25},
    "gemini-3.8-flash-lite-tts": {"rpm": 3, "tpm": 10000, "rpd": 10},
    "gemini-3.8-flash-tts": {"rpm": 3, "tpm": 10000, "rpd": 10},

    # Other models
    "gemini-decision-1": {"rpm": 200, "tpm": 50000, "rpd": 10000},
    "gemini-embedding-1": {"rpm": 100, "tpm": 30000, "rpd": 1000},
    "gemini-embedding-2": {"rpm": 100, "tpm": 30000, "rpd": 1000},
}


def connect():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    return db


def now():
    return datetime.now(timezone.utc).isoformat()


def usage_day(provider, current_time=None):
    current_time = current_time or datetime.now(timezone.utc)
    if provider == "gemini":
        return current_time.astimezone(
            PACIFIC_TIMEZONE
        ).date().isoformat()
    return current_time.date().isoformat()


def get_gemini_limits(model):
    model = (model or "").lower().removeprefix("models/")
    return GEMINI_LIMITS.get(model)


def get_default_gemini_rpd(model):
    limits = get_gemini_limits(model)
    return limits["rpd"] if limits else None


def init_db():
    with connect() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                document TEXT NOT NULL DEFAULT 'null',
                project_key TEXT,
                content_bytes BLOB,
                FOREIGN KEY (conversation_id)
                    REFERENCES conversations(id)
                    ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS retry_reservations (
                token TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL UNIQUE,
                target_message_id INTEGER NOT NULL,
                owner_instance TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (conversation_id)
                    REFERENCES conversations(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS usage_daily (
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                day_utc TEXT NOT NULL,
                requests_limit INTEGER,
                requests_remaining INTEGER,
                requests_reset TEXT,
                tokens_limit INTEGER,
                tokens_used INTEGER DEFAULT 0,
                updated_at TEXT NOT NULL,
                next_replenishment_at TEXT,
                PRIMARY KEY (provider, model, day_utc)
            );

            CREATE TABLE IF NOT EXISTS usage_turns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                day_utc TEXT NOT NULL,
                input_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                total_tokens INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS usage_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                input_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_usage_events_created
            ON usage_events(created_at);

            CREATE INDEX IF NOT EXISTS idx_usage_events_provider_model
            ON usage_events(provider, model, created_at);

            CREATE TABLE IF NOT EXISTS tool_settings (
                tool_name TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS user_preferences (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                preferences TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS workflows (
                workflow_id TEXT PRIMARY KEY,
                version INTEGER NOT NULL,
                definition TEXT NOT NULL,
                revision TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS workflow_runs (
                run_id TEXT PRIMARY KEY,
                workflow_id TEXT NOT NULL,
                workflow_version INTEGER NOT NULL,
                definition_snapshot TEXT NOT NULL,
                inputs TEXT NOT NULL,
                status TEXT NOT NULL,
                current_step_id TEXT,
                active_execution_id TEXT,
                conversation_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                error TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_workflow_runs_created
            ON workflow_runs(created_at DESC);

            CREATE TABLE IF NOT EXISTS workflow_run_steps (
                run_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                status TEXT NOT NULL,
                arguments TEXT,
                result TEXT,
                error TEXT,
                started_at TEXT,
                completed_at TEXT,
                PRIMARY KEY (run_id, step_id),
                FOREIGN KEY (run_id)
                    REFERENCES workflow_runs(run_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS execution_runs (
                run_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                latest_seq INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (conversation_id)
                    REFERENCES conversations(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_execution_runs_conversation
            ON execution_runs(conversation_id, created_at DESC);

            CREATE TABLE IF NOT EXISTS execution_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                kind TEXT NOT NULL,
                step_id TEXT,
                status TEXT NOT NULL,
                detail TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(run_id, seq),
                FOREIGN KEY (run_id)
                    REFERENCES execution_runs(run_id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_execution_events_run_seq
            ON execution_events(run_id, seq);
        """)

        db.execute("BEGIN IMMEDIATE")
        columns = {
            row["name"]
            for row in db.execute("PRAGMA table_info(messages)").fetchall()
        }
        if "images" not in columns:
            db.execute(
                "ALTER TABLE messages ADD COLUMN images TEXT NOT NULL DEFAULT '[]'"
            )
        if "document" not in columns:
            db.execute(
                "ALTER TABLE messages ADD COLUMN document TEXT NOT NULL DEFAULT 'null'"
            )
        if "project_key" not in columns:
            db.execute("ALTER TABLE messages ADD COLUMN project_key TEXT")
        if "content_bytes" not in columns:
            db.execute("ALTER TABLE messages ADD COLUMN content_bytes BLOB")

        # Clear only reservations from earlier server processes before any
        # mirror backfill or migration touches messages guarded by old triggers.
        db.execute(
            "DELETE FROM retry_reservations WHERE owner_instance != ?",
            (PROCESS_INSTANCE_ID,),
        )

        # TEXT affinity alone does not reject BLOB storage in SQLite. These
        # triggers enforce the message-content storage contract for every
        # writer while leaving existing legacy rows available for fail-closed
        # inspection at the retrieval boundary.
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS messages_content_text_insert
               BEFORE INSERT ON messages
               WHEN typeof(NEW.content) != 'text'
               BEGIN
                   SELECT RAISE(ABORT, 'messages.content must be TEXT');
               END"""
        )
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS messages_content_text_update
               BEFORE UPDATE OF content ON messages
               WHEN typeof(NEW.content) != 'text'
               BEGIN
                   SELECT RAISE(ABORT, 'messages.content must be TEXT');
               END"""
        )

        # A BLOB mirror is the incrementally readable representation for all
        # subsequent validation. The one-time schema migration backfills it
        # inside SQLite; normal readers use Connection.blobopen() and never
        # CAST or substr the source TEXT value.
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS messages_content_bytes_insert
               BEFORE INSERT ON messages
               WHEN NEW.content_bytes IS NOT NULL AND (
                   typeof(NEW.content_bytes) != 'blob'
                   OR NEW.content_bytes != CAST(NEW.content AS BLOB)
               )
               BEGIN
                   SELECT RAISE(ABORT, 'messages.content_bytes must mirror content');
               END"""
        )
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS messages_content_bytes_update
               BEFORE UPDATE OF content_bytes ON messages
               WHEN typeof(NEW.content_bytes) != 'blob'
                 OR NEW.content_bytes != CAST(NEW.content AS BLOB)
               BEGIN
                   SELECT RAISE(ABORT, 'messages.content_bytes must mirror content');
               END"""
        )
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS messages_content_bytes_after_insert
               AFTER INSERT ON messages
               WHEN NEW.content_bytes IS NULL AND typeof(NEW.content) = 'text'
               BEGIN
                   UPDATE messages SET content_bytes = CAST(NEW.content AS BLOB)
                   WHERE id = NEW.id;
               END"""
        )
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS messages_content_bytes_after_content_update
               AFTER UPDATE OF content ON messages
               WHEN typeof(NEW.content) = 'text'
               BEGIN
                   UPDATE messages SET content_bytes = CAST(NEW.content AS BLOB)
                   WHERE id = NEW.id;
               END"""
        )
        db.execute(
            """UPDATE messages SET content_bytes = CAST(content AS BLOB)
               WHERE typeof(content) = 'text' AND content_bytes IS NULL"""
        )

        # A retry reservation freezes message identity and content between its
        # validated snapshot and provider completion. Assistant persistence is
        # allowed only after the streaming handler releases the reservation.
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS retry_guard_message_insert
               BEFORE INSERT ON messages
               WHEN EXISTS (
                   SELECT 1 FROM retry_reservations
                   WHERE conversation_id = NEW.conversation_id
               )
               BEGIN
                   SELECT RAISE(ABORT, 'conversation retry is reserved');
               END"""
        )
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS retry_guard_message_update
               BEFORE UPDATE OF id, conversation_id, role, content, content_bytes,
                                images, document, project_key ON messages
               WHEN EXISTS (
                   SELECT 1 FROM retry_reservations
                   WHERE conversation_id IN (OLD.conversation_id, NEW.conversation_id)
               )
               BEGIN
                   SELECT RAISE(ABORT, 'conversation retry is reserved');
               END"""
        )
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS retry_guard_message_delete
               BEFORE DELETE ON messages
               WHEN EXISTS (
                   SELECT 1 FROM retry_reservations
                   WHERE conversation_id = OLD.conversation_id
               )
               BEGIN
                   SELECT RAISE(ABORT, 'conversation retry is reserved');
               END"""
        )
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS retry_guard_conversation_update
               BEFORE UPDATE OF id ON conversations
               WHEN EXISTS (
                   SELECT 1 FROM retry_reservations
                   WHERE conversation_id IN (OLD.id, NEW.id)
               )
               BEGIN
                   SELECT RAISE(ABORT, 'conversation retry is reserved');
               END"""
        )
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS retry_guard_conversation_delete
               BEFORE DELETE ON conversations
               WHEN EXISTS (
                   SELECT 1 FROM retry_reservations
                   WHERE conversation_id = OLD.id
               )
               BEGIN
                   SELECT RAISE(ABORT, 'conversation retry is reserved');
               END"""
        )

        # Preserve existing project-memory associations across the product rename.
        # This idempotent migration leaves NULL/unassociated messages untouched.
        for legacy_project_key in LEGACY_PROJECT_MEMORY_KEYS:
            db.execute(
                "UPDATE messages SET project_key = ? WHERE project_key = ?",
                (PROJECT_MEMORY_KEY, legacy_project_key),
            )

        # Partial index keeps project-scoped lookups away from unrelated messages.
        db.execute(
            """CREATE INDEX IF NOT EXISTS idx_messages_project_scope
               ON messages(project_key, conversation_id, id)
               WHERE project_key IS NOT NULL"""
        )
        workflow_run_columns = {
            row["name"]
            for row in db.execute(
                "PRAGMA table_info(workflow_runs)"
            ).fetchall()
        }
        if "active_execution_id" not in workflow_run_columns:
            db.execute(
                "ALTER TABLE workflow_runs ADD COLUMN active_execution_id TEXT"
            )

        if db.execute("PRAGMA user_version").fetchone()[0] == 0:
            # Reconstruct only titles that match the old automatic 45-character prefix.
            candidates = {
                row["id"]: row["title"] for row in db.execute(
                    "SELECT id, title FROM conversations WHERE length(title) = 45"
                )
            }
            if candidates:
                for row in db.execute(
                    """SELECT m.id, m.conversation_id,
                              typeof(m.content) AS content_storage_class,
                              typeof(m.content_bytes) AS mirror_storage_class
                       FROM messages AS m
                       JOIN conversations AS c ON c.id = m.conversation_id
                       WHERE m.role = 'user' AND length(c.title) = 45
                       ORDER BY m.id"""
                ):
                    cid = row["conversation_id"]
                    if cid not in candidates:
                        continue
                    content_prefix = _read_project_memory_title_prefix(
                        db, row["id"], row["content_storage_class"],
                        row["mirror_storage_class"],
                    )
                    if content_prefix is None:
                        continue
                    title = " ".join(content_prefix.replace("\x00", " ").split())
                    if not title or title == "New conversation":
                        continue
                    old_title = candidates.pop(cid)
                    if len(title) > 45 and title[:45] == old_title:
                        db.execute(
                            "UPDATE conversations SET title = ? WHERE id = ?",
                            (title, cid),
                        )
            db.execute("PRAGMA user_version = 1")

        # Replace legacy titles copied directly from the opening prompt with
        # compact labels. Preserve titles that were clearly user-customized.
        if db.execute("PRAGMA user_version").fetchone()[0] < 3:
            conversations = db.execute(
                "SELECT id, title FROM conversations"
            ).fetchall()
            for row in conversations:
                opening_row = db.execute(
                    """SELECT id,
                              typeof(content) AS content_storage_class,
                              typeof(content_bytes) AS mirror_storage_class
                       FROM messages
                       WHERE conversation_id = ? AND role = 'user'
                         AND typeof(content) = 'text'
                         AND typeof(content_bytes) = 'blob'
                       ORDER BY id LIMIT 1""",
                    (row["id"],),
                ).fetchone()
                if opening_row is None:
                    continue
                opening_prefix = _read_project_memory_title_prefix(
                    db, opening_row["id"], opening_row["content_storage_class"],
                    opening_row["mirror_storage_class"],
                )
                if opening_prefix is None:
                    continue
                opening = " ".join(opening_prefix.replace("\x00", " ").split())
                current = " ".join((row["title"] or "").split())
                if not opening or current not in {
                    "New conversation", opening, opening[:45]
                }:
                    continue
                summary = re.split(r"(?<=[.!?])\s+", opening, maxsplit=1)[0]
                if len(summary) > 60:
                    summary = summary[:57].rstrip() + "…"
                if summary:
                    db.execute(
                        "UPDATE conversations SET title = ? WHERE id = ?",
                        (summary, row["id"]),
                    )
            db.execute("PRAGMA user_version = 3")


        # A process restart cannot resume an in-flight HTTP generation. Preserve
        # its history but make the interruption explicit instead of showing
        # a permanently-running execution.
        db.execute(
            """UPDATE execution_runs
               SET status = 'interrupted', updated_at = ?
               WHERE status = 'running'""",
            (now(),),
        )

    # The Hydrogen quota ledger has its own schema version and writer-locked,
    # atomic migration. It intentionally does not reuse the application's
    # conversation/project-memory PRAGMA user_version.
    init_hydrogen_free_quota_schema()


def create_conversation():
    conversation_id = str(uuid.uuid4())
    timestamp = now()

    with connect() as db:
        db.execute(
            """INSERT INTO conversations
               (id, title, created_at, updated_at)
               VALUES (?, ?, ?, ?)""",
            (conversation_id, "New conversation", timestamp, timestamp)
        )

    return conversation_id


def list_conversations(*, include_metadata=True):
    with connect() as db:
        # Older clients persisted an empty row on every page refresh. Remove
        # only untouched placeholders; real chats and execution history remain.
        db.execute(
            """DELETE FROM conversations
               WHERE title = 'New conversation'
                 AND NOT EXISTS (
                     SELECT 1 FROM messages
                     WHERE messages.conversation_id = conversations.id
                 )
                 AND NOT EXISTS (
                     SELECT 1 FROM execution_runs
                     WHERE execution_runs.conversation_id = conversations.id
                 )"""
        )
        rows = db.execute(
            ("SELECT id, title, created_at, updated_at FROM conversations ORDER BY updated_at DESC"
             if include_metadata else "SELECT id FROM conversations ORDER BY id")
        ).fetchall()

    return [dict(row) for row in rows]


class StoredMessageContentError(ValueError):
    """A legacy or malformed message failed the bounded content boundary."""


class ProjectScopeRequiredError(ValueError):
    """A project-associated conversation requires an explicit project scope."""


class RetryReservationConflict(RuntimeError):
    """A conversation is temporarily reserved by an active retry."""


class RetryReservation:
    """Database-backed message mutation guard held through retry generation."""

    def __init__(self, token):
        self.token = token

    def renew(self):
        if not self.token:
            return False
        return renew_retry_reservation(self.token)

    def complete_assistant_message(self, conversation_id, content, *, project_key=None):
        """Persist the retry answer and release its reservation in one transaction."""
        token = self.token
        if not token:
            return False
        completed = complete_retry_reservation(
            token, conversation_id, content, project_key=project_key,
        )
        if completed:
            self.token = None
        return completed

    def release(self):
        token = self.token
        if token:
            release_retry_reservation(token)
            self.token = None

    def __del__(self):
        try:
            self.release()
        except Exception:
            pass


def _require_incremental_blob_support(db):
    encoding = db.execute("PRAGMA encoding").fetchone()
    if not encoding or str(encoding[0]).upper() != "UTF-8":
        raise StoredMessageContentError("The message database encoding is unsupported.")
    if not callable(getattr(db, "blobopen", None)):
        raise StoredMessageContentError(
            "Incremental SQLite BLOB reads require Python 3.11 or newer."
        )
    if sqlite3.sqlite_version_info < (3, 6, 11):
        raise StoredMessageContentError(
            "Incremental SQLite BLOB reads require SQLite 3.6.11 or newer."
        )


def _count_project_memory_utf8_codepoints(
    db, message_id, project_key=None, byte_length=None, character_budget=None,
):
    """Validate the BLOB mirror incrementally; no CAST/substr reads of content."""
    try:
        _require_incremental_blob_support(db)
        with db.blobopen(
            "messages", "content_bytes", int(message_id), readonly=True
        ) as blob:
            total_bytes = len(blob)
            if byte_length is not None and total_bytes != byte_length:
                return None
            if (
                character_budget is not None
                and total_bytes > character_budget * 4
            ):
                return None
            decoder = codecs.getincrementaldecoder("utf-8")("strict")
            counted = 0
            while True:
                chunk = blob.read(8192)
                if not chunk:
                    break
                if len(chunk) > 8192:
                    return None
                counted += len(decoder.decode(chunk, final=False))
                if character_budget is not None and counted > character_budget:
                    return None
            counted += len(decoder.decode(b"", final=True))
            if character_budget is not None and counted > character_budget:
                return None
            return counted
    except (UnicodeDecodeError, sqlite3.Error, AttributeError, TypeError, ValueError):
        return None


def _read_project_memory_title_prefix(
    db, message_id, content_storage_class, mirror_storage_class,
):
    """Read at most 512 mirror bytes; tolerate a prefix split within UTF-8."""
    if content_storage_class != "text" or mirror_storage_class != "blob":
        return None
    try:
        _require_incremental_blob_support(db)
        with db.blobopen(
            "messages", "content_bytes", int(message_id), readonly=True
        ) as blob:
            prefix = blob.read(min(512, len(blob)))
        return _decode_project_memory_title_prefix(prefix)
    except (sqlite3.Error, AttributeError, TypeError, ValueError):
        return None


def _validate_message_metadata_rows(db, rows):
    for row in rows:
        if (
            row["content_storage_class"] != "text"
            or row["mirror_storage_class"] != "blob"
        ):
            raise StoredMessageContentError(
                f"Message {row['id']} has an unsupported SQLite content storage class."
            )
        if _count_project_memory_utf8_codepoints(db, row["id"]) is None:
            raise StoredMessageContentError(
                f"Message {row['id']} contains invalid or unavailable UTF-8 content."
            )


def _decode_message_attachments(item, *, include_documents=True):
    try:
        item["images"] = json.loads(item.get("images") or "[]")
    except (TypeError, ValueError):
        item["images"] = []
    if include_documents:
        try:
            item["document"] = json.loads(item.get("document") or "null")
        except (TypeError, ValueError):
            item["document"] = None
    return item


def _assert_personal_conversation_scope(db, conversation_id):
    """Reject unscoped access when any project-associated row exists."""
    associated = db.execute(
        """SELECT 1 FROM messages
           WHERE conversation_id = ? AND project_key IS NOT NULL
           LIMIT 1""",
        (conversation_id,),
    ).fetchone()
    if associated:
        raise ProjectScopeRequiredError(
            "Project-associated conversation history requires an explicit project_key."
        )


def get_chat_conversation(
    conversation_id, *, project_key=None, include_documents=False,
):
    """Load chat history within one verified SQLite scope snapshot.

    Unscoped access is valid only when no project-associated row exists.
    An explicit project key selects only rows associated with that exact
    project; personal rows and messages from other scopes are excluded.
    """
    if project_key not in (None, PROJECT_MEMORY_KEY):
        raise ValueError("Unsupported project scope.")

    with connect() as db:
        db.execute("BEGIN")
        conversation = db.execute(
            "SELECT id FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        if not conversation:
            return None

        if project_key is None:
            _assert_personal_conversation_scope(db, conversation_id)
            scope_clause = "conversation_id = ? AND project_key IS NULL"
            scope_parameters = (conversation_id,)
        else:
            scope_clause = "conversation_id = ? AND project_key = ?"
            scope_parameters = (conversation_id, project_key)

        metadata = db.execute(
            f"""SELECT id, typeof(content) AS content_storage_class,
                       typeof(content_bytes) AS mirror_storage_class
                FROM messages WHERE {scope_clause} ORDER BY id""",
            scope_parameters,
        ).fetchall()
        _validate_message_metadata_rows(db, metadata)

        columns = "role, content, images"
        if include_documents:
            columns += ", document"
        rows = db.execute(
            f"SELECT {columns} FROM messages WHERE {scope_clause} ORDER BY id",
            scope_parameters,
        ).fetchall()

    return {
        "id": conversation["id"],
        "messages": [
            _decode_message_attachments(
                dict(row), include_documents=include_documents
            )
            for row in rows
        ],
    }


def get_conversation(
    conversation_id, *, include_documents=False, include_project_metadata=False
):
    with connect() as db:
        db.execute("BEGIN")
        conversation = db.execute(
            ("SELECT id" if include_project_metadata else "SELECT *")
            + " FROM conversations WHERE id = ?",
            (conversation_id,),
        ).fetchone()
        if not conversation:
            return None

        metadata = db.execute(
            """SELECT id, typeof(content) AS content_storage_class,
                      typeof(content_bytes) AS mirror_storage_class
               FROM messages WHERE conversation_id = ? ORDER BY id""",
            (conversation_id,),
        ).fetchall()
        _validate_message_metadata_rows(db, metadata)

        message_columns = "role, content, images"
        if include_project_metadata:
            message_columns += ", project_key, created_at"
        if include_documents:
            message_columns += ", document"
        messages = db.execute(
            f"""SELECT {message_columns} FROM messages
                WHERE conversation_id = ? ORDER BY id""",
            (conversation_id,),
        ).fetchall()

    result = dict(conversation)
    result["messages"] = [
        _decode_message_attachments(dict(row), include_documents=include_documents)
        for row in messages
    ]
    return result


def get_latest_user_message(conversation_id):
    """Fetch the latest user turn only after validating its incremental BLOB mirror."""
    with connect() as db:
        db.execute("BEGIN")
        metadata = db.execute(
            """SELECT id, typeof(content) AS content_storage_class,
                      typeof(content_bytes) AS mirror_storage_class
               FROM messages WHERE conversation_id = ? AND role = 'user'
               ORDER BY id DESC LIMIT 1""",
            (conversation_id,),
        ).fetchone()
        if not metadata:
            return None
        _validate_message_metadata_rows(db, [metadata])
        row = db.execute(
            """SELECT id, role, content, images, document, project_key
               FROM messages WHERE id = ? AND conversation_id = ?
                 AND role = 'user' AND typeof(content) = 'text'
                 AND typeof(content_bytes) = 'blob'""",
            (metadata["id"], conversation_id),
        ).fetchone()
        if row is None:
            raise StoredMessageContentError("The latest user message changed during retrieval.")
    return _decode_message_attachments(dict(row))


def _retry_message_rows(db, conversation_id, project_key):
    if project_key is None:
        return db.execute(
            """SELECT id, typeof(content) AS content_storage_class,
                      typeof(content_bytes) AS mirror_storage_class
               FROM messages WHERE conversation_id = ? AND project_key IS NULL
               ORDER BY id""",
            (conversation_id,),
        ).fetchall()
    return db.execute(
        """SELECT id, typeof(content) AS content_storage_class,
                  typeof(content_bytes) AS mirror_storage_class
           FROM messages WHERE conversation_id = ? AND project_key = ?
           ORDER BY id""",
        (conversation_id, project_key),
    ).fetchall()


def _retry_body_rows(db, conversation_id, project_key):
    if project_key is None:
        rows = db.execute(
            """SELECT id, role, content, images, document, project_key
               FROM messages WHERE conversation_id = ? AND project_key IS NULL
               ORDER BY id""",
            (conversation_id,),
        ).fetchall()
    else:
        rows = db.execute(
            """SELECT id, role, content, images, document, project_key
               FROM messages WHERE conversation_id = ? AND project_key = ?
               ORDER BY id""",
            (conversation_id, project_key),
        ).fetchall()
    decoded = []
    for row in rows:
        item = dict(row)
        # Preserve raw attachment JSON in the private snapshot fingerprint so
        # malformed or differently serialized attachment rows cannot collapse
        # to the same []/None fallback during the reservation comparison.
        raw_images = item.get("images")
        raw_document = item.get("document")
        try:
            parsed_images = json.loads(raw_images or "[]")
            parsed_document = json.loads(raw_document or "null")
        except (TypeError, ValueError) as error:
            raise StoredMessageContentError(
                f"Message {item['id']} contains invalid attachment metadata."
            ) from error
        item["images"] = parsed_images
        item["document"] = parsed_document
        item["_attachment_storage_snapshot"] = (raw_images, raw_document)
        decoded.append(item)
    return decoded


def get_conversation_for_retry(conversation_id, target_message_id, *, project_key=None):
    """Load a retry transcript after bounded validation in one SQLite snapshot."""
    if project_key not in (None, PROJECT_MEMORY_KEY):
        raise ValueError("Unsupported project scope.")
    if type(target_message_id) is not int or target_message_id <= 0:
        return None

    with connect() as db:
        db.execute("BEGIN")
        conversation = db.execute(
            "SELECT id FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        if not conversation:
            return None
        latest_user = db.execute(
            """SELECT id FROM messages WHERE conversation_id = ?
               AND role = 'user' ORDER BY id DESC LIMIT 1""",
            (conversation_id,),
        ).fetchone()
        max_row = db.execute(
            "SELECT COALESCE(MAX(id), 0) AS max_id FROM messages WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        if project_key is None:
            _assert_personal_conversation_scope(db, conversation_id)
        if latest_user is None or latest_user["id"] != target_message_id:
            return None

        metadata = _retry_message_rows(db, conversation_id, project_key)
        if not any(row["id"] == target_message_id for row in metadata):
            return None
        _validate_message_metadata_rows(db, metadata)
        rows = _retry_body_rows(db, conversation_id, project_key)
        target = next((item for item in rows if item["id"] == target_message_id), None)
        if target is None or target["role"] != "user":
            return None
        return {
            "id": conversation["id"],
            "messages": rows,
            "_snapshot_max_message_id": max_row["max_id"],
        }


def _retry_snapshot_matches(expected, actual):
    expected_rows = expected.get("messages", [])
    fields = (
        "id", "role", "content", "images", "document", "project_key",
        "_attachment_storage_snapshot",
    )
    if len(expected_rows) != len(actual):
        return False
    for expected_row, actual_row in zip(expected_rows, actual):
        if any(expected_row.get(field) != actual_row.get(field) for field in fields):
            return False
    return True


def reserve_retry_snapshot(
    conversation_id, target_message_id, *, project_key, expected_conversation,
):
    """Atomically revalidate the retry snapshot and prevent later message mutation."""
    if project_key not in (None, PROJECT_MEMORY_KEY):
        raise ValueError("Unsupported project scope.")
    token = str(uuid.uuid4())
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        conversation = db.execute(
            "SELECT id FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        latest_user = db.execute(
            """SELECT id FROM messages WHERE conversation_id = ?
               AND role = 'user' ORDER BY id DESC LIMIT 1""",
            (conversation_id,),
        ).fetchone()
        max_row = db.execute(
            "SELECT COALESCE(MAX(id), 0) AS max_id FROM messages WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        if conversation is not None and project_key is None:
            _assert_personal_conversation_scope(db, conversation_id)
        if (
            conversation is None
            or latest_user is None
            or latest_user["id"] != target_message_id
            or max_row["max_id"] != expected_conversation.get("_snapshot_max_message_id")
        ):
            return None
        active = db.execute(
            "SELECT 1 FROM retry_reservations WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        if active is not None:
            return None
        metadata = _retry_message_rows(db, conversation_id, project_key)
        try:
            _validate_message_metadata_rows(db, metadata)
        except StoredMessageContentError:
            return None
        actual = _retry_body_rows(db, conversation_id, project_key)
        if not _retry_snapshot_matches(expected_conversation, actual):
            return None
        if not any(
            item.get("id") == target_message_id and item.get("role") == "user"
            for item in actual
        ):
            return None
        db.execute(
            """INSERT INTO retry_reservations
               (token, conversation_id, target_message_id, owner_instance, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (token, conversation_id, target_message_id, PROCESS_INSTANCE_ID, now(), now()),
        )
    return RetryReservation(token)


def renew_retry_reservation(token):
    """Confirm this process still owns its non-expiring retry reservation."""
    with connect() as db:
        cursor = db.execute(
            """UPDATE retry_reservations SET updated_at = ?
               WHERE token = ? AND owner_instance = ?""",
            (now(), token, PROCESS_INSTANCE_ID),
        )
        return cursor.rowcount == 1

def release_retry_reservation(token):
    with connect() as db:
        db.execute(
            "DELETE FROM retry_reservations WHERE token = ? AND owner_instance = ?",
            (token, PROCESS_INSTANCE_ID),
        )


def complete_retry_reservation(token, conversation_id, content, *, project_key=None):
    """Atomically append a retry response while relinquishing its write guard.

    The reservation row is deleted before the message insert so the existing
    mutation trigger permits the assistant message. BEGIN IMMEDIATE holds the
    SQLite write lock across both operations: no competing writer can insert a
    newer user turn between reservation release and assistant persistence. If
    insertion fails, the transaction rolls back and the reservation remains.
    """
    if not isinstance(content, str):
        raise TypeError("Message content must be a string.")
    if project_key not in (None, PROJECT_MEMORY_KEY):
        raise ValueError("Unsupported message project association.")
    if not isinstance(token, str) or not token:
        return False

    timestamp = now()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        reservation = db.execute(
            """SELECT conversation_id FROM retry_reservations
               WHERE token = ? AND owner_instance = ?""",
            (token, PROCESS_INSTANCE_ID),
        ).fetchone()
        if reservation is None or reservation["conversation_id"] != conversation_id:
            return False

        deleted = db.execute(
            """DELETE FROM retry_reservations
               WHERE token = ? AND conversation_id = ? AND owner_instance = ?""",
            (token, conversation_id, PROCESS_INSTANCE_ID),
        )
        if deleted.rowcount != 1:
            return False

        db.execute(
            """INSERT INTO messages
               (conversation_id, role, content, images, document, project_key, created_at)
               VALUES (?, 'assistant', ?, '[]', 'null', ?, ?)""",
            (conversation_id, content, project_key, timestamp),
        )
        db.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (timestamp, conversation_id),
        )
    return True


def get_extension_assessment_conversation(conversation_id, *, project_key=None):
    """Load assessment history without crossing project scope or reading attachments.

    Scope detection and message selection share one SQLite read snapshot. This
    prevents a project association from appearing between a global-scope check
    and a subsequent unfiltered conversation read.
    """
    if project_key not in (None, PROJECT_MEMORY_KEY):
        raise ValueError("Unsupported project scope.")

    with connect() as db:
        db.execute("BEGIN")
        conversation = db.execute(
            "SELECT id FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        if not conversation:
            return None

        if project_key is None:
            _assert_personal_conversation_scope(db, conversation_id)
            scope_clause = "conversation_id = ? AND project_key IS NULL"
            scope_parameters = (conversation_id,)
        else:
            scope_clause = "conversation_id = ? AND project_key = ?"
            scope_parameters = (conversation_id, project_key)

        metadata = db.execute(
            f"""SELECT id, typeof(content) AS content_storage_class,
                       typeof(content_bytes) AS mirror_storage_class
                FROM messages WHERE {scope_clause} ORDER BY id""",
            scope_parameters,
        ).fetchall()
        _validate_message_metadata_rows(db, metadata)

        # The extension assessment consumes only role/content. Avoid selecting
        # image or document attachment payloads into this provider-bound path.
        rows = db.execute(
            f"""SELECT role, content FROM messages
                WHERE {scope_clause} ORDER BY id""",
            scope_parameters,
        ).fetchall()

    return {
        "id": conversation["id"],
        "messages": [dict(row) for row in rows],
    }


def get_project_conversation(conversation_id, project_key, *, include_documents=False):
    """Load validated messages explicitly associated with the requested project."""
    if project_key != PROJECT_MEMORY_KEY:
        raise ValueError("Unsupported project scope.")

    with connect() as db:
        db.execute("BEGIN")
        conversation = db.execute(
            "SELECT id FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        if not conversation:
            return None
        metadata = db.execute(
            """SELECT id, typeof(content) AS content_storage_class,
                      typeof(content_bytes) AS mirror_storage_class
               FROM messages WHERE conversation_id = ? AND project_key = ?
               ORDER BY id""",
            (conversation_id, project_key),
        ).fetchall()
        _validate_message_metadata_rows(db, metadata)
        message_columns = "role, content, images, project_key"
        if include_documents:
            message_columns += ", document"
        rows = db.execute(
            f"""SELECT {message_columns} FROM messages
                WHERE conversation_id = ? AND project_key = ? ORDER BY id""",
            (conversation_id, project_key),
        ).fetchall()

    result = {"id": conversation["id"], "messages": []}
    result["messages"] = [
        _decode_message_attachments(dict(row), include_documents=include_documents)
        for row in rows
    ]
    return result


def list_project_memory_messages(project_key, *, with_metadata=False):
    """Return a finite project-only text projection after incremental BLOB validation."""
    if project_key != PROJECT_MEMORY_KEY:
        raise ValueError("Unsupported project scope.")

    messages = []
    messages_scanned = 0
    content_chars_processed = 0
    budget_exhausted = False

    with connect() as db:
        try:
            _require_incremental_blob_support(db)
        except StoredMessageContentError:
            budget_exhausted = True
        else:
            db.execute("BEGIN")
            metadata_cursor = db.execute(
                """SELECT id, conversation_id, role,
                          typeof(content) AS content_storage_class,
                          typeof(content_bytes) AS mirror_storage_class,
                          created_at
                   FROM messages
                   WHERE project_key = ?
                     AND role IN ('user', 'assistant')
                   ORDER BY conversation_id, id
                   LIMIT ?""",
                (project_key, PROJECT_MEMORY_MAX_MESSAGES_SCANNED),
            )
            for row in metadata_cursor:
                messages_scanned += 1
                remaining_chars = (
                    PROJECT_MEMORY_MAX_CONTENT_CHARS - content_chars_processed
                )
                if (
                    row["content_storage_class"] != "text"
                    or row["mirror_storage_class"] != "blob"
                ):
                    budget_exhausted = True
                    break
                measured_chars = _count_project_memory_utf8_codepoints(
                    db, row["id"], project_key, character_budget=remaining_chars
                )
                if measured_chars is None:
                    budget_exhausted = True
                    break
                body = db.execute(
                    """SELECT conversation_id, role, content, created_at
                       FROM messages
                       WHERE id = ? AND project_key = ?
                         AND role IN ('user', 'assistant')
                         AND typeof(content) = 'text'
                         AND typeof(content_bytes) = 'blob'""",
                    (row["id"], project_key),
                ).fetchone()
                if body is None:
                    budget_exhausted = True
                    break
                content = body["content"]
                if (
                    not isinstance(content, str)
                    or len(content) != measured_chars
                    or len(content) > remaining_chars
                ):
                    budget_exhausted = True
                    break
                messages.append({
                    "conversation_id": body["conversation_id"],
                    "role": body["role"],
                    "content": content,
                    "created_at": body["created_at"],
                })
                content_chars_processed += measured_chars

            if (
                not budget_exhausted
                and messages_scanned == PROJECT_MEMORY_MAX_MESSAGES_SCANNED
            ):
                has_more = db.execute(
                    """SELECT 1 FROM messages
                       WHERE project_key = ?
                         AND role IN ('user', 'assistant')
                       ORDER BY conversation_id, id
                       LIMIT 1 OFFSET ?""",
                    (project_key, PROJECT_MEMORY_MAX_MESSAGES_SCANNED),
                ).fetchone()
                budget_exhausted = has_more is not None

    if not with_metadata:
        return messages
    return {
        "messages": messages,
        "messages_scanned": messages_scanned,
        "content_chars_processed": content_chars_processed,
        "budget_exhausted": budget_exhausted,
    }


def save_message(
    conversation_id, role, content, images=None, document=None, title=None,
    project_key=None,
):
    if not isinstance(content, str):
        raise TypeError("Message content must be a string.")
    if project_key not in (None, PROJECT_MEMORY_KEY):
        raise ValueError("Unsupported message project association.")
    timestamp = now()

    try:
        with connect() as db:
            db.execute(
                """INSERT INTO messages
                   (conversation_id, role, content, images, document, project_key, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    conversation_id,
                    role,
                    content,
                    json.dumps(images or [], ensure_ascii=False),
                    json.dumps(document, ensure_ascii=False) if document is not None else "null",
                    project_key,
                    timestamp,
                )
            )

            if role == "user":
                conversation = db.execute(
                    "SELECT title FROM conversations WHERE id = ?",
                    (conversation_id,)
                ).fetchone()

                candidate = " ".join(title.split()) if isinstance(title, str) else ""
                if not candidate and conversation and conversation["title"] == "New conversation":
                    candidate = " ".join(content.split())
                    candidate = re.split(r"(?<=[.!?])\s+", candidate, maxsplit=1)[0]
                    if len(candidate) > 60:
                        candidate = candidate[:57].rstrip() + "…"
                if candidate and len(candidate) <= 64 and "\\n" not in candidate:
                    db.execute(
                        "UPDATE conversations SET title = ? WHERE id = ?",
                        (candidate, conversation_id)
                    )

            db.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (timestamp, conversation_id)
            )
    except sqlite3.IntegrityError as error:
        if "conversation retry is reserved" in str(error).lower():
            raise RetryReservationConflict(
                "This conversation is currently reserved for a retry. Reload and try again."
            ) from error
        raise

def parse_reset_seconds(value):
    if not value:
        return GROQ_REFILL_INTERVAL_SECONDS

    matches = re.findall(
        r"(\d+(?:\.\d+)?)\s*(h|m|s)",
        str(value).lower()
    )

    if not matches:
        return GROQ_REFILL_INTERVAL_SECONDS

    multipliers = {"h": 3600, "m": 60, "s": 1}

    return sum(
        float(number) * multipliers[unit]
        for number, unit in matches
    )


def record_usage(
    provider,
    model,
    requests_limit=None,
    requests_remaining=None,
    requests_reset=None,
    tokens_limit=None,
    tokens_used=0
):
    timestamp = now()
    day = usage_day(provider)
    next_replenishment = None

    if provider == "groq" and requests_remaining is not None:
        seconds = parse_reset_seconds(requests_reset)
        next_replenishment = (
            datetime.now(timezone.utc)
            + timedelta(seconds=seconds)
        ).isoformat()

    with connect() as db:
        db.execute("""
            INSERT INTO usage_daily (
                provider, model, day_utc,
                requests_limit, requests_remaining,
                requests_reset, tokens_limit,
                tokens_used, updated_at,
                next_replenishment_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(provider, model, day_utc)
            DO UPDATE SET
                requests_limit = COALESCE(
                    excluded.requests_limit,
                    usage_daily.requests_limit
                ),
                requests_remaining = COALESCE(
                    excluded.requests_remaining,
                    usage_daily.requests_remaining
                ),
                requests_reset = COALESCE(
                    excluded.requests_reset,
                    usage_daily.requests_reset
                ),
                tokens_limit = COALESCE(
                    excluded.tokens_limit,
                    usage_daily.tokens_limit
                ),
                tokens_used = usage_daily.tokens_used + excluded.tokens_used,
                updated_at = excluded.updated_at,
                next_replenishment_at = COALESCE(
                    excluded.next_replenishment_at,
                    usage_daily.next_replenishment_at
                )
        """, (
            provider, model, day,
            requests_limit, requests_remaining,
            requests_reset, tokens_limit,
            tokens_used, timestamp,
            next_replenishment
        ))


def record_provider_request(
    provider,
    model,
    requests_limit=None,
    input_tokens=0,
    output_tokens=0
):
    """Record one actual provider API request for rolling RPM/TPM tracking."""
    timestamp = now()
    current_time = datetime.now(timezone.utc)
    day = usage_day(provider, current_time)

    with connect() as db:
        db.execute("""
            INSERT INTO usage_events (
                provider, model, input_tokens,
                output_tokens, created_at
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            provider, model,
            input_tokens or 0,
            output_tokens or 0,
            timestamp
        ))

        # Gemini quotas are project/model-specific and locally tracked.
        if provider == "gemini":
            if requests_limit is None:
                requests_limit = get_default_gemini_rpd(model)

            if requests_limit is not None:
                existing = db.execute("""
                    SELECT requests_remaining
                    FROM usage_daily
                    WHERE provider = ? AND model = ? AND day_utc = ?
                """, (provider, model, day)).fetchone()

                if existing and existing["requests_remaining"] is not None:
                    remaining = max(0, existing["requests_remaining"] - 1)
                else:
                    remaining = max(0, requests_limit - 1)

                db.execute("""
                    INSERT INTO usage_daily (
                        provider, model, day_utc,
                        requests_limit, requests_remaining,
                        updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(provider, model, day_utc)
                    DO UPDATE SET
                        requests_limit = excluded.requests_limit,
                        requests_remaining = excluded.requests_remaining,
                        updated_at = excluded.updated_at
                """, (
                    provider, model, day,
                    requests_limit, remaining,
                    timestamp
                ))



def get_daily_usage():
    current_time = datetime.now(timezone.utc)
    since = (current_time - timedelta(seconds=60)).isoformat()

    # Daily usage boundaries:
    # Gemini: midnight America/Los_Angeles
    # OpenRouter and Groq: midnight UTC for local tracking.
    pacific_now = current_time.astimezone(
        PACIFIC_TIMEZONE
    )
    gemini_day_start = (
        pacific_now.replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    ).astimezone(timezone.utc)

    utc_day_start = current_time.replace(
        hour=0, minute=0, second=0, microsecond=0
    )

    token_window_start = min(gemini_day_start, utc_day_start)

    with connect() as db:
        rows = db.execute("""
            SELECT u.*
            FROM usage_daily AS u
            WHERE u.day_utc = CASE
                WHEN u.provider = 'gemini' THEN ?
                ELSE ?
            END
            ORDER BY u.provider, u.model
        """, (
            pacific_now.date().isoformat(),
            utc_day_start.date().isoformat(),
        )).fetchall()

        event_rows = db.execute("""
            SELECT
                provider,
                model,
                COUNT(*) AS rpm_used,
                SUM(input_tokens) AS input_tokens,
                SUM(output_tokens) AS output_tokens
            FROM usage_events
            WHERE created_at >= ?
            GROUP BY provider, model
        """, (since,)).fetchall()

        daily_event_rows = db.execute("""
            SELECT provider, model, COUNT(*) AS rpd_events
            FROM usage_events
            WHERE created_at >= ?
            GROUP BY provider, model
        """, (utc_day_start.isoformat(),)).fetchall()

        token_event_rows = db.execute("""
            SELECT
                provider,
                model,
                input_tokens,
                output_tokens,
                created_at
            FROM usage_events
            WHERE created_at >= ?
        """, (token_window_start.isoformat(),)).fetchall()

    recent = {
        (row["provider"], row["model"]): dict(row)
        for row in event_rows
    }

    daily_events = {
        (row["provider"], row["model"]): row["rpd_events"]
        for row in daily_event_rows
    }

    daily_token_usage = {}

    for event in token_event_rows:
        provider = event["provider"]
        model = event["model"]
        key = (provider, model)

        tokens = (
            (event["input_tokens"] or 0)
            + (event["output_tokens"] or 0)
        )

        event_time = datetime.fromisoformat(event["created_at"])

        day_start = (
            gemini_day_start
            if provider == "gemini"
            else utc_day_start
        )

        if event_time >= day_start:
            daily_token_usage[key] = (
                daily_token_usage.get(key, 0) + tokens
            )

    results = []

    for row in rows:
        item = dict(row)
        provider = item["provider"]
        model = item["model"]
        key = (provider, model)

        event = recent.get(key, {})
        rpm_used = event.get("rpm_used", 0) or 0
        input_tokens = event.get("input_tokens", 0) or 0
        output_tokens = event.get("output_tokens", 0) or 0

        tpm_used = (
            input_tokens
            if provider == "gemini"
            else input_tokens + output_tokens
        )

        if provider == "openrouter" and model.endswith(":free"):
            item["rpd_used"] = daily_events.get(key, 0)
        else:
            item["rpd_used"] = (
                max(0, item["requests_limit"] - item["requests_remaining"])
                if item["requests_limit"] is not None
                and item["requests_remaining"] is not None
                else None
            )

        item["rpm_used"] = rpm_used
        item["tpm_used"] = tpm_used
        item["tpd_used"] = daily_token_usage.get(key, 0)

        # Only models in the free-plan reference table have a daily token cap.
        item["tpd_limit"] = (
            GROQ_TPD_LIMITS.get(model)
            if provider == "groq"
            else None
        )

        gemini_limits = (
            get_gemini_limits(model) if provider == "gemini" else None
        )

        if gemini_limits:
            item["rpm_limit"] = gemini_limits["rpm"]
            item["tpm_limit"] = gemini_limits["tpm"]
            item["rpd_limit"] = gemini_limits["rpd"]
            item["limit_source"] = "Free-plan reference"
        else:
            item["rpm_limit"] = (
                30 if provider == "groq" and model == "openai/gpt-oss-120b"
                else 20 if provider == "openrouter" and model.endswith(":free")
                else None
            )
            item["tpm_limit"] = item["tokens_limit"]
            item["rpd_limit"] = item["requests_limit"]
            item["limit_source"] = (
                "Provider API" if (
                    item["requests_limit"] is not None
                    or item["tokens_limit"] is not None
                )
                else "Limit unknown"
            )

        item["quota_sources"] = {
            "rpm": "Free-plan reference" if item["rpm_limit"] is not None else "Limit unknown",
            "tpm": ("Free-plan reference" if gemini_limits else "Provider API")
                if item["tpm_limit"] is not None else "Limit unknown",
            "rpd": item["limit_source"] if item["rpd_limit"] is not None else "Limit unknown",
            "tpd": "Free-plan reference" if item["tpd_limit"] is not None else "Limit unknown",
        }

        if (
            provider == "groq"
            and item["requests_remaining"] is not None
            and item["requests_limit"] is not None
        ):
            remaining = item["requests_remaining"]
            next_time = item["next_replenishment_at"]

            if next_time:
                next_time = datetime.fromisoformat(next_time)

                if current_time >= next_time:
                    intervals = int(
                        (current_time - next_time).total_seconds()
                        // GROQ_REFILL_INTERVAL_SECONDS
                    ) + 1

                    remaining = min(
                        item["requests_limit"],
                        remaining + intervals
                    )

                    next_time += timedelta(
                        seconds=intervals * GROQ_REFILL_INTERVAL_SECONDS
                    )

                if remaining >= item["requests_limit"]:
                    next_time = None

                item["next_replenishment_at"] = (
                    next_time.isoformat() if next_time else None
                )

            item["requests_remaining"] = remaining
            item["rpd_used"] = max(
                0, item["requests_limit"] - remaining
            )

        reset_at = None

        if provider == "gemini":
            next_midnight = (
                pacific_now.replace(
                    hour=0, minute=0, second=0, microsecond=0
                ) + timedelta(days=1)
            )
            reset_at = next_midnight.astimezone(timezone.utc)

        elif provider == "openrouter" and model.endswith(":free"):
            reset_at = utc_day_start + timedelta(days=1)

        if reset_at:
            seconds = max(
                0, int((reset_at - current_time).total_seconds())
            )
            hours, remainder = divmod(seconds, 3600)
            minutes, secs = divmod(remainder, 60)

            item["requests_reset"] = f"{hours}h{minutes}m{secs}s"
            item["updated_at"] = current_time.isoformat()

        results.append(item)

    return results


def record_turn_usage(provider, model, input_tokens, output_tokens):
    timestamp = now()
    day = usage_day(provider)

    with connect() as db:
        db.execute("""
            INSERT INTO usage_turns (
                provider, model, day_utc, input_tokens,
                output_tokens, total_tokens, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            provider, model, day, input_tokens,
            output_tokens, input_tokens + output_tokens, timestamp
        ))


def get_turn_usage():
    current_time = datetime.now(timezone.utc)

    pacific_now = current_time.astimezone(
        PACIFIC_TIMEZONE
    )
    gemini_day_start = pacific_now.replace(
        hour=0, minute=0, second=0, microsecond=0
    ).astimezone(timezone.utc).isoformat()

    utc_day_start = current_time.replace(
        hour=0, minute=0, second=0, microsecond=0
    ).isoformat()

    with connect() as db:
        rows = db.execute("""
            WITH event_starts AS (
                SELECT
                    provider,
                    model,
                    MIN(created_at) AS first_event
                FROM usage_events
                WHERE created_at >= CASE
                    WHEN provider = 'gemini' THEN ?
                    ELSE ?
                END
                GROUP BY provider, model
            )
            SELECT
                t.provider,
                t.model,
                COUNT(*) AS turns,
                SUM(t.input_tokens) AS input_tokens,
                SUM(t.output_tokens) AS output_tokens,
                SUM(t.total_tokens) AS total_tokens,
                ROUND(AVG(t.total_tokens)) AS average_tokens_per_turn
            FROM usage_turns AS t
            JOIN event_starts AS e
                ON e.provider = t.provider
                AND e.model = t.model
            WHERE t.created_at >= e.first_event
            GROUP BY t.provider, t.model
            ORDER BY t.provider, t.model
        """, (gemini_day_start, utc_day_start)).fetchall()

    return [dict(row) for row in rows]



def get_tool_settings():
    with connect() as db:
        rows = db.execute(
            "SELECT tool_name, enabled FROM tool_settings"
        ).fetchall()

    return {row["tool_name"]: bool(row["enabled"]) for row in rows}


def set_tools_enabled(tool_names, enabled):
    with connect() as db:
        db.executemany("""
            INSERT INTO tool_settings (tool_name, enabled, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(tool_name) DO UPDATE SET
                enabled = excluded.enabled,
                updated_at = excluded.updated_at
        """, [(name, int(enabled), now()) for name in tool_names])

    return bool(enabled)


def set_tool_enabled(tool_name, enabled):
    return set_tools_enabled([tool_name], enabled)


def get_user_preferences(db=None):
    if db is None:
        with connect() as connection:
            return get_user_preferences(connection)

    row = db.execute(
        "SELECT preferences FROM user_preferences WHERE singleton = 1"
    ).fetchone()
    return json.loads(row["preferences"]) if row else None


def set_user_preferences(preferences, db=None):
    serialized = json.dumps(
        preferences, ensure_ascii=False, sort_keys=True
    )
    if db is None:
        with connect() as connection:
            return set_user_preferences(preferences, connection)

    db.execute(
        """INSERT INTO user_preferences (singleton, preferences, updated_at)
           VALUES (1, ?, ?)
           ON CONFLICT(singleton) DO UPDATE SET
               preferences = excluded.preferences,
               updated_at = excluded.updated_at""",
        (serialized, now()),
    )


def list_workflows(db=None):
    if db is None:
        with connect() as connection:
            return list_workflows(connection)

    rows = db.execute(
            """SELECT workflow_id, version, definition, revision,
                      created_at, updated_at
               FROM workflows ORDER BY updated_at DESC, workflow_id"""
    ).fetchall()
    return [
        {
            "id": row["workflow_id"],
            "version": row["version"],
            "definition": json.loads(row["definition"]),
            "revision": row["revision"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        for row in rows
    ]


def get_workflow(workflow_id, db=None):
    if db is None:
        with connect() as connection:
            return get_workflow(workflow_id, connection)

    row = db.execute(
            """SELECT workflow_id, version, definition, revision,
                      created_at, updated_at
               FROM workflows WHERE workflow_id = ?""",
            (workflow_id,),
    ).fetchone()
    if not row:
        return None
    return {
        "id": row["workflow_id"],
        "version": row["version"],
        "definition": json.loads(row["definition"]),
        "revision": row["revision"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def save_workflow(
    workflow_id, definition, revision, expected_revision=None
):
    serialized = json.dumps(
        definition, ensure_ascii=False, sort_keys=True
    )
    timestamp = now()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if expected_revision is None:
            db.execute(
                """INSERT INTO workflows
                   (workflow_id, version, definition, revision,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    workflow_id,
                    definition["version"],
                    serialized,
                    revision,
                    timestamp,
                    timestamp,
                ),
            )
        else:
            result = db.execute(
                """UPDATE workflows SET version = ?, definition = ?,
                          revision = ?, updated_at = ?
                   WHERE workflow_id = ? AND revision = ?""",
                (
                    definition["version"],
                    serialized,
                    revision,
                    timestamp,
                    workflow_id,
                    expected_revision,
                ),
            )
            if result.rowcount != 1:
                raise ValueError("Workflow changed after it was loaded.")
    return get_workflow(workflow_id)


def replace_workflows(workflows, db=None):
    if db is None:
        with connect() as connection:
            return replace_workflows(workflows, connection)

    db.execute("DELETE FROM workflows")
    timestamp = now()
    db.executemany(
        """INSERT INTO workflows
           (workflow_id, version, definition, revision, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        [
            (
                item["id"],
                item["definition"]["version"],
                json.dumps(
                    item["definition"],
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                item["revision"],
                timestamp,
                timestamp,
            )
            for item in workflows
        ],
    )


def delete_workflow(workflow_id):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        active_run = db.execute(
            """SELECT 1 FROM workflow_runs
               WHERE workflow_id = ?
                 AND status IN (
                     'queued', 'running', 'waiting_for_approval', 'paused'
                 )
               LIMIT 1""",
            (workflow_id,),
        ).fetchone()
        if active_run:
            raise ValueError(
                "Cannot delete a workflow with a run that can still resume."
            )
        result = db.execute(
            "DELETE FROM workflows WHERE workflow_id = ?",
            (workflow_id,),
        )
    return result.rowcount > 0


def create_workflow_run(
    run_id,
    workflow_id,
    workflow_version,
    definition_snapshot,
    inputs,
    conversation_id=None,
):
    timestamp = now()
    with connect() as db:
        db.execute(
            """INSERT INTO workflow_runs
               (run_id, workflow_id, workflow_version, definition_snapshot,
                inputs, status, conversation_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?)""",
            (
                run_id,
                workflow_id,
                workflow_version,
                json.dumps(definition_snapshot, ensure_ascii=False),
                json.dumps(inputs, ensure_ascii=False),
                conversation_id,
                timestamp,
                timestamp,
            ),
        )
    return run_id


def update_workflow_run(run_id, status, current_step_id=None, error=None):
    with connect() as db:
        result = db.execute(
            """UPDATE workflow_runs
               SET status = ?, current_step_id = ?, error = ?, updated_at = ?
               WHERE run_id = ?""",
            (status, current_step_id, error, now(), run_id),
        )
    return result.rowcount > 0


def activate_workflow_run(run_id, conversation_id, execution_run_id):
    with connect() as db:
        result = db.execute(
            """UPDATE workflow_runs
               SET status = 'running', active_execution_id = ?,
                   current_step_id = NULL, error = ?, updated_at = ?
               WHERE run_id = ? AND conversation_id = ?
                 AND status IN ('queued', 'paused')""",
            (
                execution_run_id,
                None,
                now(),
                run_id,
                conversation_id,
            ),
        )
    return result.rowcount == 1


def finish_workflow_run_for_execution(
    execution_run_id, *, approved=True
):
    status = "paused" if approved else "failed"
    error = (
        "Approval completed. Resume the workflow to continue."
        if approved
        else "An approval was declined or failed."
    )
    with connect() as db:
        result = db.execute(
            """UPDATE workflow_runs
               SET status = ?, error = ?, updated_at = ?
               WHERE active_execution_id = ?
                 AND status = 'waiting_for_approval'""",
            (status, error, now(), execution_run_id),
        )
    return result.rowcount > 0


def list_workflow_runs(workflow_id, limit=20):
    with connect() as db:
        rows = db.execute(
            """SELECT run_id, workflow_id, workflow_version, status,
                      current_step_id, conversation_id, created_at,
                      updated_at, error
               FROM workflow_runs
               WHERE workflow_id = ?
               ORDER BY created_at DESC LIMIT ?""",
            (workflow_id, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def list_recent_workflow_runs(limit=50):
    with connect() as db:
        rows = db.execute(
            """SELECT run_id, workflow_id, workflow_version, status,
                      current_step_id, conversation_id, created_at,
                      updated_at, error, definition_snapshot
               FROM workflow_runs ORDER BY created_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    runs = []
    for row in rows:
        run = dict(row)
        snapshot = json.loads(run.pop("definition_snapshot"))
        run["workflow_name"] = snapshot.get("name", "Saved workflow")
        runs.append(run)
    return runs


def save_workflow_run_step(
    run_id,
    step_id,
    status,
    arguments=None,
    result=None,
    error=None,
    started_at=None,
    completed_at=None,
):
    with connect() as db:
        db.execute(
            """INSERT INTO workflow_run_steps
               (run_id, step_id, status, arguments, result, error,
                started_at, completed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(run_id, step_id) DO UPDATE SET
                   status = excluded.status,
                   arguments = excluded.arguments,
                   result = excluded.result,
                   error = excluded.error,
                   started_at = excluded.started_at,
                   completed_at = excluded.completed_at""",
            (
                run_id,
                step_id,
                status,
                json.dumps(arguments, ensure_ascii=False)
                if arguments is not None else None,
                json.dumps(result, ensure_ascii=False)
                if result is not None else None,
                error,
                started_at,
                completed_at,
            ),
        )


def get_workflow_run(run_id, db=None):
    if db is None:
        with connect() as connection:
            return get_workflow_run(run_id, connection)

    run = db.execute(
            """SELECT run_id, workflow_id, workflow_version,
                      definition_snapshot, inputs, status, current_step_id,
                      active_execution_id, conversation_id, created_at,
                      updated_at, error
               FROM workflow_runs WHERE run_id = ?""",
            (run_id,),
    ).fetchone()
    if not run:
        return None
    steps = db.execute(
            """SELECT step_id, status, arguments, result, error,
                      started_at, completed_at
               FROM workflow_run_steps WHERE run_id = ?
               ORDER BY rowid""",
            (run_id,),
    ).fetchall()
    return {
        **dict(run),
        "definition_snapshot": json.loads(run["definition_snapshot"]),
        "inputs": json.loads(run["inputs"]),
        "steps": [
            {
                **dict(step),
                "arguments": json.loads(step["arguments"])
                if step["arguments"] else None,
                "result": json.loads(step["result"])
                if step["result"] else None,
            }
            for step in steps
        ],
    }



def start_execution(run_id, conversation_id):
    """Create a durable execution record before streaming begins."""
    timestamp = now()
    with connect() as db:
        db.execute(
            """INSERT INTO execution_runs
               (run_id, conversation_id, status, created_at, updated_at, latest_seq)
               VALUES (?, ?, 'running', ?, ?, 0)""",
            (run_id, conversation_id, timestamp, timestamp),
        )
    return run_id


def append_execution_event(run_id, kind, status, step_id=None, detail=None):
    """Append one redacted execution transition and update its current status."""
    allowed_kinds = {
        "run_start", "tool_start", "tool_end", "tool_failed",
        "approval_needed", "approval_resolved", "run_completed", "run_failed",
    }
    allowed_statuses = {
        "running", "completed", "failed", "waiting_for_approval",
        "interrupted",
    }
    if kind not in allowed_kinds or status not in allowed_statuses:
        raise ValueError("Unsupported execution event.")
    safe_detail = str(detail or "").strip()[:160] or None
    safe_step = str(step_id or "").strip()[:128] or None
    timestamp = now()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT latest_seq, status FROM execution_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if not row:
            raise ValueError("Execution run not found.")
        seq = int(row["latest_seq"]) + 1
        db.execute(
            """INSERT INTO execution_events
               (run_id, seq, kind, step_id, status, detail, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (run_id, seq, kind, safe_step, status, safe_detail, timestamp),
        )
        if kind in {"tool_start", "tool_end", "tool_failed"}:
            run_status = row["status"]
        else:
            run_status = status
        db.execute(
            """UPDATE execution_runs
               SET status = ?, updated_at = ?, latest_seq = ?
               WHERE run_id = ?""",
            (run_status, timestamp, seq, run_id),
        )
    return seq


def resolve_execution_approval(run_id, *, failed=False, detail):
    """Atomically record an approval decision and derive the run's new state."""
    safe_detail = str(detail or "").strip()[:160] or None
    timestamp = now()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        run = db.execute(
            "SELECT status, latest_seq FROM execution_runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if not run or run["status"] != "waiting_for_approval":
            return None
        counts = db.execute(
            """SELECT
                   SUM(CASE WHEN kind = 'approval_needed' THEN 1 ELSE 0 END) AS needed,
                   SUM(CASE WHEN kind = 'approval_resolved' THEN 1 ELSE 0 END) AS resolved,
                   SUM(CASE WHEN kind = 'approval_resolved' AND status = 'failed'
                            THEN 1 ELSE 0 END) AS failed
               FROM execution_events WHERE run_id = ?""",
            (run_id,),
        ).fetchone()
        outstanding = max(0, int(counts["needed"] or 0) - int(counts["resolved"] or 0))
        if outstanding <= 0:
            return None
        next_status = (
            "waiting_for_approval" if outstanding > 1
            else "failed" if failed or int(counts["failed"] or 0) > 0
            else "completed"
        )
        seq = int(run["latest_seq"]) + 1
        db.execute(
            """INSERT INTO execution_events
               (run_id, seq, kind, step_id, status, detail, created_at)
               VALUES (?, ?, 'approval_resolved', NULL, ?, ?, ?)""",
            (run_id, seq, "failed" if failed else next_status, safe_detail, timestamp),
        )
        db.execute(
            """UPDATE execution_runs
               SET status = ?, updated_at = ?, latest_seq = ?
               WHERE run_id = ?""",
            (next_status, timestamp, seq, run_id),
        )
    return next_status


def get_execution(run_id, after_seq=0):
    with connect() as db:
        run = db.execute(
            """SELECT run_id, conversation_id, status, created_at,
                      updated_at, latest_seq
               FROM execution_runs WHERE run_id = ?""",
            (run_id,),
        ).fetchone()
        if not run:
            return None
        events = db.execute(
            """SELECT seq, kind, step_id, status, detail, created_at
               FROM execution_events
               WHERE run_id = ? AND seq > ?
               ORDER BY seq""",
            (run_id, max(0, int(after_seq))),
        ).fetchall()
    return {
        "protocol_version": 1,
        "run": dict(run),
        "events": [dict(event) for event in events],
    }


def get_latest_execution(conversation_id, after_seq=0):
    with connect() as db:
        run = db.execute(
            """SELECT run_id FROM execution_runs
               WHERE conversation_id = ?
               ORDER BY created_at DESC LIMIT 1""",
            (conversation_id,),
        ).fetchone()
    return get_execution(run["run_id"], after_seq) if run else None


def _decode_project_memory_title_prefix(value):
    """Decode only a bounded UTF-8 prefix during legacy title migrations."""
    if not isinstance(value, bytes):
        return None
    try:
        # The query intentionally limits this BLOB prefix to 512 bytes.
        # final=False permits a valid multibyte sequence to continue beyond
        # the prefix without misclassifying that intentional truncation.
        return codecs.getincrementaldecoder("utf-8")("strict").decode(
            value, final=False,
        )
    except UnicodeDecodeError:
        return None


HYDROGEN_QUOTA_SCHEMA_VERSION = 2
HYDROGEN_RESERVED_TTL = timedelta(minutes=10)


def _utc_datetime():
    """Single patchable UTC clock used by the Hydrogen quota ledger."""
    return datetime.now(timezone.utc)


def _ensure_hydrogen_free_quota_schema(db):
    """Migrate the quota ledger while the caller holds BEGIN IMMEDIATE.

    Legacy unsettled rows cannot prove whether dispatch occurred. They are
    migrated to unknown usage rather than being trusted as estimates.
    """
    db.execute("""
        CREATE TABLE IF NOT EXISTS hydrogen_free_quota_events (
            event_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            model_id TEXT NOT NULL DEFAULT 'gemini-4-hydrogen',
            input_tokens INTEGER,
            estimated_input_tokens INTEGER,
            created_at TEXT NOT NULL,
            settled_at TEXT,
            dispatch_started_at TEXT,
            reservation_status TEXT NOT NULL DEFAULT 'reserved',
            evidence_fingerprint TEXT,
            evidence_expires_at TEXT
        )
    """)
    columns = {
        row["name"]
        for row in db.execute(
            "PRAGMA table_info(hydrogen_free_quota_events)"
        ).fetchall()
    }
    required = {
        "model_id": "TEXT NOT NULL DEFAULT 'gemini-4-hydrogen'",
        "settled_at": "TEXT",
        "estimated_input_tokens": "INTEGER",
        "dispatch_started_at": "TEXT",
        "reservation_status": "TEXT NOT NULL DEFAULT 'unknown'",
        "evidence_fingerprint": "TEXT",
        "evidence_expires_at": "TEXT",
    }
    for name, declaration in required.items():
        if name not in columns:
            db.execute(
                f"ALTER TABLE hydrogen_free_quota_events "
                f"ADD COLUMN {name} {declaration}"
            )
    missing = {
        "event_id", "project_id", "input_tokens", "created_at",
    } - (columns | set(required))
    if missing:
        raise RuntimeError(
            "The historical Hydrogen quota ledger is missing required columns."
        )

    db.execute("""
        CREATE TABLE IF NOT EXISTS hydrogen_free_quota_schema_version (
            singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
            version INTEGER NOT NULL
        )
    """)
    version_row = db.execute(
        "SELECT version FROM hydrogen_free_quota_schema_version WHERE singleton = 1"
    ).fetchone()
    version = int(version_row["version"]) if version_row else 0
    if version > HYDROGEN_QUOTA_SCHEMA_VERSION:
        raise RuntimeError("The Hydrogen quota ledger schema is newer than this application.")
    if version < 1:
        # Prior implementations had no durable pre-dispatch/dispatched marker.
        # A pending legacy row may already have been charged; fail closed.
        db.execute("""
            UPDATE hydrogen_free_quota_events
               SET reservation_status = CASE
                   WHEN settled_at IS NOT NULL AND input_tokens IS NOT NULL
                       THEN 'settled'
                   ELSE 'unknown'
               END,
                   dispatch_started_at = CASE
                       WHEN settled_at IS NULL OR input_tokens IS NULL
                           THEN COALESCE(dispatch_started_at, created_at)
                       ELSE dispatch_started_at
                   END
        """)
        db.execute("DROP INDEX IF EXISTS idx_hydrogen_free_quota_project_time")
        db.execute(
            "CREATE INDEX idx_hydrogen_free_quota_project_time "
            "ON hydrogen_free_quota_events(project_id, model_id, created_at)"
        )
        db.execute("""
            INSERT INTO hydrogen_free_quota_schema_version(singleton, version)
            VALUES (1, 2)
            ON CONFLICT(singleton) DO UPDATE SET version = excluded.version
        """)
    elif version < HYDROGEN_QUOTA_SCHEMA_VERSION:
        db.execute(
            "UPDATE hydrogen_free_quota_schema_version SET version = ? WHERE singleton = 1",
            (HYDROGEN_QUOTA_SCHEMA_VERSION,),
        )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_hydrogen_free_quota_project_time "
        "ON hydrogen_free_quota_events(project_id, model_id, created_at)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_hydrogen_free_quota_project_state "
        "ON hydrogen_free_quota_events(project_id, model_id, reservation_status, created_at)"
    )


def init_hydrogen_free_quota_schema():
    """Serialize and atomically initialize/migrate the Hydrogen quota ledger."""
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _ensure_hydrogen_free_quota_schema(db)


def _hydrogen_quota_totals(db, project_id, model_id, minute_start,
                           day_start, *, exclude_event_id=None):
    return db.execute("""
        SELECT
            COALESCE(SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END), 0)
                AS rpm_requests,
            COALESCE(SUM(CASE WHEN created_at >= ? THEN
                CASE
                    WHEN reservation_status = 'settled'
                        THEN COALESCE(input_tokens, 0)
                    WHEN reservation_status = 'reserved'
                        THEN COALESCE(estimated_input_tokens, 0)
                    ELSE 0
                END
                ELSE 0 END), 0) AS input_tokens,
            COALESCE(SUM(CASE WHEN created_at >= ?
                AND reservation_status IN ('dispatched', 'unknown')
                THEN 1 ELSE 0 END), 0) AS unknown_input_requests,
            COALESCE(SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END), 0)
                AS daily_requests
        FROM hydrogen_free_quota_events
        WHERE project_id = ? AND model_id = ?
          AND (? IS NULL OR event_id != ?)
    """, (
        minute_start, minute_start, minute_start, day_start,
        project_id, model_id, exclude_event_id, exclude_event_id,
    )).fetchone()


def _check_hydrogen_quota_limits(row, *, estimated_input_tokens,
                                 rpm_limit, input_tpm_limit, rpd_limit):
    # Unknown RPM uses a conservative local one-request-per-minute guard.
    effective_rpm_limit = rpm_limit if rpm_limit is not None else 1
    if row["rpm_requests"] >= effective_rpm_limit:
        message = (
            "The configured Gemini Hydrogen RPM limit is exhausted."
            if rpm_limit is not None
            else "The conservative unknown-RPM one-request-per-minute pacing guard is active."
        )
        raise ValueError(message)
    if rpd_limit is not None and row["daily_requests"] >= rpd_limit:
        raise ValueError("The configured Gemini Hydrogen RPD limit is exhausted.")
    if input_tpm_limit is not None:
        if row["unknown_input_requests"]:
            raise ValueError(
                "Recent dispatched Gemini Hydrogen input usage is unknown; "
                "TPM availability cannot be verified."
            )
        if estimated_input_tokens is None:
            raise ValueError(
                "A local input estimate is required when a Hydrogen TPM limit is configured."
            )
        if row["input_tokens"] + estimated_input_tokens > input_tpm_limit:
            raise ValueError(
                "The configured Gemini Hydrogen input TPM budget would be exceeded by this request."
            )


def reserve_hydrogen_free_request(project_id, *, model_id="gemini-4-hydrogen",
                                  estimated_input_tokens=None, rpm_limit=None,
                                  input_tpm_limit=None, rpd_limit=None,
                                  evidence_snapshot=None):
    """Reserve local usage and bind it to one immutable verified evidence snapshot."""
    if not isinstance(project_id, str) or not project_id.strip():
        raise ValueError("A verified Gemini project ID is required for quota accounting.")
    if model_id != "gemini-4-hydrogen":
        raise ValueError("The Free Tier quota ledger only accepts canonical Gemini 4 Hydrogen.")
    for value in (rpm_limit, input_tpm_limit, rpd_limit):
        if value is not None and (type(value) is not int or value <= 0):
            raise ValueError("Hydrogen quota values must be positive integers or unknown.")
    if (estimated_input_tokens is not None
            and (type(estimated_input_tokens) is not int or estimated_input_tokens < 0)):
        raise ValueError("Hydrogen input estimates must be non-negative integers or unknown.")
    if input_tpm_limit is not None and estimated_input_tokens is None:
        raise ValueError("A local input estimate is required when a Hydrogen TPM limit is configured.")

    evidence_fingerprint = evidence_expires_at = None
    if evidence_snapshot is not None:
        if (getattr(evidence_snapshot, "project_id", None) != project_id
                or not isinstance(getattr(evidence_snapshot, "fingerprint", None), str)
                or not re.fullmatch(r"[a-f0-9]{64}", evidence_snapshot.fingerprint)
                or not isinstance(getattr(evidence_snapshot, "expires_at", None), str)):
            raise ValueError("The Hydrogen reservation evidence snapshot is invalid.")
        try:
            parsed_expiry = datetime.fromisoformat(evidence_snapshot.expires_at)
            if parsed_expiry.tzinfo is None or parsed_expiry.utcoffset() is None:
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            raise ValueError("The Hydrogen reservation evidence expiry is invalid.") from None
        evidence_fingerprint = evidence_snapshot.fingerprint
        evidence_expires_at = parsed_expiry.astimezone(timezone.utc).isoformat()

    event_id = uuid.uuid4().hex
    pacific = PACIFIC_TIMEZONE
    with connect() as db:
        # DDL, schema inspection and every accounting decision are serialized.
        db.execute("BEGIN IMMEDIATE")
        _ensure_hydrogen_free_quota_schema(db)
        current = _utc_datetime()
        minute_start = (current - timedelta(minutes=1)).isoformat()
        today = current.astimezone(pacific).date()
        day_start = datetime(
            today.year, today.month, today.day, tzinfo=pacific
        ).astimezone(timezone.utc).isoformat()

        # A reserved row is provably pre-dispatch because the durable dispatch
        # marker is written before calling the SDK. It is safe to retire an
        # abandoned pre-dispatch reservation after the bounded reservation TTL.
        stale_before = (current - HYDROGEN_RESERVED_TTL).isoformat()
        db.execute("""
            DELETE FROM hydrogen_free_quota_events
             WHERE reservation_status = 'reserved' AND created_at < ?
        """, (stale_before,))

        row = _hydrogen_quota_totals(
            db, project_id, model_id, minute_start, day_start,
        )
        _check_hydrogen_quota_limits(
            row, estimated_input_tokens=estimated_input_tokens,
            rpm_limit=rpm_limit, input_tpm_limit=input_tpm_limit,
            rpd_limit=rpd_limit,
        )
        db.execute("""
            INSERT INTO hydrogen_free_quota_events(
                event_id, project_id, model_id, input_tokens,
                estimated_input_tokens, created_at, settled_at,
                dispatch_started_at, reservation_status,
                evidence_fingerprint, evidence_expires_at
            )
            VALUES (?, ?, ?, NULL, ?, ?, NULL, NULL, 'reserved', ?, ?)
        """, (
            event_id, project_id, model_id, estimated_input_tokens,
            current.isoformat(), evidence_fingerprint, evidence_expires_at,
        ))
    return event_id


def dispatch_hydrogen_free_request(event_id, *, rpm_limit=None,
                                   input_tpm_limit=None, rpd_limit=None,
                                   evidence_snapshot=None):
    """Validate bound evidence and mark dispatch after acquiring the SQLite writer lock.

    Evidence validation is local and bounded; this function performs no Google
    network, credential refresh, filesystem, or provider operation.
    """
    if not isinstance(event_id, str) or not re.fullmatch(r"[a-f0-9]{32}", event_id):
        raise ValueError("Invalid Hydrogen quota reservation identifier.")
    for value in (rpm_limit, input_tpm_limit, rpd_limit):
        if value is not None and (type(value) is not int or value <= 0):
            raise ValueError("Hydrogen quota values must be positive integers or unknown.")

    # Import the pure validator before opening the writer transaction. The
    # function body itself is local-only; even module loading must not extend
    # the time SQLite holds its writer lock.
    from gemini_hydrogen_free import validate_dispatch_evidence_snapshot

    pacific = PACIFIC_TIMEZONE
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _ensure_hydrogen_free_quota_schema(db)
        # Clock capture deliberately occurs after BEGIN IMMEDIATE has acquired
        # the writer lock; lock wait time is part of evidence freshness.
        current = _utc_datetime()
        row = db.execute("""
            SELECT project_id, model_id, estimated_input_tokens,
                   reservation_status, created_at,
                   evidence_fingerprint, evidence_expires_at
              FROM hydrogen_free_quota_events
             WHERE event_id = ?
        """, (event_id,)).fetchone()
        if row is None or row["reservation_status"] != "reserved":
            raise ValueError("Hydrogen quota reservation is missing or no longer dispatchable.")
        reserved_at = datetime.fromisoformat(row["created_at"])
        if current - reserved_at > HYDROGEN_RESERVED_TTL:
            raise ValueError("Hydrogen quota reservation expired before provider dispatch.")

        # Every adapter-created reservation must be bound to the exact snapshot
        # whose hash was durably stored before the lock was acquired.
        if row["evidence_fingerprint"] is not None:
            if (evidence_snapshot is None
                    or getattr(evidence_snapshot, "fingerprint", None) != row["evidence_fingerprint"]
                    or getattr(evidence_snapshot, "expires_at", None) is None
                    or datetime.fromisoformat(evidence_snapshot.expires_at).astimezone(timezone.utc).isoformat()
                       != row["evidence_expires_at"]):
                raise ValueError("Hydrogen dispatch evidence no longer matches its reservation.")
            # This helper only parses local environment values and timestamps.
            # It must never make Google/provider requests while the writer lock is held.
            dispatch_quota = validate_dispatch_evidence_snapshot(
                evidence_snapshot, row["project_id"], current,
            )
            if any(dispatch_quota.get(name) != value for name, value in (
                    ("rpm", rpm_limit), ("input_tpm", input_tpm_limit), ("rpd", rpd_limit))):
                raise ValueError("Hydrogen quota evidence differs from the limits reserved for this hop.")
        elif evidence_snapshot is not None:
            raise ValueError("Hydrogen dispatch evidence was not bound to this reservation.")

        minute_start = (current - timedelta(minutes=1)).isoformat()
        today = current.astimezone(pacific).date()
        day_start = datetime(
            today.year, today.month, today.day, tzinfo=pacific
        ).astimezone(timezone.utc).isoformat()
        totals = _hydrogen_quota_totals(
            db, row["project_id"], row["model_id"], minute_start, day_start,
            exclude_event_id=event_id,
        )
        _check_hydrogen_quota_limits(
            totals, estimated_input_tokens=row["estimated_input_tokens"],
            rpm_limit=rpm_limit, input_tpm_limit=input_tpm_limit,
            rpd_limit=rpd_limit,
        )
        # Re-check at the point of state transition, still after the writer
        # lock, so no intervening local mutation can authorize a stale marker.
        if row["evidence_fingerprint"] is not None:
            validate_dispatch_evidence_snapshot(evidence_snapshot, row["project_id"], current)
        result = db.execute("""
            UPDATE hydrogen_free_quota_events
               SET reservation_status = 'dispatched',
                   dispatch_started_at = ?, created_at = ?
             WHERE event_id = ? AND reservation_status = 'reserved'
        """, (current.isoformat(), current.isoformat(), event_id))
        if result.rowcount != 1:
            raise ValueError("Hydrogen quota reservation changed before dispatch.")
        # The marker is still provisional until this transaction commits. A
        # final local clock/environment check makes expiry or mutation during
        # the UPDATE itself roll the marker back before it can become durable.
        if row["evidence_fingerprint"] is not None:
            validate_dispatch_evidence_snapshot(
                evidence_snapshot, row["project_id"], _utc_datetime(),
            )



def settle_hydrogen_free_request(event_id, input_tokens):
    """Persist provider usage, or retain an explicit dispatched-unknown state.

    A later authoritative usage report may resolve one previously unknown
    dispatch exactly once. Estimates are never promoted to actual usage.
    """
    if not isinstance(event_id, str) or not re.fullmatch(r"[a-f0-9]{32}", event_id):
        raise ValueError("Invalid Hydrogen quota reservation identifier.")
    if input_tokens is not None and (type(input_tokens) is not int or input_tokens < 0):
        raise ValueError("Provider-reported input usage must be a non-negative integer or unknown.")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _ensure_hydrogen_free_quota_schema(db)
        row = db.execute("""
            SELECT reservation_status, input_tokens, settled_at
              FROM hydrogen_free_quota_events
             WHERE event_id = ?
        """, (event_id,)).fetchone()
        if row is None:
            raise ValueError("Hydrogen quota reservation was missing or already settled.")
        status = row["reservation_status"]
        resolving_unknown = status == "unknown" and row["input_tokens"] is None
        if status != "dispatched" and not (
                resolving_unknown and input_tokens is not None):
            raise ValueError("Hydrogen quota reservation was missing or already settled.")
        next_status = "unknown" if input_tokens is None else "settled"
        result = db.execute("""
            UPDATE hydrogen_free_quota_events
               SET input_tokens = ?, reservation_status = ?, settled_at = ?
             WHERE event_id = ? AND reservation_status = ?
        """, (
            input_tokens, next_status, now(), event_id, status,
        ))
        if result.rowcount != 1:
            raise ValueError("Hydrogen quota reservation changed during settlement.")


def release_hydrogen_free_request(event_id):
    """Remove only a reservation that is durably known not to be dispatched."""
    if not isinstance(event_id, str) or not re.fullmatch(r"[a-f0-9]{32}", event_id):
        raise ValueError("Invalid Hydrogen quota reservation identifier.")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        _ensure_hydrogen_free_quota_schema(db)
        result = db.execute("""
            DELETE FROM hydrogen_free_quota_events
             WHERE event_id = ? AND reservation_status = 'reserved'
        """, (event_id,))
        if result.rowcount != 1:
            raise ValueError("Hydrogen quota reservation was missing, dispatched, or already settled.")

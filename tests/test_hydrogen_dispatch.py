import hashlib
from concurrent.futures import ThreadPoolExecutor

import pytest

import storage
from hydrogen_dispatch import (
    HydrogenDispatchCancelled,
    reserve_hydrogen_dispatch,
    wait_for_hydrogen_dispatch,
)


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "dispatch.sqlite3")
    storage.init_db()
    yield


def test_reservations_enforce_sixty_seconds(database):
    assert reserve_hydrogen_dispatch("key-a", now=1000) == 0
    assert reserve_hydrogen_dispatch("key-a", now=1000) == 60
    assert reserve_hydrogen_dispatch("key-a", now=1059) == 1
    assert reserve_hydrogen_dispatch("key-a", now=1060) == 0


def test_keys_have_independent_schedules(database):
    assert reserve_hydrogen_dispatch("key-a", now=1000) == 0
    assert reserve_hydrogen_dispatch("key-b", now=1000) == 0
    assert reserve_hydrogen_dispatch("key-a", now=1001) == 59


def test_only_fingerprint_is_persisted(database):
    key = "never-store-this-api-key"
    reserve_hydrogen_dispatch(key, now=1000)
    with storage.connect() as db:
        rows = db.execute(
            "SELECT key_fingerprint FROM hydrogen_dispatch_pacing"
        ).fetchall()
    assert [row["key_fingerprint"] for row in rows] == [
        hashlib.sha256(key.encode()).hexdigest()
    ]
    assert key not in repr(rows)


def test_reservation_survives_reopening_database(database):
    assert reserve_hydrogen_dispatch("key-a", now=1000) == 0
    # Each reservation opens a fresh SQLite connection.
    assert reserve_hydrogen_dispatch("key-a", now=1010) == 50


def test_concurrent_sessions_cannot_reserve_same_slot(database):
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(
            lambda _: reserve_hydrogen_dispatch("shared-key", now=2000),
            range(2),
        ))
    assert sorted(results) == [0, 60]


def test_wait_rechecks_after_sleep(database):
    clock = [3000.0]
    assert reserve_hydrogen_dispatch("key-a", now=clock[0]) == 0

    def advance(seconds):
        clock[0] += seconds

    wait_for_hydrogen_dispatch(
        "key-a", clock=lambda: clock[0], sleep=advance,
    )
    assert clock[0] >= 3060.0


def test_cancellation_during_wait_preserves_reserved_slot(database):
    clock = [4000.0]
    cancelled = [False]
    assert reserve_hydrogen_dispatch("key-a", now=clock[0]) == 0

    def cancel_after_one_poll(_seconds):
        cancelled[0] = True

    with pytest.raises(HydrogenDispatchCancelled):
        wait_for_hydrogen_dispatch(
            "key-a", clock=lambda: clock[0],
            sleep=cancel_after_one_poll,
            cancelled=lambda: cancelled[0],
        )
    assert reserve_hydrogen_dispatch("key-a", now=4001) == 59


def test_adapter_gates_immediately_before_sdk_dispatch(monkeypatch):
    from types import SimpleNamespace
    from gemini_hydrogen_free import GeminiHydrogenFreeAdapter

    events = []

    class FakeInteractions:
        def create(self, **kwargs):
            events.append("sdk-dispatch")
            raise RuntimeError("mock provider failure")

    adapter = GeminiHydrogenFreeAdapter(
        "mock-key",
        client=SimpleNamespace(interactions=FakeInteractions()),
        initial_verification=True,
        public_source_verifier=lambda: True,
        dispatch_gate=lambda key, **kwargs: events.append("persistent-gate"),
    )

    with pytest.raises(Exception):
        adapter.create(
            model="gemini-4-hydrogen",
            messages=[{"role": "user", "content": "synthetic test input"}],
            tools=[],
        )

    assert events == ["persistent-gate", "sdk-dispatch"]

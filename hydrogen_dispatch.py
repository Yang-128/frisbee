"""Persistent, cross-session pacing for Gemini Hydrogen dispatches."""
from __future__ import annotations

import hashlib
import time

from storage import connect


class HydrogenDispatchCancelled(Exception):
    """Raised when a coding run is cancelled while waiting to dispatch."""


def reserve_hydrogen_dispatch(api_key, *, now=None, interval_seconds=60.0):
    if not isinstance(api_key, str) or not api_key:
        raise ValueError("Gemini API key is unavailable.")
    if not isinstance(interval_seconds, (int, float)) or interval_seconds <= 0:
        raise ValueError("Invalid Hydrogen dispatch interval.")

    fingerprint = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
    current = float(time.time() if now is None else now)

    db = connect()
    try:
        # Serializes competing sessions. The transaction is never held during sleep.
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT last_reserved_at FROM hydrogen_dispatch_pacing "
            "WHERE key_fingerprint = ?",
            (fingerprint,),
        ).fetchone()

        if row is not None:
            remaining = float(interval_seconds) - (current - row["last_reserved_at"])
            if remaining > 0:
                db.rollback()
                return remaining

        db.execute(
            """INSERT INTO hydrogen_dispatch_pacing
                   (key_fingerprint, last_reserved_at)
               VALUES (?, ?)
               ON CONFLICT(key_fingerprint) DO UPDATE SET
                   last_reserved_at = excluded.last_reserved_at""",
            (fingerprint, current),
        )
        db.commit()
        return 0.0
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def wait_for_hydrogen_dispatch(
    api_key, *, cancelled=lambda: False, sleep=time.sleep,
    clock=time.time, interval_seconds=60.0, poll_interval=0.25,
):
    while True:
        if cancelled():
            raise HydrogenDispatchCancelled()
        remaining = reserve_hydrogen_dispatch(
            api_key, now=clock(), interval_seconds=interval_seconds,
        )
        if remaining <= 0:
            return
        sleep(min(remaining, poll_interval))

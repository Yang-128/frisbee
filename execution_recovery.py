"""Conservative recovery boundaries for interrupted chat executions."""

import re


_MUTATING_TOOL_HINT = re.compile(
    r"(?:^|_)(?:create|update|delete|send|write|modify|move|rename|"
    r"upload|download|propose|draft|append|remove|complete|cancel|approve|"
    r"apply|archive|insert|publish|post|set|mark|restore|share|import)(?:_|$)",
    re.IGNORECASE,
)


def is_potentially_mutating_tool(tool_name: str) -> bool:
    """Classify likely external writes conservatively from the registered name."""
    return bool(
        isinstance(tool_name, str)
        and tool_name
        and _MUTATING_TOOL_HINT.search(tool_name)
    )


def recovery_write_boundary(events):
    """Identify completed and uncertain writes from ordered tool lifecycle events."""
    starts = {}
    completed = set()
    uncertain = set()

    for event in events or []:
        kind = event.get("kind")
        step_id = event.get("step_id")
        detail = event.get("detail") or ""
        if not step_id or not is_potentially_mutating_tool(detail):
            continue
        if kind == "tool_start":
            starts[step_id] = detail
        elif kind == "tool_end":
            tool_name = starts.pop(step_id, detail)
            completed.add(tool_name)
            uncertain.discard(tool_name)
        elif kind == "tool_failed":
            tool_name = starts.pop(step_id, detail)
            uncertain.add(tool_name)

    for tool_name in starts.values():
        uncertain.add(tool_name)

    uncertain.difference_update(completed)
    return {
        "completed": sorted(completed),
        "uncertain": sorted(uncertain),
        "blocked_tools": sorted(completed | uncertain),
    }


def recovery_matches_latest_turn(candidate, latest_user_message):
    """Only resume when no newer user turn intervened after this run."""
    if not isinstance(candidate, dict) or not isinstance(latest_user_message, dict):
        return False
    run = candidate.get("run") or {}
    return (
        isinstance(run.get("origin_message_id"), int)
        and run.get("origin_message_id") == latest_user_message.get("id")
    )


def recovery_system_instruction(original_request, run, events):
    """Build a bounded recovery instruction without copying event payloads."""
    boundary = recovery_write_boundary(events)
    completed = ", ".join(boundary["completed"]) or "none recorded"
    uncertain = ", ".join(boundary["uncertain"]) or "none recorded"
    status = str(run.get("status", "interrupted"))

    return (
        "RECOVERY MODE: Continue the user's original task, do not treat the "
        "short continuation as a new standalone request.\n"
        f"Original task: {str(original_request or '')[:6000]}\n"
        f"Previous execution state: {status}.\n"
        f"External write tools confirmed completed: {completed}.\n"
        f"External write tools with uncertain outcomes: {uncertain}.\n"
        "Do not repeat any completed or uncertain external write. Reconcile "
        "uncertain outcomes only with read-only retrieval tools. If the current "
        "state cannot be verified safely, explain the uncertainty and ask for "
        "the minimum necessary user direction. Keep the existing approval "
        "boundary for all new external writes. Resume remaining read-only and "
        "non-duplicating work, and provide the actual result or a precise blocker."
    )

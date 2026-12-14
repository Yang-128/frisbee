"""Token-efficient tool loading with conservative automatic fallback."""

import re

from apps import APP_DEFINITIONS, app_id_for_tool


EXPAND_TOOL_NAME = "request_apps"

EXPAND_TOOL = {
    "type": "function",
    "function": {
        "name": EXPAND_TOOL_NAME,
        "description": (
            "Load additional apps needed to complete the user's request. "
            "Call this before attempting a capability that is not available. "
            "Loading an app does not authorize external changes."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "apps": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": [*APP_DEFINITIONS, "all"],
                    },
                    "description": "; ".join(
                        f"{app_id}: {definition['description']}"
                        for app_id, definition in APP_DEFINITIONS.items()
                    ),
                }
            },
            "required": ["apps"],
        },
    },
}


def tool_name(tool):
    return tool["function"]["name"]


PATTERNS = {
    "gmail": (
        r"\b(?:emails?|gmail|inbox|unread mail|"
        r"mailbox|email thread)\b"
    ),
    "google_calendar": (
        r"\b(?:calendar|schedule|events?|appointments?|"
        r"meetings?|rehearsals?|reschedule)\b"
    ),
    "google_tasks": (
        r"\b(?:google tasks|tasks?|to-do|todo|"
        r"checklist|reminders?)\b"
    ),
    "web": (
        r"\b(?:web|online|internet|browse|"
        r"look up|latest|up-to-date|current news|"
        r"search for sources)\b|https?://"
    ),
    "local_files": (
        r"\b(?:files?|folders?|directories|"
        r"on my mac|local documents?|"
        r"on my computer)\b"
    ),
    "documents": (
        r"\b(?:pdf|docx|xlsx|pptx|spreadsheet|"
        r"word document|powerpoint|"
        r"create a document|generate a document)\b"
    ),
    "writing": (
        r"\b(?:summari[sz]e|summary|draft text|"
        r"draft a|compose a draft|write a draft)\b"
    ),
    "conversation_memory": (
        r"\b(?:previous conversation|past conversations?|"
        r"chat history|earlier conversation|"
        r"remember when|we discussed)\b"
    ),
    "system": (
        r"\b(?:current time|what time is it|"
        r"what day is it|current date|"
        r"system information|disk space|"
        r"battery status)\b"
    ),
}


GENERAL_START = re.compile(
    r"^(?:please\s+)?(?:explain|define|"
    r"teach me|solve|calculate|simplify|"
    r"derive|prove|translate|"
    r"write (?:a |an )?(?:python |java |javascript )?"
    r"(?:function|program|code))\b",
    re.I,
)

GREETING_ONLY = re.compile(
    r"^(?:hi|hello|hey|hiya|good morning|good afternoon|good evening|"
    r"thanks|thank you|how are you)[!?.\s]*$",
    re.I,
)

GENERAL_QUESTION = re.compile(
    r"^(?:what is|what are|who is|who are|why is|why are|why does|"
    r"how does|how do|where is|when did|define|explain briefly|"
    r"tell me about)\b",
    re.I,
)

CONTEXTUAL_CONTINUATION = re.compile(
    r"^(?:complete it|finish it|continue|go ahead|do it|please do|"
    r"proceed|yes|sure|that works|carry on|keep going|finish this|"
    r"continue with it)[.!?\s]*$",
    re.I,
)


CALCULATION_HINT = re.compile(
    r"\\b(?:calculate|percentage|unit conversion|sum of|average of|"
    r"group(?:ed)? totals|group by|convert [+-]?\\d)\\b",
    re.I,
)

EXTERNAL_HINT = re.compile(
    r"\b(?:my|our|today|tomorrow|yesterday|"
    r"currently|current|recent|latest|"
    r"right now|this week|last week|"
    r"attached|previous|earlier|"
    r"that one|this one|verify|research|"
    r"find|check|retrieve|download|"
    r"send|update|delete|remember)\b",
    re.I,
)


def is_contextual_continuation(message):
    return bool(
        isinstance(message, str)
        and CONTEXTUAL_CONTINUATION.fullmatch(" ".join(message.split()))
    )


def required_apps_for_continuation(
    message,
    previous_request,
    registry,
    *,
    previous_has_images=False,
):
    """Recover the previous task's app scope for a short continuation."""
    if not is_contextual_continuation(message):
        return None
    if not isinstance(previous_request, str) or not previous_request.strip():
        return None
    previous_tools, _ = select_initial_tools(
        previous_request,
        registry,
        has_images=previous_has_images,
    )
    selected = sorted({
        app_id_for_tool(tool_name(tool))
        for tool in previous_tools
        if tool_name(tool) != EXPAND_TOOL_NAME
    })
    return selected or None


def should_skip_tool_registry(
    message,
    *,
    has_images=False,
    daily_digest=False,
    required_apps=None,
):
    """Return true only for deterministic no-tool requests."""
    if required_apps is not None or has_images or daily_digest:
        return False
    text = " ".join(str(message or "").lower().split())
    if GREETING_ONLY.fullmatch(text):
        return True
    if CALCULATION_HINT.search(text):
        return False
    selected_apps = any(
        re.search(pattern, text, re.I)
        for pattern in PATTERNS.values()
    )
    if selected_apps:
        return False
    return bool(
        (GENERAL_START.search(text) or GENERAL_QUESTION.search(text))
        and not EXTERNAL_HINT.search(text)
    )


def scoped_tools(selected, registry):
    selected_names = {
        tool_name(tool)
        for tool in selected
        if tool_name(tool) != EXPAND_TOOL_NAME
    }

    result = [
        tool for tool in registry
        if tool_name(tool) in selected_names
    ]

    if len(result) < len(registry):
        result.append(EXPAND_TOOL)

    return result


def select_initial_apps(
    message,
    registry,
    *,
    has_images=False,
    daily_digest=False,
    required_apps=None,
):
    registry = list(registry)
    text = " ".join(message.lower().split())
    available_apps = {
        app_id_for_tool(tool_name(tool))
        for tool in registry
    }

    if not registry:
        return [], "full"

    if required_apps is not None:
        selected = set(required_apps)
        if not selected or not selected.issubset(available_apps):
            raise ValueError("A required workflow app is unavailable.")
        return sorted(selected), "workflow"

    if daily_digest:
        return (["gmail"] if "gmail" in available_apps else []), "digest"

    # Image-dependent intent may not be apparent from text.
    if has_images:
        return sorted(available_apps), "full"

    if GREETING_ONLY.fullmatch(text):
        return [], "general"

    selected_apps = {
        app_id for app_id, pattern in PATTERNS.items()
        if re.search(pattern, text, re.I)
    }

    if "mcp_calculate_decimal" in {tool_name(tool) for tool in registry} and re.search(
        r"\b(?:calculate|percentage|unit conversion|sum of|average of|group(?:ed)? totals|group by|convert [+-]?\d)\b", text, re.I
    ):
        selected_apps.add("calculations")

    # General questions receive no tool definitions only when
    # there are no obvious external-data requirements.
    if not selected_apps:
        if (
            (GENERAL_START.search(text) or GENERAL_QUESTION.search(text))
            and not EXTERNAL_HINT.search(text)
        ):
            return [], "general"

        # Short follow-ups and ambiguous requests get full access.
        return sorted(available_apps), "full"

    if "google_calendar" in selected_apps and re.search(
        r"\b(?:schedule|agenda|availability)\b", text
    ):
        selected_apps.add("google_tasks")

    selected_apps.intersection_update(available_apps)

    if not selected_apps:
        return sorted(available_apps), "full"
    if selected_apps == available_apps:
        return sorted(selected_apps), "full"
    return sorted(selected_apps), "scoped"


def select_initial_tools(
    message,
    registry,
    *,
    has_images=False,
    daily_digest=False,
    required_apps=None,
):
    registry = list(registry)
    if not registry:
        return [], "full"

    selected_apps, scope = select_initial_apps(
        message,
        registry,
        has_images=has_images,
        daily_digest=daily_digest,
        required_apps=required_apps,
    )
    if scope == "general":
        return [], scope
    if scope == "full":
        return registry, scope

    selected = [
        tool for tool in registry
        if app_id_for_tool(tool_name(tool)) in selected_apps
    ]

    text = " ".join(message.lower().split())
    # A read-only Gmail request selects the app, but doesn't expose sending.
    if "gmail" in selected_apps and not re.search(
        r"\b(?:send|reply|forward|draft|compose|prepare)\b",
        text,
    ):
        selected = [
            tool for tool in selected
            if tool_name(tool) != "mcp_send_gmail_message"
        ]

    if daily_digest:
        selected = [
            tool for tool in selected
            if tool_name(tool) != "mcp_send_gmail_message"
        ]

    if scope == "digest":
        return selected, scope
    if len(selected) == len(registry):
        return registry, "full"
    return scoped_tools(selected, registry), "scoped"


def expand_apps(active, registry, apps, allowed_apps=None):
    if not isinstance(apps, list):
        raise ValueError("apps must be a list")

    available_apps = {
        app_id_for_tool(tool_name(tool))
        for tool in registry
    }

    if not apps or any(
        not isinstance(app, str)
        or app not in {*available_apps, "all"}
        for app in apps
    ):
        raise ValueError("Unknown app")

    if allowed_apps is not None and (
        "all" in apps or not set(apps).issubset(set(allowed_apps))
    ):
        raise ValueError("App is outside the saved workflow.")

    if "all" in apps:
        return list(registry)

    names = {
        tool_name(tool) for tool in active
        if tool_name(tool) != EXPAND_TOOL_NAME
    }

    names.update(
        tool_name(tool)
        for tool in registry
        if app_id_for_tool(tool_name(tool)) in apps
    )

    selected = [
        tool for tool in registry
        if tool_name(tool) in names
    ]

    return scoped_tools(selected, registry)

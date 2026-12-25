import time
import threading
from mcp_client import list_mcp_tools, call_mcp_tool
from apps import get_app_owned_tool_definitions

MCP_CACHE_TTL = 60
_mcp_tools_cache = None
_mcp_tools_cache_time = 0
_mcp_refresh_lock = threading.Lock()


TOOL_DEFINITIONS = get_app_owned_tool_definitions()

def get_all_tool_definitions():
    global _mcp_tools_cache, _mcp_tools_cache_time

    with _mcp_refresh_lock:
        if _mcp_tools_cache is None or time.monotonic() - _mcp_tools_cache_time > MCP_CACHE_TTL:
            try:
                _mcp_tools_cache = list_mcp_tools()
                _mcp_tools_cache_time = time.monotonic()
            except Exception as error:
                print(f"MCP discovery warning: {error}")
        cached = list(_mcp_tools_cache or [])

    return list(TOOL_DEFINITIONS) + cached


def _execute_app_tool(name, arguments, provider=None, model=None):
    if name not in {"app_summarize_text", "app_draft_text"}:
        raise ValueError(f"Unknown app capability: {name}")

    text = (
        arguments.get("text", "")
        if name == "app_summarize_text"
        else arguments.get("source", "")
    )
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Source text is required.")
    if len(text) > 32000:
        raise ValueError("Source text is too large.")

    from providers import get_provider_client, get_provider_model, is_free_model

    provider = provider or "gemini"
    model = model or get_provider_model(provider)
    if not is_free_model(provider, model):
        raise ValueError("Frisbee currently supports zero-cost Free Tier models only.")
    if name == "app_summarize_text":
        focus = arguments.get("focus", "")
        instructions = (
            "Summarize the source accurately. Preserve important facts, "
            "dates, decisions, and constraints. Do not invent details."
        )
        if focus:
            instructions += f" Focus on: {focus}"
        user_content = text
    else:
        instructions = (
            "Draft text from the source material according to the user's "
            "instructions. Do not send, publish, or claim to have performed "
            "an external action."
        )
        instructions += f"\n\nInstructions: {arguments['instructions']}"
        if arguments.get("audience"):
            instructions += f"\nAudience: {arguments['audience']}"
        if arguments.get("tone"):
            instructions += f"\nTone: {arguments['tone']}"
        user_content = text

    from gemini_policy import require_general_gemini_policy
    require_general_gemini_policy(provider, model)

    response = get_provider_client(provider).chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": instructions},
            {"role": "user", "content": user_content},
        ],
        temperature=0.2,
    )
    content = response.choices[0].message.content
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("The selected model returned no text.")

    usage = getattr(response, "usage", None)
    if usage:
        input_tokens = int(
            getattr(usage, "prompt_tokens", 0)
            or getattr(usage, "input_tokens", 0)
            or 0
        )
        output_tokens = int(
            getattr(usage, "completion_tokens", 0)
            or getattr(usage, "output_tokens", 0)
            or 0
        )
        try:
            from storage import record_provider_request, record_usage

            record_usage(
                provider,
                model,
                tokens_used=input_tokens + output_tokens,
            )
            record_provider_request(
                provider,
                model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
        except Exception as error:
            print(
                f"[APP CAPABILITY] Usage update failed: {type(error).__name__}",
                flush=True,
            )
    return content.strip()


def execute_tool(name, arguments, *, provider=None, model=None):
    if name.startswith("app_"):
        return _execute_app_tool(name, arguments, provider, model)
    if name.startswith("mcp_"):
        return call_mcp_tool(name[4:], arguments)

    raise ValueError(f"Unknown tool: {name}")

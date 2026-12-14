"""Model-aware reasoning controls for OpenAI-compatible providers.

Only provider/model pairs with an explicit capability declaration receive
provider-specific reasoning parameters. Unknown models fail closed.
"""

import re


REASONING_EFFORTS = (
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)
AUTO_REASONING = "auto"
ALL_REASONING_EFFORTS = ("none", *REASONING_EFFORTS)
_DYNAMIC_MODEL_CAPABILITIES = {}

# This table is intentionally exact: display names and gateway model aliases do
# not establish that a provider accepts Meta's reasoning_effort parameter.
MODEL_REASONING_CAPABILITIES = {
    ("meta", "muse-ember-1.1"): REASONING_EFFORTS,
    ("meta", "muse-ember-1.0"): REASONING_EFFORTS,
    ("meta", "muse-wonder-1.0"): REASONING_EFFORTS,
    ("meta", "muse-spark-1.3"): REASONING_EFFORTS,
}


def clear_reasoning_capabilities(provider: str) -> None:
    """Discard previously advertised dynamic controls for one provider."""
    for key in [
        key for key in _DYNAMIC_MODEL_CAPABILITIES
        if key[0] == provider
    ]:
        _DYNAMIC_MODEL_CAPABILITIES.pop(key, None)


def register_reasoning_capability(
    provider: str,
    model: str,
    supported_efforts,
    *,
    default_effort: str | None = None,
    mandatory: bool = False,
) -> None:
    """Cache live catalog capabilities for a provider/model pair."""
    if provider != "openrouter" or not isinstance(model, str) or not model:
        return
    if not isinstance(supported_efforts, list):
        return
    efforts = tuple(
        effort for effort in ALL_REASONING_EFFORTS
        if effort in supported_efforts
    )
    if not efforts:
        return
    if mandatory:
        efforts = tuple(effort for effort in efforts if effort != "none")
    if not efforts:
        return
    _DYNAMIC_MODEL_CAPABILITIES[(provider, model)] = {
        "parameter": "reasoning.effort",
        "mode": "manual_or_auto",
        "efforts": list(efforts),
        "default": default_effort if default_effort in efforts else "medium",
        "auto_default": "medium",
        "mandatory": bool(mandatory),
    }


def reasoning_capabilities(provider: str, model: str) -> dict | None:
    """Return verified manual reasoning options for this exact route."""
    if not isinstance(provider, str) or not isinstance(model, str):
        return None
    dynamic = _DYNAMIC_MODEL_CAPABILITIES.get((provider, model))
    if dynamic:
        return dict(dynamic)
    efforts = MODEL_REASONING_CAPABILITIES.get((provider, model))
    if not efforts:
        return None
    return {
        "parameter": "reasoning_effort",
        "mode": "manual_or_auto",
        "efforts": list(efforts),
        "default": "max" if model.startswith("muse-ember") else "high",
        "auto_default": "medium",
        "mandatory": True,
    }


_GREETING = re.compile(
    r"^(?:hi|hello|hey|hiya|good morning|good afternoon|good evening|"
    r"thanks|thank you|how are you|what's up)[!?.\s]*$",
    re.IGNORECASE,
)
_HIGH_COMPLEXITY = re.compile(
    r"\b(?:architect(?:ure)?|comprehensive|deep dive|debug|diagnos(?:e|is)|"
    r"hard problem|multi[- ]step|optimi[sz]e|proof|prove|refactor|"
    r"security|threat model|root cause|independent review|"
    r"adversarial|implementation plan|compare and evaluate)\b",
    re.IGNORECASE,
)
_SIMPLE = re.compile(
    r"^(?:what is|what's|who is|who's|when is|where is|define|explain briefly|"
    r"translate|calculate|convert|how do you say)\b",
    re.IGNORECASE,
)
_EXPLICIT_DEEP = re.compile(
    r"\b(?:maximum reasoning|deepest reasoning|use max(?:imum)? effort|"
    r"think as deeply as possible|xhigh effort)\b",
    re.IGNORECASE,
)


def choose_auto_reasoning_effort(
    message: str,
    *,
    has_images: bool = False,
    has_document: bool = False,
) -> str:
    """Choose a conservative task-aware effort; never auto-select max."""
    text = " ".join(str(message or "").split())
    if _GREETING.fullmatch(text):
        return "minimal"
    if _EXPLICIT_DEEP.search(text):
        return "xhigh"
    words = text.split()
    if (
        not has_images
        and not has_document
        and len(words) <= 18
        and (_SIMPLE.search(text) or len(words) <= 7)
        and not _HIGH_COMPLEXITY.search(text)
    ):
        return "low"
    if (
        _HIGH_COMPLEXITY.search(text)
        or len(words) >= 100
        or has_images
        or has_document
    ):
        return "high"
    return "medium"


def resolve_reasoning_effort(
    provider: str,
    model: str,
    preference: str | None,
    message: str,
    *,
    has_images: bool = False,
    has_document: bool = False,
) -> str | None:
    """Resolve Auto/manual choice, returning None for unsupported model routes."""
    capabilities = reasoning_capabilities(provider, model)
    if not capabilities:
        return None

    allowed = capabilities["efforts"]
    if not allowed:
        return None
    if isinstance(preference, str) and preference in allowed:
        return preference

    selected = choose_auto_reasoning_effort(
        message,
        has_images=has_images,
        has_document=has_document,
    )
    if selected == "minimal" and "none" in allowed and not capabilities.get("mandatory"):
        return "none"
    if selected in allowed:
        return selected
    for fallback in (
        capabilities.get("auto_default"),
        capabilities.get("default"),
        allowed[0],
    ):
        if fallback in allowed:
            return fallback
    return allowed[0]


def intent_assessment_reasoning_effort(provider: str, model: str) -> str | None:
    """Choose the lowest verified effort for bounded internal classification."""
    capabilities = reasoning_capabilities(provider, model)
    if not capabilities:
        return None
    allowed = capabilities["efforts"]
    for effort in ("low", "minimal", "none", "medium", "high", "xhigh", "max"):
        if effort in allowed:
            return effort
    return allowed[0] if allowed else None


def reasoning_request_kwargs(
    provider: str,
    model: str,
    preference: str | None,
    message: str,
    *,
    has_images: bool = False,
    has_document: bool = False,
) -> dict:
    """Return only request parameters explicitly supported by this route."""
    effort = resolve_reasoning_effort(
        provider,
        model,
        preference,
        message,
        has_images=has_images,
        has_document=has_document,
    )
    if effort is None:
        return {}
    capabilities = reasoning_capabilities(provider, model)
    parameter = capabilities.get("parameter") if capabilities else None
    if parameter == "reasoning_effort":
        return {"reasoning_effort": effort}
    if parameter == "reasoning.effort":
        return {"reasoning": {"effort": effort}}
    return {}

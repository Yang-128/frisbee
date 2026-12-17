"""Complexity-based selection across configured, verified free model routes."""
from __future__ import annotations

import re
from hashlib import sha256
from threading import RLock
from time import monotonic

from providers import PROVIDERS, discover_free_models, provider_enabled, provider_key

AUTO_PROVIDER_ORDER = ("gemini", "groq", "openrouter")
CACHE_TTL_SECONDS = 180
_CACHE_LOCK = RLock()
_CACHE_UPDATED = 0.0
_CACHE_SIGNATURE: tuple[tuple[str, str], ...] = ()
_CACHE_CANDIDATES: list[dict] = []

_COMPLEX_REQUEST_RE = re.compile(
    r"\b(?:compare|contrast|analy[sz]e|research|investigate|evaluate|audit|"
    r"debug|implement|architect|design|develop|code|prove|derive|"
    r"comprehensive|in-depth|deep dive|step[- ]by[- ]step|multi[- ]step|"
    r"trade[- ]offs|root cause|systematically)\b",
    re.IGNORECASE,
)
_LIGHT_MODEL_RE = re.compile(
    r"flash[- ]?lite|\bmini\b|\bhaiku\b|\bnano\b|\bsmall\b|"
    r"\binstant\b|\bfast\b|\b(?:3|7|8|9|12|14|20)b\b",
    re.IGNORECASE,
)


def classify_request_complexity(message: str, *, has_images=False, has_document=False):
    """Classify routine requests cheaply; attachments and multi-step work go up."""
    if has_images or has_document:
        return "complex"
    text = str(message or "").strip()
    words = re.findall(r"\b[\w'-]+\b", text)
    sentence_count = len(re.findall(r"[.!?](?:\s|$)", text))
    if len(words) >= 65 or sentence_count >= 5 or _COMPLEX_REQUEST_RE.search(text):
        return "complex"
    if len(words) >= 35 and re.search(
        r"\b(?:and|then|also|plus|while|whereas)\b", text, re.IGNORECASE
    ):
        return "complex"
    return "simple"


def clear_model_route_cache():
    global _CACHE_UPDATED, _CACHE_SIGNATURE, _CACHE_CANDIDATES
    with _CACHE_LOCK:
        _CACHE_UPDATED = 0.0
        _CACHE_SIGNATURE = ()
        _CACHE_CANDIDATES = []


def _configured_free_candidates():
    global _CACHE_UPDATED, _CACHE_SIGNATURE, _CACHE_CANDIDATES
    now = monotonic()
    configured = {}
    for provider_id in AUTO_PROVIDER_ORDER:
        if provider_id not in PROVIDERS:
            continue
        try:
            if not provider_enabled(provider_id):
                continue
            key = provider_key(provider_id)
            if key:
                configured[provider_id] = sha256(key.encode("utf-8")).hexdigest()
        except Exception:
            # A single provider credential-store failure must not block others.
            continue
    signature = tuple(sorted(configured.items()))
    with _CACHE_LOCK:
        if (
            _CACHE_UPDATED
            and signature == _CACHE_SIGNATURE
            and now - _CACHE_UPDATED < CACHE_TTL_SECONDS
        ):
            return [dict(item) for item in _CACHE_CANDIDATES]

    candidates = []
    for provider_id in configured:
        try:
            models = discover_free_models(provider_id)
        except Exception:
            # A single provider outage must not block other configured routes.
            continue
        for model in models:
            model_id = str(model.get("id") or "").strip()
            if not model_id:
                continue
            caps = model.get("capabilities") or {}
            if not caps.get("text", True) or not caps.get("tools", True):
                continue
            candidates.append({
                "provider": provider_id,
                "provider_name": PROVIDERS[provider_id]["name"],
                "model": model_id,
                "model_name": model.get("name") or model_id,
                "context_length": int(model.get("context_length") or 0),
                "capabilities": dict(caps),
                "free_tier": True,
            })
    with _CACHE_LOCK:
        _CACHE_CANDIDATES = [dict(item) for item in candidates]
        _CACHE_SIGNATURE = signature
        _CACHE_UPDATED = monotonic()
    return candidates


def _simple_score(candidate):
    identity = (candidate["model"] + " " + candidate["model_name"]).lower()
    score = 0
    if "flash-lite" in identity or "flash lite" in identity:
        score += 500
    elif _LIGHT_MODEL_RE.search(identity):
        score += 300
    if re.search(r"\b(?:deepseek|reasoning|reasoner|r1)\b", identity):
        score -= 120
    sizes = [int(value) for value in re.findall(r"(?<![a-z0-9])(\d{1,3})b\b", identity)]
    if sizes:
        score -= min(sizes) * 3
    if candidate["model"] == PROVIDERS[candidate["provider"]].get("default_model"):
        score += 15
    return score, -candidate["context_length"], candidate["model"]


def _complex_score(candidate):
    identity = (candidate["model"] + " " + candidate["model_name"]).lower()
    score = 0
    # Prefer DeepSeek 1214 only when the exact variant is in a live free catalogue.
    if "deepseek" in identity:
        score += 1200
    if "deepseek" in identity and "1214" in identity:
        score += 2200
    if re.search(r"\b(?:r1|reasoning|reasoner)\b", identity):
        score += 350
    if re.search(r"\b(?:pro|ultra)\b", identity):
        score += 140
    if re.search(r"\b(?:qwen3|gpt-oss|gemini-3)\b", identity):
        score += 90
    sizes = [int(value) for value in re.findall(r"(?<![a-z0-9])(\d{1,3})b\b", identity)]
    if sizes:
        score += min(max(sizes), 700) / 2
    score += min(candidate["context_length"] // 8192, 80)
    return score, candidate["context_length"], candidate["model"]


def resolve_model_route(message, *, has_images=False, has_document=False):
    complexity = classify_request_complexity(
        message, has_images=has_images, has_document=has_document
    )
    candidates = _configured_free_candidates()
    if has_images:
        candidates = [item for item in candidates if item["capabilities"].get("image")]
    # Frisbee extracts document attachments into text before provider execution,
    # so document support is a routing complexity signal, not a model modality gate.
    if not candidates:
        raise ValueError(
            "Auto model selection needs a configured provider with a verified free "
            "model that supports this request. Configure Groq, Gemini, or OpenRouter, "
            "or choose a model manually."
        )
    selected = max(candidates, key=_simple_score if complexity == "simple" else _complex_score)
    return {
        **selected,
        "complexity": complexity,
        "selection_reason": (
            "Lightweight model selected for an everyday request."
            if complexity == "simple"
            else "Stronger model selected for a multi-step or attachment-heavy request."
        ),
    }

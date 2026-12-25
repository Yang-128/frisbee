import pytest

import storage
from gemini_policy import (
    POLICY_DISCLOSURES,
    POLICY_VERSION,
    GeminiPolicyAcknowledgementRequired,
    acknowledge_gemini_policy,
    get_gemini_policy_status,
    require_general_gemini_policy,
)


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DB_PATH", tmp_path / "policy.sqlite3")
    storage.init_db()


def test_ordinary_gemini_is_blocked_until_acknowledged(database):
    with pytest.raises(GeminiPolicyAcknowledgementRequired):
        require_general_gemini_policy("gemini", "gemini-3.5-flash-lite")


def test_acknowledgement_is_persisted(database):
    status = get_gemini_policy_status()
    assert status["acknowledged"] is False
    assert status["version"] == POLICY_VERSION
    result = acknowledge_gemini_policy(POLICY_VERSION, True)
    assert result["acknowledged"] is True
    assert result["version"] == POLICY_VERSION
    require_general_gemini_policy("gemini", "gemini-3.5-flash-lite")


def test_acknowledgement_survives_new_database_connection(database):
    acknowledge_gemini_policy(POLICY_VERSION, True)
    assert get_gemini_policy_status()["acknowledged"] is True


def test_invalid_acknowledgement_is_rejected(database):
    with pytest.raises(ValueError):
        acknowledge_gemini_policy(POLICY_VERSION + 1, True)
    with pytest.raises(ValueError):
        acknowledge_gemini_policy(POLICY_VERSION, False)
    assert get_gemini_policy_status()["acknowledged"] is False


def test_non_gemini_providers_are_not_gated(database):
    require_general_gemini_policy("groq", "some-model")
    require_general_gemini_policy("openrouter", "some-model")


def test_hydrogen_uses_its_separate_consent(database):
    require_general_gemini_policy("gemini", "gemini-4-hydrogen")


def test_general_gemini_disclosure_contains_required_terms():
    html = open("static/index.html", encoding="utf-8").read()
    for phrase in (
        "at least 18",
        "professional or business developer use",
        "people under 18",
        "European Economic Area",
        "Switzerland",
        "United Kingdom",
        "human review",
        "personal, confidential, or sensitive",
        "zero price",
        "does not verify age",
        "paid services data-use terms apply to all services",
        "data processing addendum",
        "limited period",
        "active cloud billing account",
    ):
        assert phrase.lower() in html.lower(), phrase


def test_coding_mode_discloses_regional_restriction():
    html = open("static/coding.html", encoding="utf-8").read()
    script = open("static/coding.js", encoding="utf-8").read()
    for phrase in ("European Economic Area", "Switzerland", "United Kingdom"):
        assert phrase in html
        assert phrase in script

    for phrase in (
        "Paid Services data-use terms apply to all Services",
        "Data Processing Addendum",
        "limited period",
        "hydrogen-terms-link",
    ):
        assert phrase in script


def test_server_disclosure_covers_all_operator_conditions():
    text = " ".join(POLICY_DISCLOSURES).lower()
    for phrase in (
        "at least 18",
        "professional or business",
        "people under 18",
        "european economic area",
        "switzerland",
        "united kingdom",
        "no paid inference path",
        "human review",
        "personal, confidential, or sensitive",
        "zero price",
        "developer/api user",
        "all services",
        "data processing addendum",
        "limited period",
        "active cloud billing account",
    ):
        assert phrase in text, phrase


def test_chat_route_rejects_before_provider_client_creation(database):
    from unittest.mock import patch
    import chat

    request = chat.ChatRequest(
        conversation_id="policy-test",
        message="Synthetic test request",
        provider="gemini",
        model="gemini-3.5-flash-lite",
    )
    with (
        patch.object(chat, "get_conversation", return_value={"messages": []}),
        patch.object(chat, "validate_images", return_value=[]),
        patch.object(chat, "is_free_model", return_value=True),
        patch.object(chat, "get_provider_client") as client,
    ):
        with pytest.raises(chat.HTTPException) as caught:
            chat.chat(request)

    assert caught.value.status_code == 403
    client.assert_not_called()


def test_extension_api_rejects_before_tool_discovery(database):
    from unittest.mock import patch
    import chat

    request = chat.ExtensionDecisionRequest(
        message="Synthetic tool selection",
        provider="gemini",
        model="gemini-3.5-flash-lite",
    )
    with (
        patch.object(chat, "is_free_model", return_value=True),
        patch.object(chat, "get_all_tool_definitions") as definitions,
    ):
        with pytest.raises(chat.HTTPException) as caught:
            chat.decide_extensions(request)

    assert caught.value.status_code == 403
    definitions.assert_not_called()


def test_manual_tool_api_maps_policy_rejection_to_403(database):
    from unittest.mock import patch
    import app

    with (
        patch.object(
            app, "get_all_tool_definitions",
            return_value=[{"function": {"name": "app_summarize_text"}}],
        ),
        patch.object(
            app, "execute_tool",
            side_effect=GeminiPolicyAcknowledgementRequired("Acknowledgement required."),
        ),
    ):
        with pytest.raises(app.HTTPException) as caught:
            app.run_tool("app_summarize_text", {"text": "Synthetic test text"})

    assert caught.value.status_code == 403


def test_coding_agent_requires_ack_for_ordinary_gemini_only(database):
    from coding_agent import require_coding_model_policy

    with pytest.raises(GeminiPolicyAcknowledgementRequired):
        require_coding_model_policy(
            "gemini", "gemini-3.5-flash-lite", hydrogen_free=False
        )

    # Hydrogen remains on its separate developer-consent path.
    require_coding_model_policy(
        "gemini", "gemini-4-hydrogen", hydrogen_free=True
    )


def test_old_policy_acknowledgement_does_not_satisfy_new_version(database):
    assert POLICY_VERSION == 3

    with storage.connect() as db:
        db.execute(
            """INSERT INTO gemini_policy_acknowledgement
                   (singleton, version, acknowledged_at)
               VALUES (1, 1, ?)""",
            (storage.now(),),
        )

    assert get_gemini_policy_status()["acknowledged"] is False
    acknowledge_gemini_policy(POLICY_VERSION, True)
    assert get_gemini_policy_status()["acknowledged"] is True


def test_personal_non_business_use_is_explicitly_acknowledged():
    policy = " ".join(POLICY_DISCLOSURES).lower()
    html = open("static/index.html", encoding="utf-8").read().lower()
    coding_script = open("static/coding.js", encoding="utf-8").read().lower()

    for content in (policy, html, coding_script):
        assert "personal and non-business" in content
        assert "professional or business" in content
        assert "does not change" in content
        assert (
            "choose to proceed" in content
            or "chooses to proceed" in content
        )

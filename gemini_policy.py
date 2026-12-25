"""Versioned operator acknowledgement for ordinary Gemini API inference."""

from storage import connect, now

POLICY_VERSION = 3

POLICY_DISCLOSURES = (
    "You must be at least 18 years old to use the Gemini API.",
    "The API Client is for professional or business developer use, not for consumer use.",
    "The operator acknowledges that the intended use of this Frisbee installation is personal and non-business, despite Google's stated professional or business use requirement. The operator chooses to proceed with that understanding. This acknowledgement records the operator's decision; it does not change Google's terms or establish Google's permission.",
    "The API Client must not be directed towards, or likely to be accessed by, people under 18.",
    "You may only access Google Services within Google's available regions.",
    "API Clients made available to users in the European Economic Area, Switzerland, or the United Kingdom must use Paid Services. Frisbee has no paid inference path and must not be made available to users in those regions.",
    "For Unpaid Services, Google uses submitted content and generated responses to provide, improve, and develop Google products and machine-learning technologies. Human reviewers may read, annotate, and process API inputs and outputs. Do not submit personal, confidential, or sensitive information to Unpaid Services.",
    "If you, as the developer/API user, are in the European Economic Area, Switzerland, or the United Kingdom, the Paid Services data-use terms apply to all Services, including unpaid quota in the Gemini API. Prompts and responses are not used to improve Google's products and are processed in accordance with the Data Processing Addendum.",
    "For Paid Services, Google may still log prompts and responses for a limited period solely to detect and prevent violations of its Prohibited Use Policy, maintain service safety and security, and make required legal or regulatory disclosures.",
    "This regional data-use provision does not itself activate paid API access or create an active Cloud Billing account. Gemini API access is a Paid Service only when accessed through a Cloud Project associated with an active billing account.",
    "A published zero price or model-list entry does not establish actual account entitlement or prove the project's billing status.",
    "Frisbee does not verify the operator's age, intended use, audience, location, billing status, account entitlement, or regional eligibility.",
)


class GeminiPolicyAcknowledgementRequired(PermissionError):
    """Ordinary Gemini inference is blocked until the operator acknowledges policy."""


def get_gemini_policy_status():
    with connect() as db:
        row = db.execute(
            "SELECT version FROM gemini_policy_acknowledgement WHERE singleton = 1"
        ).fetchone()
    return {
        "acknowledged": bool(row and row["version"] == POLICY_VERSION),
        "version": POLICY_VERSION,
        "disclosures": list(POLICY_DISCLOSURES),
    }


def acknowledge_gemini_policy(version, acknowledged):
    if type(version) is not int or version != POLICY_VERSION:
        raise ValueError("The Gemini policy acknowledgement version is invalid.")
    if acknowledged is not True:
        raise ValueError("Explicit Gemini policy acknowledgement is required.")

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO gemini_policy_acknowledgement
                   (singleton, version, acknowledged_at)
               VALUES (1, ?, ?)
               ON CONFLICT(singleton) DO UPDATE SET
                   version = excluded.version,
                   acknowledged_at = excluded.acknowledged_at""",
            (POLICY_VERSION, now()),
        )
        db.commit()

    return get_gemini_policy_status()


def require_general_gemini_policy(provider, model):
    # Discovery is deliberately not gated. Hydrogen has its own dedicated
    # developer-only consent and Interactions API path.
    if provider != "gemini" or model == "gemini-4-hydrogen":
        return
    if not get_gemini_policy_status()["acknowledged"]:
        raise GeminiPolicyAcknowledgementRequired(
            "Ordinary Gemini inference is disabled until the operator "
            "reviews and acknowledges the Gemini API Unpaid Services "
            "conditions in Provider settings."
        )

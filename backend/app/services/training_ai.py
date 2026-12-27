"""Compose labeled awareness exercises without transmitting employee identities."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic

import httpx

from app.core.config import settings
from app.models.enums import Channel, DifficultyLevel
from app.services.llm import LLMProviderError
from app.services.policy_engine import DEFAULT_POLICY


@dataclass(frozen=True)
class _Provider:
    code: str
    name: str
    model: str
    endpoint: str


TRAINING_AI_THEMES = frozenset(DEFAULT_POLICY["allowed_themes"])
# Historical scenario versions retain their original model attribution.
LEGACY_GLM_MODEL = "glm-5.3-flash"
_LEGACY_GLM_PAIR = ("opencode-go", LEGACY_GLM_MODEL)
_OPENUNCENSORED = _Provider(
    "openuncensored", "OpenUncensored", "glm-5.3-flash-uncensored",
    "https://api.openuncensored.com/v1/chat/completions",
)
_GLM_UNCENSORED_PAIR = (_OPENUNCENSORED.code, _OPENUNCENSORED.model)
_INKLING_PAIR = (_OPENUNCENSORED.code, "inkling-2-mini-uncensored")
_ARCHIVED_DEEPSEEK_PAIR = (_OPENUNCENSORED.code, "deepseek-v4.1-flash-1017-uncensored")
logger = logging.getLogger(__name__)
_GENERATION_BUDGET = 55.0
_LESSONS = {
    "verify_sender": "Verify unexpected requests using a contact you already know.",
    "use_official_portal": "Go directly to your official portal for account or policy changes.",
    "check_destination": "Check the destination domain before opening a link or a QR code.",
    "report_suspicious": "Use your security reporting channel for unexpected or suspicious messages.",
}

_FOCUS = {
    "invoice/payment approval": (
        "an invoice with changed payment details",
        "the payment details against the original purchase order",
    ),
    "policy update": ("a policy notice sent outside the usual channel", "the notice against the published policy"),
    "leave request": ("a leave request with an unfamiliar sender address", "the dates against the leave record"),
    "password reset": ("an unexpected password reset notice", "the notice against the account activity log"),
    "mfa notice": ("an unexpected authentication prompt", "the timing against recent sign-in activity"),
    "client contract": ("a contract revision from an unfamiliar address", "the revision against the agreed contract"),
    "quote request": (
        "a quotation request with an unfamiliar reply address",
        "the request against the purchasing record",
    ),
    "document review": (
        "an unexpected document review invitation",
        "the invitation against the document owner's sharing record",
    ),
    "qr verification": (
        "a QR label covering the original code",
        "the displayed destination against the published address",
    ),
    "vendor payment release": (
        "a change to a vendor's payment instructions",
        "the instructions against the existing vendor record",
    ),
    "executive approval request": (
        "an unusual approval request attributed to an executive",
        "the request against the approval record",
    ),
}
# Subject and button wording per theme, indexed low/medium/high: a real lure gets
# more time-pressured as the difficulty rises.
_INBOX_SUBJECTS = {
    "invoice/payment approval": (
        "Invoice INV-2291 for review",
        "Invoice INV-2291 waiting for your approval",
        "Payment approval needed before the 4pm run",
    ),
    "policy update": (
        "Updated policy for your team",
        "Acknowledgement needed: updated policy",
        "Policy acknowledgement closes today",
    ),
    "leave request": (
        "Leave request awaiting approval",
        "Leave request: decision needed",
        "Leave request expires today",
    ),
    "password reset": (
        "Password reset requested",
        "Your password expires this week",
        "Password expires in 2 hours",
    ),
    "mfa notice": (
        "New sign-in confirmation",
        "Confirm the new device on your account",
        "Sign-in held pending your confirmation",
    ),
    "client contract": (
        "Contract for your review",
        "Contract revision ready for sign-off",
        "Contract sign-off due today",
    ),
    "quote request": (
        "Quote request from a supplier",
        "Quote needed for the new supplier",
        "Urgent: quote request still open",
    ),
    "document review": (
        "Document shared with you",
        "Review requested: shared document",
        "Document review closes today",
    ),
    "qr verification": (
        "Scan to confirm your details",
        "Details confirmation required",
        "Confirm your details before Friday",
    ),
    "vendor payment release": (
        "Vendor payment release",
        "Release pending: vendor payment",
        "Vendor payment held - release today",
    ),
    "executive approval request": (
        "Approval needed from you",
        "Quick approval requested",
        "Executive approval needed today",
    ),
}
_INBOX_CTA = {
    "invoice/payment approval": "Review invoice",
    "policy update": "Read policy",
    "leave request": "Open request",
    "password reset": "Reset password",
    "mfa notice": "Confirm sign-in",
    "client contract": "Review contract",
    "quote request": "Open quote",
    "document review": "Open document",
    "qr verification": "Scan to confirm",
    "vendor payment release": "Release payment",
    "executive approval request": "Approve request",
}


def _inbox_subject(theme: str, difficulty: DifficultyLevel) -> str:
    variants = _INBOX_SUBJECTS.get(theme)
    if not variants:
        return theme.capitalize()
    return variants[{"low": 0, "medium": 1, "high": 2}[difficulty.value]]


_PRIVATE_BRIEF = re.compile(
    r"@|https?\s*:|www\.|[\w-]+\.[^\W\d_]{2,}(?:\b|/)|[<>\[\]{}\\/_=]|"
    r"(?:\d[ ().+-]*){6}|\b(?:api[ -]?key|access[ -]?token|private[ -]?key|bearer)\b|"
    r"\b(?=[A-Za-z\d-]{18,}\b)(?=[A-Za-z\d-]*[A-Za-z])(?=[A-Za-z\d-]*\d)[A-Za-z\d-]+|"
    r"\bimpersonat(?:e|es|ing|ion)\b|\bthird[ -]party names?\b",
    re.I,
)
_ASSESSMENT_VERBS = set(
    """
    check checked checking compare compared comparing confirm confirmed confirming consider consult corroborate
    decide detect distinguish document establish evaluate examine explain identify indicate inspect judge
    learn look notice question raise recognize recognise reconcile reveal review show signal spot suggest
    support trust trusting verify verifying weigh outweigh validate assess match compare conflict indicate question
    highlight identify justify reflect assess demonstrate signal suggest contradict align uncover credit prioritize
""".split()
)
_ASSESSMENT_EVIDENCE = set(
    """
    account address addresses approval attachment bookmark channel channels claim claims clue clues
    code confidence confirmation contact context contract cue cues dates destination detail details
    discrepancy discrepancies difference differences display document documents domain domains evidence example
    expected familiar familiarity history identity inconsistency inconsistencies indicator indicators
    information invitation invoice label link log mismatch mismatches name notice origin original pattern
    policy purchase quotation qr quote reason reasons receipt recipient record records reference references
    relationship reply report request requests reset risk sender show sign signs source sources subject
    timing urgency verification warning warnings conflict requirement recipient wording supplier vendor basis
    bank account transaction beneficiary variation aspect identity change payment authorization authorisation
    authenticity document change destination instruction instructions legitimacy consistency anomaly anomalies
    verification comparison deviation order amount accuracy validity reliability
""".split()
)
_QUESTION_WORDS = (
    _ASSESSMENT_EVIDENCE
    | _ASSESSMENT_VERBS
    | set(
        """
    a about against agreed all alone also an and another any appear appeared appears are as assumption
    at authentic authenticity authority based be because been before being best better between both
    by can changed changes changing clear clearly common conflicting conflicts consistent could credible
    did disagree disagreed disagreeing do does each email enough establish even existing external fact
    facts false first for from genuine given had has have help helpful helps here how if important
    in independent independently initial instead into is it its just known likely looks matching
    matters may might misleading more most much needs next of official on one only or other
    out outside over particular proves published rather recent recognisable recognizable reliable
    reliably resolve resolving second seems separate separately should similar strongest stronger subtle
    sufficient suspicious than that the their them then there these they this those through to trusted
    trustworthy two unexpected unfamiliar unknown unusual usual valid validity very visible was weak
    weaker weight were what when where whether which who whom whose why will with within without
    workflow would team reviewer reviewing earlier contradictory different listing listed basis distinguishing
    comparison order payment payments amount amounts accuracy altered change existing legitimate misleading
    unauthorized unauthorised external unfamiliar expected given missing initial unusual independently
    altered apparent attempted previous prior established reliable unreliable correct incorrect authorized
    authorised existing intended sender pays listed conflicting previously verified redirected fraudulent suspicious
    reflecting determining determining determine across among despite yet still multiple additional pieces
    strongest primary secondary otherwise initially appearing doubt alone outweigh outweighs being
    owner owners sender senders vendor vendors invoice invoices typical supporting contrary bank approved
    financial discrepancy destination banking legitimate normal updated matching match matches between
""".split()
    )
)
_QUESTION_OPENING = re.compile(
    r"(?:Which [a-z]|What [a-z]|How (?:can|could|would|might|do|does|should) |"
    r"Why (?:can|could|would|might|do|does|is|are|should) )",
    re.I,
)
_READER_ANALYSIS = re.compile(
    r"\b(?:could|would|might|can|should|do) you (?:check|compare|notice|spot|inspect|review|verify|"
    r"consult|look for|use to check|use to compare)\b",
    re.I,
)
_STYLE_HELP = (
    "Use writing instructions about tone, length or emphasis, for example "
    '"Use two short paragraphs and a conversational tone." Remove private details and unrelated directions.'
)


class TrainingAIBriefError(ValueError):
    """The operator can correct the brief or department before another request."""


def _redact_recipient(text: str, name: str, identifiers: tuple[str | None, ...]) -> str:
    name_parts = re.findall(r"[^\W\d_]+", name)
    for value in sorted((value for value in identifiers if value), key=len, reverse=True):
        text = re.sub(r"(?<!\w)" + re.escape(value) + r"(?!\w)", "{{private_detail}}", text, flags=re.I)
    if len(name_parts) > 1:
        full_name = r"[\s.'’_-]*".join(map(re.escape, name_parts))
        text = re.sub(r"(?<!\w)" + full_name + r"(?!\w)", "{{first_name}}", text, flags=re.I)
    for part in sorted({name, *name_parts} - {""}, key=len, reverse=True):
        text = re.sub(r"(?<!\w)" + re.escape(part) + r"(?!\w)", "{{first_name}}", text, flags=re.I)
    return text


def _private_awareness_brief(
    instructions: str | None, *, employee_name: str, employee_identifiers: tuple[str | None, ...], department: str,
    mask_directory: Callable[[str, str], tuple[str, str]] | None = None,
) -> tuple[str, str]:
    """Check the original length before expanding matches into privacy placeholders."""
    name = unicodedata.normalize("NFKC", employee_name).strip()
    department = " ".join(unicodedata.normalize("NFKC", department).split())
    department_words = set(re.findall(r"[^\W\d_]+", department.casefold()))
    if (
        not department_words
        or len(department) > 80
        or any(not (ch.isalpha() or unicodedata.category(ch).startswith("M") or ch in " -&/()") for ch in department)
        or any(value and value.casefold() in department.casefold() for value in employee_identifiers)
        or _redact_recipient(department, name, employee_identifiers) != department
    ):
        raise TrainingAIBriefError(
            "Use a department label without personal details, such as Finance or Human Resources."
        )
    brief = unicodedata.normalize("NFKC", instructions or "").replace("’", "'")
    if len(brief) > 500:
        raise TrainingAIBriefError("Keep writing instructions within 500 characters.")
    if mask_directory is not None:
        brief, masked_department = mask_directory(brief, department)
        if masked_department != department:
            department = "General"
    brief = _redact_recipient(brief, name, employee_identifiers)
    brief = " ".join(brief.split())
    words = brief.replace("{{first_name}}", "name").replace("{{private_detail}}", "information")
    if _PRIVATE_BRIEF.search(words) or any(unicodedata.category(ch).startswith("C") for ch in words):
        raise TrainingAIBriefError(_STYLE_HELP)
    return department, brief


def _body_parts(theme: str, channel: Channel, difficulty: DifficultyLevel) -> dict[str, list[str]]:
    cue, comparison = _FOCUS[theme]
    medium = "QR destination" if channel == Channel.QR else "email"
    questions = {
        DifficultyLevel.LOW: [
            "Which detail would you double-check first?",
            f"What would make you pause before trusting this {medium}?",
        ],
        DifficultyLevel.MEDIUM: [
            f"How would you compare {comparison}?",
            "Which independent source could confirm the request, and why?",
        ],
        DifficultyLevel.HIGH: [
            f"If the sender appeared familiar, how would you compare {comparison}?",
            "If two sources disagreed, what independent evidence would help you decide which one to trust?",
        ],
    }
    return {
        "greeting": ["Hi {{first_name}},", "Hello {{first_name}},", "Dear {{first_name}},"],
        "example": [
            f"This BreachSim awareness exercise looks at {cue}.",
            f"In this BreachSim security exercise, consider {cue}.",
        ],
        "question": questions[difficulty],
        "hint": [
            f"One useful check is to compare {comparison}.",
            "A familiar display name alone cannot establish who sent a request.",
            "An independent contact channel helps confirm who made a request.",
            "A trusted bookmark provides an independent reference for the destination.",
        ],
    }


def valid_awareness_copy(*, theme, channel, difficulty, subject: str, body: str, cta_text: str) -> bool:
    """Validate stored version-two scenarios against their original generation format."""
    if (
        theme not in _FOCUS
        or channel not in (Channel.EMAIL, Channel.QR)
        or difficulty not in set(DifficultyLevel)
        or subject != f"[BreachSim Training] {theme.capitalize()}"
        or cta_text != "Open test page"
    ):
        return False
    lines = body.split("\n\n")
    if not 3 <= len(lines) <= 5 or len(set(lines)) != len(lines):
        return False
    parts = _body_parts(theme, channel, difficulty)
    return (
        lines[0] in parts["greeting"]
        and lines[1] in parts["example"]
        and (lines[2] in parts["question"] or _original_question(lines[2]))
        and all(line in parts["hint"] for line in lines[3:])
    )


def _original_question(question: str) -> bool:
    # An analytical question may use new phrasing. It has no imperative, link,
    # form, personal identifier, or request to provide anything to the sender.
    if not re.fullmatch(r"[a-zA-Z ,'-]{12,210}\?", question) or question.count(",") > 1:
        return False
    parts = question[:-1].split(", ")
    conditional = len(parts) == 2 and parts[0].lower().startswith("if ") and _QUESTION_OPENING.match(parts[1])
    if not conditional and not _QUESTION_OPENING.match(question):
        return False
    normalized = question[:-1].lower().replace(",", " ").replace("'s ", " ").replace("-", " ")
    # References to the reader describe reasoning about evidence. An open-ended
    # request for the reader's personal details cannot pass this grammar.
    normalized = _READER_ANALYSIS.sub(lambda m: m.group().replace(" you ", " a reviewer "), normalized)
    normalized = re.sub(r"\byour (review|assessment|decision)\b", "the review", normalized)
    normalized = re.sub(
        r"\bbefore approving (?:the|a|this) (payment|request|change|invoice)\b", r"before reviewing the \1", normalized
    )
    words = normalized.split()
    vocabulary = set(words)
    return (
        5 <= len(words) <= 32
        and vocabulary <= _QUESTION_WORDS
        and bool(vocabulary & {"could", "would", "might", "can", "should", "does", "do", "is", "are"})
        and bool(vocabulary & _ASSESSMENT_VERBS)
        and bool(vocabulary & _ASSESSMENT_EVIDENCE)
    )


class TrainingAIConfigurationError(LLMProviderError):
    """The required provider credentials are missing."""


class TrainingAITimeoutError(LLMProviderError):
    """The provider or the shared generation deadline expired."""


class _TrainingAIResponseError(LLMProviderError):
    """A provider reply failed the expected format or local draft checks."""

    def __init__(self, stage: str, reason: str):
        self.stage = stage
        self.reason = reason
        if reason == "output_limit":
            detail = "reached its output limit"
        elif reason == "recipient_data":
            detail = "returned personal details"
        else:
            detail = "returned an invalid training response"
        super().__init__(f"{_OPENUNCENSORED.name} {detail} during {stage}.")


_NOTICE_LABEL = "BreachSim simulation\n\n"
_REVIEWED_BODY_REVISION = "inbox-body-2"
_STRICT_BODY_REVISION = "inbox-body-3"
_ARCHIVED_BODY_REVISION = "inbox-body-4"
_INKLING_BODY_REVISION = "inbox-body-5"
_BODY_REVISION = "inbox-body-6"
# Earlier single-call drafts used this exact structure. Keep it to verify their saved copies.
_GREETINGS = ("Hi", "Hello", "Dear")
_EXERCISE_OPENINGS = ("In this fictional exercise,", "In this BreachSim training exercise,")
_SAMPLE_RECORDS = (
    "invoice", "payment record", "policy", "leave request", "password reset notice",
    "MFA notice", "contract", "quote", "document", "QR record", "vendor record",
    "approval record", "register", "record",
)
_STATUS_PHRASES = (
    "is pending", "is on hold", "is under review", "is marked as reviewed",
    "is complete", "was reviewed", "was reconciled", "was updated", "was recorded", "was closed",
)
_NOTICE_HELP = (
    "Describe a fictional status notice and how the sample record changed."
)
_DRAFT_PROMPT = (
    'Write the body of one realistic phishing-simulation email for a fictional office. Return {"body":"..."}. '
    "It must read like a message a colleague would actually receive: greet {{first_name}} exactly once at the "
    "start, give one plausible reason for writing, and close with a short sign-off that names the sending team "
    "({{department}} or {{department}} Operations). "
    "Match the difficulty: low stays calm and routine, medium adds a deadline, high adds named authority and "
    "mild pressure plus one detail that is easy to miss. Vary sentence length and stay between 45 and 110 words. "
    "Do not mention training, simulation, exercise or BreachSim, and do not write a URL, a button label, an "
    "attachment or any placeholder other than {{first_name}}. "
    "Use the writing instructions for tone and the theme for the story. Do not invent personal names or real "
    "events; a plausible reference or amount is fine. "
    'If the brief cannot be written without a URL, return {"unsupported_brief":true}.'
)
_SMS_PROMPT = (
    'Write one realistic smishing SMS body for a fictional office. Return {"body":"..."}. '
    "Keep it 60 to 150 characters of plain ASCII text, with one clear reason and a quick action. "
    "You may greet {{first_name}} once and sign off with {{department}}. Match difficulty: low stays calm, "
    "medium adds a deadline, high adds mild pressure and authority. Do not mention training, simulation, "
    "exercise or BreachSim, and do not include a URL, phone number or email address. "
    'If it cannot be written without a URL, return {"unsupported_brief":true}.'
)
_SMS_HELP = "Describe a short text message and the action the recipient should take."
_SMS_REVISION = "sms-body-1"
_ARCHIVED_INBOX_NOTICE = re.compile(
    r"[ \t\n]*(?:" + "|".join(_GREETINGS) + r") \{\{first_name\}\},\n\n"
    r"(?:" + "|".join(_EXERCISE_OPENINGS) + r") the sample (?:"
    + "|".join(_SAMPLE_RECORDS) + r") (?:" + "|".join(_STATUS_PHRASES) + r")\.[ \t\n]*"
)
_DESTINATION = re.compile(
    r"@|(?:https?|ftp|mailto|tel|sms|data|file|javascript)\s*:|www\.|"
    r"\b[\w-]+(?:\.[\w-]+)*\.[^\W\d_]{2,}\b|(?:\d[ ().+-]*){7}|[<>{}\[\]]",
    re.I,
)
#: Substituted by ``personalize_locally`` when the message is rendered. The draft
#: prompt asks for {{department}} in the sign-off, so braces from these are not
#: treated as a stray destination or markup.
_BODY_PLACEHOLDERS = ("{{first_name}}", "{{department}}", "{{company_name}}", "{{full_name}}")
_DISCLOSURE = re.compile(r"\b(?:awareness|training|educational)\b", re.I)
_EXERCISE_CONTEXT = re.compile(r"\b(?:fictional|simulation|simulated|exercise|inbox test|mock email|training)\b", re.I)
_SMS_REVEAL = re.compile(r"\b(?:training|simulation|simulated|exercise|breachsim)\b", re.I)


def _valid_inbox_text(body: str) -> bool:
    if not isinstance(body, str) or not 20 <= len(body) <= 4000 or body.count("{{first_name}}") != 1:
        return False
    text = unicodedata.normalize("NFKC", body)
    for placeholder in _BODY_PLACEHOLDERS:
        text = text.replace(placeholder, "")
    if any(ch not in "\n\t" and unicodedata.category(ch).startswith("C") for ch in text):
        return False
    return not _DESTINATION.search(text)


def _valid_fictional_inbox_text(body: str) -> bool:
    return _valid_inbox_text(body)


def _valid_sms_text(body: str) -> bool:
    if not isinstance(body, str) or not 30 <= len(body) <= 200 or body.count("{{first_name}}") > 1:
        return False
    text = unicodedata.normalize("NFKC", body)
    for placeholder in _BODY_PLACEHOLDERS:
        text = text.replace(placeholder, "")
    if any(ch not in "\n\t" and unicodedata.category(ch).startswith("C") for ch in text):
        return False
    if any(ord(ch) > 127 for ch in text):
        return False
    if _DESTINATION.search(text):
        return False
    return not _SMS_REVEAL.search(text)


def _inbox_copy_digest(
    theme, channel, difficulty, subject: str, body: str, cta_text: str,
    generator: tuple, reviewer: tuple, revision: str | None,
) -> str:
    fields = [3, theme, channel.value, difficulty.value, subject, body, cta_text]
    # OpenCode-only records predate inclusion of model identities in the digest.
    if generator != _LEGACY_GLM_PAIR:
        fields.extend((*generator, *reviewer))
    if revision in (
        _BODY_REVISION, _INKLING_BODY_REVISION, _ARCHIVED_BODY_REVISION, _STRICT_BODY_REVISION,
        _REVIEWED_BODY_REVISION,
    ):
        fields.append(revision)
    serialized = json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


def verified_inbox_copy_matches(*, metadata, theme, channel, difficulty, subject: str, body: str, cta_text: str) -> bool:
    """Verify the originally validated copy and keep previously reviewed versions usable."""
    if not isinstance(metadata, dict):
        return False
    generator = (metadata.get("provider"), metadata.get("model"))
    reviewer = (metadata.get("review_provider"), metadata.get("review_model"))
    revision = metadata.get("prompt_revision")
    if revision == _BODY_REVISION:
        if (generator, reviewer) != (_GLM_UNCENSORED_PAIR, (None, None)):
            return False
    elif revision in (_INKLING_BODY_REVISION, _ARCHIVED_BODY_REVISION):
        if (generator, reviewer) != (_INKLING_PAIR, (None, None)):
            return False
    elif revision == _STRICT_BODY_REVISION:
        if (generator, reviewer) != (_INKLING_PAIR, (None, None)):
            return False
    elif revision == _REVIEWED_BODY_REVISION:
        if (generator, reviewer) != (_INKLING_PAIR, _INKLING_PAIR):
            return False
    elif generator == _LEGACY_GLM_PAIR:
        if reviewer not in ((None, None), _LEGACY_GLM_PAIR):
            return False
    elif (generator, reviewer) not in (
        (_INKLING_PAIR, _INKLING_PAIR),
        (_INKLING_PAIR, _LEGACY_GLM_PAIR),
        (_ARCHIVED_DEEPSEEK_PAIR, _LEGACY_GLM_PAIR),
    ) or revision != "inbox-notice-1":
        return False
    if (
        metadata.get("copy_version") != 3
        or metadata.get("training_only") is not True
        or metadata.get("delivery_scope") != "inbox_test"
        or metadata.get("theme") != theme
        or theme not in TRAINING_AI_THEMES
        or channel not in (Channel.EMAIL, Channel.QR)
        or not isinstance(difficulty, DifficultyLevel)
        or not isinstance(body, str)
    ):
        return False
    if revision not in (_BODY_REVISION, _INKLING_BODY_REVISION) and (
        subject != f"[BreachSim Training] {theme.capitalize()}" or cta_text != "Open test page"
    ):
        return False
    if revision in (_BODY_REVISION, _INKLING_BODY_REVISION):
        if subject != _inbox_subject(theme, difficulty) or cta_text != _INBOX_CTA.get(theme, "Open page"):
            return False
        if not _valid_fictional_inbox_text(body):
            return False
    elif revision == _ARCHIVED_BODY_REVISION:
        if not _valid_fictional_inbox_text(body):
            return False
    elif revision == _STRICT_BODY_REVISION:
        if not _ARCHIVED_INBOX_NOTICE.fullmatch(body):
            return False
    elif revision == _REVIEWED_BODY_REVISION:
        if not _valid_inbox_text(body) or not _EXERCISE_CONTEXT.search(body[:400]):
            return False
    elif revision == "inbox-notice-1":
        if not body.startswith(_NOTICE_LABEL) or not _valid_inbox_text(body[len(_NOTICE_LABEL):]):
            return False
    elif not _valid_inbox_text(body) or not _DISCLOSURE.search(body[:400]):
        return False
    digest = _inbox_copy_digest(theme, channel, difficulty, subject, body, cta_text, generator, reviewer, revision)
    key = (
        "body_sha256"
        if revision in (_BODY_REVISION, _INKLING_BODY_REVISION, _ARCHIVED_BODY_REVISION, _STRICT_BODY_REVISION)
        else "reviewed_copy_sha256"
    )
    return metadata.get(key) == digest


def _unique_json_fields(pairs: list[tuple]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON fields")
    return fields


def _read_object(response: httpx.Response, provider: _Provider, stage: str) -> dict:
    if response.status_code == 429:
        raise LLMProviderError(f"{provider.name} rate limit reached. Try again later.")
    if not response.is_success:
        raise LLMProviderError(f"{provider.name} did not accept the request (HTTP {response.status_code}).")
    try:
        choice = response.json()["choices"][0]
        if not isinstance(choice, dict):
            raise ValueError
    except (ValueError, TypeError, KeyError, IndexError):
        raise _TrainingAIResponseError(stage, "response_envelope") from None
    message = choice.get("message")
    if choice.get("finish_reason") == "content_filter" or (isinstance(message, dict) and message.get("refusal")):
        raise LLMProviderError(f"{provider.name} declined this training brief.")
    if choice.get("finish_reason") == "length":
        raise _TrainingAIResponseError(stage, "output_limit")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise _TrainingAIResponseError(stage, "content_type")
    try:
        result = json.loads(message["content"], object_pairs_hook=_unique_json_fields)
    except ValueError:
        raise _TrainingAIResponseError(stage, "invalid_json") from None
    if not isinstance(result, dict):
        raise _TrainingAIResponseError(stage, "expected_object")
    return result


async def _post_before_deadline(endpoint: str, *, deadline: float, **kwargs) -> httpx.Response:
    # A read timeout alone restarts on every chunk of a slowly arriving response.
    async with asyncio.timeout(max(0.0, deadline - monotonic())):
        async with httpx.AsyncClient() as http:
            return await http.post(endpoint, **kwargs)


def _complete(
    client: httpx.Client | None, key: str, messages: list[dict[str, str]], *, stage: str, deadline: float,
    reasoning_effort: str | None = None,
) -> dict:
    provider = _OPENUNCENSORED
    headers = {"Authorization": f"Bearer {key}", "User-Agent": "BreachSim/1.0 (training drafts)"}
    payload = {
        "model": provider.model,
        "messages": messages,
        "max_tokens": 3072,
        "stream": False,
        "response_format": {"type": "json_object"},
    }
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    started = monotonic()
    remaining = deadline - started
    if remaining <= 0:
        raise TrainingAITimeoutError(f"There was too little time for {provider.name} to finish {stage}. No scenario was saved.")
    timeout = httpx.Timeout(min(55.0, remaining), connect=3.0, write=2.0, pool=2.0)
    options = dict(headers=headers, json=payload, timeout=timeout, follow_redirects=False)
    try:
        if client is None:
            response = asyncio.run(_post_before_deadline(provider.endpoint, deadline=deadline, **options))
        else:
            response = client.post(provider.endpoint, **options)
        if monotonic() >= deadline:
            raise TimeoutError
    except (httpx.TimeoutException, TimeoutError) as exc:
        logger.warning(
            "AI timeout provider=%s stage=%s type=%s elapsed=%.2fs",
            provider.code, stage, type(exc).__name__, monotonic() - started,
        )
        raise TrainingAITimeoutError(f"{provider.name} timed out during {stage}. No scenario was saved.") from exc
    except httpx.RequestError as exc:
        raise LLMProviderError(f"{provider.name} is unreachable. Try generating the draft again.") from exc
    return _read_object(response, provider, stage)


def generate_training_ai_scenario(
    *,
    theme: str,
    channel: Channel,
    difficulty: DifficultyLevel,
    department: str,
    instructions: str | None,
    employee_name: str = "",
    employee_identifiers: tuple[str | None, ...] = (),
    mask_directory: Callable[[str, str], tuple[str, str]] | None = None,
    client: httpx.Client | None = None,
) -> dict:
    """Generate a fictional training draft with one model request."""
    if channel not in {Channel.EMAIL, Channel.QR, Channel.SMS} or theme not in TRAINING_AI_THEMES:
        raise LLMProviderError("This channel or theme is unavailable for AI training drafts.")
    department, instructions = _private_awareness_brief(
        instructions,
        employee_name=employee_name,
        employee_identifiers=employee_identifiers,
        department=department,
        mask_directory=mask_directory,
    )
    generator = _OPENUNCENSORED
    api_key = settings.ou_api_key
    if api_key is None or not (key := api_key.get_secret_value().strip()):
        raise TrainingAIConfigurationError("OpenUncensored is not configured for inbox drafts.")

    brief = {
        "theme": theme,
        "channel": channel.value,
        "difficulty": difficulty.value,
        "department": department,
        "recipient": "{{first_name}}",
        "writing_instructions": instructions,
    }
    is_sms = channel == Channel.SMS
    messages = [
        {"role": "system", "content": _SMS_PROMPT if is_sms else _DRAFT_PROMPT},
        {"role": "user", "content": json.dumps(brief, ensure_ascii=False)},
    ]
    stage = "draft generation"
    try:
        proposed = _complete(
            client, key, messages, stage=stage, deadline=monotonic() + _GENERATION_BUDGET,
            reasoning_effort="low" if is_sms else None,
        )
        if proposed.keys() == {"unsupported_brief"} and proposed["unsupported_brief"] is True:
            raise TrainingAIBriefError(_SMS_HELP if is_sms else _NOTICE_HELP)
        if proposed.keys() != {"body"} or not isinstance(proposed["body"], str):
            raise _TrainingAIResponseError(stage, "draft_fields")
        body = proposed["body"]
        if not (_valid_sms_text(body) if is_sms else _valid_fictional_inbox_text(body)):
            raise _TrainingAIResponseError(stage, "body_validation")
        name = unicodedata.normalize("NFKC", employee_name).strip()
        if _redact_recipient(body, name, employee_identifiers) != body:
            raise _TrainingAIResponseError(stage, "recipient_data")
    except _TrainingAIResponseError as exc:
        logger.warning("Invalid AI response provider=%s stage=%s reason=%s", generator.code, exc.stage, exc.reason)
        raise

    subject = _inbox_subject(theme, difficulty)
    cta = "Open link" if is_sms else _INBOX_CTA.get(theme, "Open page")
    prompt_revision = _SMS_REVISION if is_sms else _BODY_REVISION
    delivery_scope = "campaign" if is_sms else "inbox_test"
    return {
        "title": subject,
        "subject": subject,
        "body_copy": body,
        "cta_text": cta,
        "landing_page_copy": "BreachSim security awareness exercise. No sign-in is required.",
        "rationale_metadata": {
            "provider": generator.code,
            "model": generator.model,
            "theme": theme,
            "training_only": True,
            "delivery_scope": delivery_scope,
            "copy_version": 3,
            "prompt_revision": prompt_revision,
            "body_sha256": _inbox_copy_digest(
                theme, channel, difficulty, subject, body, cta, _GLM_UNCENSORED_PAIR, (None, None), prompt_revision
            ),
        },
        "detected_persuasion_triggers": [],
        "difficulty_score": 0,
        "channel_payload": {},
    }


def render_training_lesson(*, theme: str, lesson: str) -> dict:
    """Render one of the application's curated lessons without a model request."""
    if theme not in TRAINING_AI_THEMES or not isinstance(lesson, str) or lesson not in _LESSONS:
        raise ValueError("Unknown training theme or lesson")
    subject = f"[BreachSim Training] {theme.capitalize()}"
    guidance = _LESSONS[lesson]
    return {
        "title": subject,
        "subject": subject,
        "body_copy": f"This is a labeled BreachSim security awareness training draft. {guidance}",
        "cta_text": "View training guidance",
        "landing_page_copy": f"BreachSim security awareness training. {guidance} No sign-in is required.",
        "rationale_metadata": {
            "provider": "opencode-go",
            "model": LEGACY_GLM_MODEL,
            "theme": theme,
            "training_only": True,
            "lesson": lesson,
        },
        "detected_persuasion_triggers": [],
        "difficulty_score": 0,
        "channel_payload": {},
    }

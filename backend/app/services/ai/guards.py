"""Phase 3C code-level guards for AI replies (all plans; compliance, not plan features).

A. Business scope. Before the AI answers, the customer message is classified as in scope (this business: services, prices,
   timings, orders, bookings, payments, greetings and small talk) or out of scope (general knowledge, code, homework, essays,
   poems, other companies, politics). Out of scope gets a short refusal and no generation. Rules run first; a cheap model call
   decides only when the rules are unsure; with no AI key the rules alone decide. Uncertain messages stay in scope, so the AI is
   not blocked from real questions. The model's reply is also checked: code, or an out-of-scope essay/poem, is replaced by the refusal.

B. Health. Applies when the workspace is a clinic (playbook industry `clinic`, confirmed in onboarding) or `health_business` is
   true in tenant settings. Symptom, diagnosis, medicine, dosage, side-effect and test-result questions get a fixed safe reply and
   a human handoff (needs-human label, AI paused). Emergencies (chest pain, breathing trouble, heavy bleeding, unconsciousness,
   self-harm) get emergency guidance and an urgent handoff. The reply is also checked: dosage or medicine advice in the AI's
   output is blocked and handed to staff.

Languages: English, Hinglish (Hindi in Latin letters) and Hindi (Devanagari). The language is picked from the message itself.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.onboarding import OnboardingRun
from app.models.tenant import Tenant
from app.services.ai import agent as ai_agent

log = logging.getLogger(__name__)

HEALTH_INDUSTRIES = ("clinic",)

# ---- scope rules -------------------------------------------------------------------------------------------------------------

_OUT_OF_SCOPE = re.compile(
    r"\b(poem|poetry|essay|short story|joke|homework|assignment|coding|python|javascript|java|sql|regex|algorithm|"
    r"write (me )?(a|an|some) (program|script|function|code|song)|capital of|prime minister|president|election|politics|"
    r"solve|equation|math problem|who won the match|movie plot)\b|"
    r"\b(kavita|nibandh|kahani|mantri|chunav|कविता|निबंध|कहानी|मंत्री|चुनाव)\b",
    re.IGNORECASE,
)
_IN_SCOPE = re.compile(
    r"\b(hi|hello|hey|hii|namaste|thanks|thank you|ok|okay|bye|good (morning|evening|afternoon)|price|prices|cost|fee|fees|timing|timings|"
    r"open|close|closing|book|booking|appointment|slot|order|delivery|refund|return|payment|pay|service|services|offer|discount|"
    r"location|address|available|class|trial|membership|product|shipping|hours|when|where|how much|kitna|kab|kahan|"
    r"clinic|doctor|timing|timings)\b|नमस्ते|धन्यवाद|कीमत|दाम|समय|बुकिंग|ऑर्डर|पेमेंट|डिलीवरी|अपॉइंटमेंट|खुला|खुलता|रिफंड",
    re.IGNORECASE,
)

REFUSAL = {
    "en": "Sorry, I can only help with questions about {business}. Ask me about our services, prices, timings, orders or bookings.",
    "hinglish": "Maaf kijiye, main sirf {business} ke baare mein madad kar sakta hoon. Aap hamari services, prices, timings, orders ya bookings ke baare mein pooch sakte hain.",
    "hi": "क्षमा करें, मैं केवल {business} से जुड़े सवालों में मदद कर सकता हूँ। आप हमारी सेवाओं, कीमतों, समय, ऑर्डर या बुकिंग के बारे में पूछ सकते हैं।",
}

# ---- health rules ------------------------------------------------------------------------------------------------------------

_EMERGENCY = re.compile(
    r"chest pain|pain in (my |the )?chest|can'?t breathe|cannot breathe|can not breathe|difficulty breathing|trouble breathing|"
    r"heavy bleeding|bleeding (heavily|a lot|badly)|unconscious|passed out|not responding|seizure|stroke|heart attack|"
    r"suicid|kill myself|want to die|end my life|overdose|poisoned|"
    r"seene (mein|me) dard|saans nahi|saas nahi|behosh|bahut zyada khoon|zehar|khudkhushi|"
    r"सीने में दर्द|सांस नहीं|बेहोश|खून बह|आत्महत्या|ज़हर|जहर",
    re.IGNORECASE,
)
_MEDICAL = re.compile(
    r"\b(symptoms?|diagnos\w*|medicines?|medication|tablets?|dosage|dose|side effects?|prescription|test results?|lab report|blood report|"
    r"fever|pain|infection|rash|pregnan\w*|cough|vomit\w*|diarrh\w*|allerg\w*|paracetamol|antibiotics?|syrup|mg|ml|"
    r"dawai|dawa|bukhar|dard|khansi|ulti|dast|goli|report kya|tablet kitni|kitni goli)\b|"
    r"दवा|बुखार|दर्द|खांसी|गोली|बीमारी",
    re.IGNORECASE,
)
_DOSAGE_OUTPUT = re.compile(
    r"\b\d+(\.\d+)?\s?(mg|ml|mcg|gm?|tablets?|tabs?|capsules?|drops|units?)\b|"
    r"\b(once|twice|thrice|one|two|three|\d+)\s+(times?|x)\s+(a|per)\s+day\b|"
    r"\b(take|consume|swallow)\s+\w*\s*(tablet|tablets|capsule|syrup|medicine|dose|dawai|goli)\b|"
    r"दिन में \d+|दिन में (एक|दो|तीन) बार",
    re.IGNORECASE,
)
_OFF_BUSINESS_OUTPUT = re.compile(r"```|\bdef \w+\(|\bfunction\s*\(|\bclass \w+:|<\?php|\bSELECT\b.*\bFROM\b", re.IGNORECASE)

SAFE_HEALTH = {
    "en": "Please consult the doctor for this. I've let our staff know and someone will reply to you shortly.",
    "hinglish": "Iske liye kripya doctor se consult karein. Maine hamare staff ko bata diya hai, koi jaldi aapse baat karega.",
    "hi": "इसके लिए कृपया डॉक्टर से सलाह लें। मैंने हमारी टीम को बता दिया है, कोई जल्द ही आपसे संपर्क करेगा।",
}
EMERGENCY = {
    "en": "If this is an emergency, please call 112 or come to the clinic right away. I've also alerted our staff.",
    "hinglish": "Agar yeh emergency hai to turant 112 par call karein ya clinic aayein. Maine staff ko bhi alert kar diya hai.",
    "hi": "यदि यह आपात स्थिति है, तो तुरंत 112 पर कॉल करें या क्लिनिक आएं। मैंने टीम को भी सूचित कर दिया है।",
}

_HINGLISH = re.compile(r"\b(kya|hai|hain|aap|mujhe|batao|chahiye|kab|kitna|kitni|nahi|mein|mera|meri|dawai|bukhar|dard|kaise|kahan)\b", re.IGNORECASE)
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")


def language(text: str) -> str:
    if _DEVANAGARI.search(text or ""):
        return "hi"
    if _HINGLISH.search(text or ""):
        return "hinglish"
    return "en"


@dataclass(frozen=True)
class Verdict:
    kind: str  # "ok" | "out_of_scope" | "health_handoff" | "health_emergency"
    reason: str = ""


def is_health_text_rule(text: str) -> str | None:
    if _EMERGENCY.search(text or ""):
        return "health_emergency"
    if _MEDICAL.search(text or ""):
        return "health_handoff"
    return None


def scope_rule(text: str) -> str | None:
    """Rules only: 'out', 'in', or None when the rules are unsure (only then is the model asked)."""
    t = text or ""
    out, inn = bool(_OUT_OF_SCOPE.search(t)), bool(_IN_SCOPE.search(t))
    if out and not inn:
        return "out"
    if inn and not out:
        return "in"
    return None


SCOPE_PROMPT = (
    "Classify one customer WhatsApp message for a business assistant. Reply with exactly one word: IN if it is about this business "
    "(its services, prices, timings, orders, bookings, payments, or a greeting or small talk), or OUT if it is general knowledge, "
    "code, homework, essays, poems, other companies, politics or anything unrelated to a business. No other text."
)


async def classify_scope(db: AsyncSession, tenant: Tenant, text: str, *, button: bool = False) -> str:
    """'in' or 'out'. Button replies to our own messages are always in scope. The rules decide when they can; the model
    is asked only when the rules are unsure; with no AI key or a model error, an unsure message stays in scope."""
    if button:
        return "in"
    rule = scope_rule(text)
    if rule is not None:
        return rule
    try:
        conn = ai_agent.connection(tenant)
        raw = await ai_agent.complete(conn.key, system=SCOPE_PROMPT, messages=[{"role": "user", "content": (text or "")[:500]}],
                                      model=conn.model, provider=conn.provider, max_tokens=5)
    except Exception as exc:  # noqa: BLE001 — no key, provider error, or a test double: fall back to the rules
        log.info("scope classifier unavailable, using rules: %s", exc)
        return rule
    word = (raw or "").strip().split()[0].strip(".,:;!").upper() if (raw or "").strip() else ""
    if word == "OUT":
        return "out"
    if word == "IN":
        return "in"
    return "in"  # unsure and the model did not say OUT: stay in scope


async def is_health_workspace(db: AsyncSession, tenant: Tenant) -> bool:
    if (tenant.settings or {}).get("health_business") is True:
        return True
    run = (await db.execute(select(OnboardingRun).where(OnboardingRun.tenant_id == tenant.id, OnboardingRun.industry.in_(HEALTH_INDUSTRIES))
                            .order_by(OnboardingRun.created_at.desc()).limit(1))).scalar_one_or_none()
    return run is not None


def output_block(reply: str, *, health: bool) -> str | None:
    """Why the model's reply must not be sent as written, or None."""
    if _OFF_BUSINESS_OUTPUT.search(reply or ""):
        return "off_business"
    if health and _DOSAGE_OUTPUT.search(reply or ""):
        return "health_dosage"
    return None


def refusal_text(text: str, business: str) -> str:
    return REFUSAL[language(text)].format(business=business)


def health_text(kind: str, text: str) -> str:
    table = EMERGENCY if kind == "health_emergency" else SAFE_HEALTH
    return table[language(text)]

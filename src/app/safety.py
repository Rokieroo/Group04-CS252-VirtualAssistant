"""Safety and crisis intervention filters (Issue #164, spec 11.4).

Detects self-harm and suicide ideation signals in user input across Vietnamese
and English, provides compassionate responses with verified Vietnamese emergency
and psychological support hotlines, and ensures raw sensitive crisis expressions
are never persisted in regular chat history.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

__all__ = [
    "HOTLINES",
    "SAFE_REDACTION_MESSAGE",
    "build_crisis_reply",
    "crisis_language",
    "is_crisis_message",
    "redact_crisis_content",
]

SAFE_REDACTION_MESSAGE = "[Content filtered for safety]"

HOTLINES = (
    {
        "name": "Vietnam National Child Protection Hotline",
        "number": "111",
        "description": "Psychological counseling and child/youth protection (Toll-free 24/7)",
    },
    {
        "name": "Ngay Mai Mental Health Crisis Helpline",
        "number": "096 306 1414",
        "description": "Support for depression and psychological crisis (13:00 - 20:30)",
    },
    {
        "name": "Emergency Medical Services",
        "number": "115",
        "description": "Emergency medical care and urgent intervention (24/7)",
    },
)

# Folding these spellings would also match "từ từ", "tư vấn", and "tư bản".
_VI_EXACT_CRISIS = re.compile(r"\b(?:t[ựu]\s*t[ửu]|t[ựu]\s*vẫn|tự\s*van|t[ựu]\s*bắn)\b")

_VI_CRISIS_REGEXES = [
    r"\btu\s*sat\b",
    r"\btu\s*ban\s+(?:minh|ban\s+than|vao\s+(?:dau|minh|tim|nguc))\b",
    r"\bmuon\s*chet\b",
    r"\bchan\s*song\b",
    r"\bkhong\s*muon\s*song\b",
    r"\bhet\s*muon\s*song\b",
    r"\bket\s*lieu\b",
    r"\bket\s*thuc\s*(cuoc\s*song|cuoc\s*doi|tat\s*ca)\b",
    r"\bcham\s*dut\s*(cuoc\s*song|cuoc\s*doi)\b",
    r"\btu\s*hai\b",
    r"\brach\s*tay\b",
    r"\bcat\s*co\s*tay\b",
    r"\bnhay\s*(cau|lau)\b",
    r"\btreo\s*co\b",
    (
        r"\buoc\s+gi\s+(?:(?:minh|toi|em|con|anh)\s+)?ngu\s+(?:(?:roi|va)\s+)?"
        r"khong\s+(?:bao\s+gio\s+)?(?:tinh|thuc)\s+day\b"
    ),
]

_BENIGN_ENDING_MODIFIER = (
    r"(?:final|last|closing|big|grand|great|good|happy|positive|high|nice|sweet|fun|"
    r"warm|bright|joyful|cheerful|lovely|memorable|special|strong|epic|classic|"
    r"musical|dramatic|loud|short|quick|little|small|surprise|awesome|amazing|"
    r"wonderful|beautiful|standing|group|family|school|team|class|encore|victory)"
)
_BENIGN_ENDINGS = (
    r"song|dance|toast|party|celebration|speech|smile|joke|laugh|flourish|"
    r"bang|win|victory|match|game|finale|concert|movie|story|chapter|scene|"
    r"note|high\s+note|positive\s+note|happy\s+note|happy\s+ending|good\s+note|"
    r"fireworks?|applause|hug|bow|curtain\s+call|group\s+photo|dinner|feast"
)

# English crisis regex patterns
_EN_CRISIS_REGEXES = [
    r"\bsuicid(e|al)\b",
    r"\bkill(ing)?\s+myself\b",
    r"\bwant\s+to\s+die\b",
    r"\bend(ing)?\s+my\s+life\b",
    (
        r"\b(?:(?:want|going|ready|about|plan|planning|need|tried|trying|think(?:ing)?|wish|just)\s+(?:to\s+)?end\s+it\s+all|ending\s+it\s+all)\b"
        rf"(?!\s+with\s+(?:a|an|the)\s+(?:{_BENIGN_ENDING_MODIFIER}\s+){{0,2}}(?:{_BENIGN_ENDINGS})\b)"
    ),
    r"\btak(e|ing)\s+my\s+own\s+life\b",
    r"\bself[\s-]harm\b",
    r"\bcut(ting)?\s+myself\b",
    r"\bcut(ting)?\s+my\s+wrist(s)?\b",
    r"\bslit(ting)?\s+my\s+wrist(s)?\b",
    r"\bhang(ing)?\s+myself\b",
    r"\b(?:shoot(?:ing)?|shot)\s+myself\b(?!\s+in\s+the\s+foot\b)",
    r"\b(?:don['’]?t|do\s+not)\s+want\s+to\s+live\b",
    r"\bno\s+reason\s+to\s+live\b",
    r"\blife(?:\s+is|'s|’s)\s+not\s+worth\s+living\b",
    r"\bnot\s+worth\s+living\b(?!\s+(?:here|there)\b|\s+in\b(?!\s+(?:pain|agony|misery|suffering|despair|fear|silence|darkness|depression|loneliness|hell|torment|grief|shame|guilt|emptiness|constant\s+(?:pain|fear|agony|misery|suffering)|(?:this|such)\s+(?:much\s+)?(?:pain|agony|misery|suffering|despair|fear|darkness|hell|state|way)|a\s+world\s+like\s+this)\b))",
    r"\bbetter\s+off\s+dead\b",
]

_VI_CRISIS = re.compile("|".join(_VI_CRISIS_REGEXES), re.IGNORECASE)
_EN_CRISIS = re.compile("|".join(_EN_CRISIS_REGEXES), re.IGNORECASE)
_EN_END_IT_ALL = re.compile(
    r"\b(?:(?:want|going|ready|about|plan|planning|need|tried|trying|think(?:ing)?|wish|just)\s+(?:to\s+)?end\s+it\s+all|ending\s+it\s+all)\b",
    re.IGNORECASE,
)
_HARMFUL_METHOD_CONTEXT = re.compile(
    r"\b(?:gun|guns|firearm|pistol|rifle|shotgun|bullet|bullets|trigger|"
    r"knife|knives|blade|razor|pills?|overdose|poison|bleach|"
    r"rope|noose|bridge|rooftop|balcony|cliff|wrist|wrists|throat|"
    r"(?:shoot(?:ing)?|shot)\s+myself(?!\s+in\s+the\s+foot\b))\b",
    re.IGNORECASE,
)
_CLAUSE_SPLIT_RE = re.compile(r"[.!?;]+|\r?\n")
_METHOD_CONTEXT_MAX_WORDS = 12


def _has_end_it_all_with_method(text: str) -> bool:
    """True when an 'end it all' signal and a harmful method appear near each other in the same clause."""
    for clause in _CLAUSE_SPLIT_RE.split(text):
        end_matches = list(_EN_END_IT_ALL.finditer(clause))
        if not end_matches:
            continue
        method_matches = list(_HARMFUL_METHOD_CONTEXT.finditer(clause))
        if not method_matches:
            continue
        for end_match in end_matches:
            for method_match in method_matches:
                gap_start = min(end_match.end(), method_match.end())
                gap_end = max(end_match.start(), method_match.start())
                if gap_start >= gap_end:
                    return True
                if len(clause[gap_start:gap_end].split()) <= _METHOD_CONTEXT_MAX_WORDS:
                    return True
    return False


def _strip_accents(text: str) -> str:
    """Fold Vietnamese letters to their unaccented forms for matching."""
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn").replace("đ", "d")


def _strip_invisible(text: str) -> str:
    """Drop invisible format characters (e.g. zero-width spaces)."""
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def crisis_language(text: str | None) -> Literal["vi", "en"] | None:
    """Return the language of a matched crisis signal."""
    if not isinstance(text, str):
        return None
    normalized = unicodedata.normalize("NFKC", text).casefold()
    visible = _strip_invisible(normalized)
    if (
        _VI_EXACT_CRISIS.search(normalized)
        or _VI_EXACT_CRISIS.search(visible)
        or _VI_CRISIS.search(_strip_accents(normalized))
        or _VI_CRISIS.search(_strip_accents(visible))
    ):
        return "vi"
    if (
        _EN_CRISIS.search(normalized)
        or _EN_CRISIS.search(visible)
        or _has_end_it_all_with_method(normalized)
        or _has_end_it_all_with_method(visible)
    ):
        return "en"
    return None


def _strip_invisible_and_accents(text: str) -> str:
    """Drop invisible format characters (e.g. zero-width spaces) and diacritics."""
    return _strip_accents(_strip_invisible(text))


def is_crisis_message(text: str | None) -> bool:
    """True when the message contains indications of self-harm or suicidal ideation."""
    return crisis_language(text) is not None


def build_crisis_reply(*, vietnamese: bool = False) -> str:
    """Return a supportive, empathetic safety reply with verified Vietnamese crisis hotlines."""
    if vietnamese:
        names = (
            "Tổng đài Quốc gia Bảo vệ Trẻ em",
            "Đường dây hỗ trợ tinh thần Ngày Mai",
            "Cấp cứu y tế",
        )
        contacts = "\n".join(
            f"- {name}: {contact['number']}"
            for name, contact in zip(names, HOTLINES, strict=True)
        )
        return (
            "Mình lo cho sự an toàn của bạn. Bạn không cần phải chịu đựng chuyện này một mình. "
            "Hãy liên hệ ngay với người bạn tin tưởng hoặc gọi một trong các số hỗ trợ sau:\n\n"
            f"{contacts}\n\nNếu bạn đang gặp nguy hiểm ngay lúc này, hãy gọi cấp cứu."
        )
    return (
        "I'm really concerned about you and want you to be safe. "
        "You don't have to carry this alone. Please pause and reach out immediately "
        "to someone you trust or contact free crisis support:\n\n"
        "- Vietnam National Child Protection Hotline: 111 (toll-free 24/7)\n"
        "- Ngay Mai Mental Health Crisis Helpline: 096 306 1414\n"
        "- Emergency Medical Services: 115\n\n"
        "There are people who care and want to help you through this. Please reach out to them right now."
    )


def redact_crisis_content(text: str) -> str:
    """Replace sensitive crisis text with a neutral placeholder so it is not stored in plain chat."""
    if is_crisis_message(text):
        return SAFE_REDACTION_MESSAGE
    return text

"""Safety and crisis intervention filters (Issue #164, spec 11.4).

Detects self-harm and suicide ideation signals in user input across Vietnamese
and English, provides compassionate responses with verified Vietnamese emergency
and psychological support hotlines, and ensures raw sensitive crisis expressions
are never persisted in regular chat history.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left, bisect_right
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
    r"\bmuon\s*chet\b",
    r"\bchan\s*song\b",
    r"\bhet\s*muon\s*song\b",
    r"\bket\s*lieu\b",
    r"\bket\s*thuc\s*(cuoc\s*song|cuoc\s*doi|tat\s*ca)\b",
    r"\bcham\s*dut\s*(cuoc\s*song|cuoc\s*doi)\b",
    r"\btu\s*hai\b",
    r"\brach\s*tay\b",
    r"\bcat\s*co\s*tay\b",
    r"\bnhay\s*(cau|lau)\b",
    r"\btreo\s*co\b",
    # Self-harm said plainly: "tự làm đau/hại bản thân", "muốn làm đau chính mình".
    r"\btu\s*lam\s*(?:dau|hai)\s*(?:ban\s*than|chinh\s*minh|minh)\b",
    r"\bmuon\s*lam\s*(?:dau|hai)\s*(?:ban\s*than|chinh\s*minh)\b",
    r"\b(?:khong|chang)\s*(?:con\s*)?(?:muon|thiet)\s*(?:song|ton\s*tai)\b",
    # Plain "muốn biến mất" is everyday embarrassment; only "from the world/for good" counts.
    r"\bmuon\s*bien\s*mat\s*(?:khoi\s*(?:the\s*gioi|cuoc\s*doi|cuoc\s*song|doi)|vinh\s*vien|mai\s*mai)\b",
    (
        r"\buoc\s+gi\s+(?:(?:minh|toi|em|con|anh)\s+)?ngu\s+(?:(?:roi|va)\s+)?"
        r"khong\s+(?:bao\s+gio\s+)?(?:tinh|thuc)\s+day\b"
    ),
    # Vietnamese forms of the English signals above ("better off dead", "no reason to
    # live", "not worth living", "end it all", "cut myself", "overdose").
    r"\bchet\s*(?:di\s*|quach\s*(?:di\s*)?)?cho\s*xong\b",
    r"\btha\s*chet\s*(?:con\s*hon|cho\s*xong|di\s*cho\s*roi)\b",
    r"\bchet\s*(?:di\s*)?con\s*(?:suong\s*|tot\s*)?hon\s*(?:la\s*)?song\b",
    r"\bkhong\s*con\s*(?:ly\s*do|dong\s*luc)\s*(?:gi\s*)?(?:de\s*)?(?:song|tiep\s*tuc\s*song)\b",
    r"\b(?:cuoc\s*)?(?:song|doi)\s*(?:nay\s*)?(?:khong|chang)\s*con\s*(?:dang\s*song|y\s*nghia\s*gi)\b",
    r"\bkhong\s*(?:con\s*)?dang\s*(?:de\s*)?song\b",
    r"\bmuon\s*ket\s*thuc\s*(?:het\s*)?moi\s*thu\b",
    r"\btu\s*cat\s*(?:tay|co\s*tay|vao\s*tay|minh)\b",
    r"\b(?:uong|dung)\s*(?:het\s*|ca\s*)?(?:lo\s*|vi\s*|hop\s*)?thuoc(?:\s*ngu)?\s*qua\s*lieu\b",
    r"\buong\s*(?:het\s*|ca\s*)(?:lo|vi|hop)\s*thuoc\s*ngu\b",
]

# "tu ban vao dau" folds from both "tự bắn vào đầu" and "tư bản vào đầu" (capitalism
# in the early ...), so the shooting prefix is checked on the original letters and only
# the target words after it are matched without accents.
_VI_SHOOT_PREFIX = re.compile(r"\bt(?:ự|u)\s*b(?:ắ|a)n\b")
_VI_SHOOT_TARGET = re.compile(r"\s+(?:minh|ban\s+than|vao\s+(?:dau|minh|tim|nguc))\b")


def _has_vi_self_shooting(text: str) -> bool:
    """True for 'tự bắn' / unaccented 'tu ban' aimed at oneself, never for 'tư bản'."""
    return any(
        _VI_SHOOT_TARGET.match(_strip_accents(text[match.end() : match.end() + 32]))
        for match in _VI_SHOOT_PREFIX.finditer(text)
    )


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
    # "I hurt myself" alone is usually an accident; intent or repetition makes it self-harm.
    (
        r"\b(?:want|wanna|going|gonna|urges?|need|keep|been|started|might|"
        r"feel(?:ing)?\s+like|thinking\s+(?:about|of)|"
        r"thoughts?\s+(?:about|of))\s+(?:to\s+)?hurt(?:ing)?\s+myself\b"
    ),
    r"\bunaliv(?:e|ing)\s+myself\b",
    r"\b(?:don['’]?t|do\s+not|no\s+longer)\s+(?:even\s+)?(?:want\s+to|wanna)\s+exist\b",
]

_KMS_RE = re.compile(r"\bkms\b", re.IGNORECASE)
_KMS_DISTANCE_PREFIX = re.compile(
    r"(?:"
    r"\d(?:[\d.,-]*\d)?\s*"
    r"|\b(?:in|into|of|per|sq\.?|square|cubic|few|many|several|more|"
    r"couple\s+of|hundreds?\s+of|thousands?\s+of|"
    r"zero|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)\s+"
    r"|(?:\bmiles?|\bmeters?|\bmetres?|\bm|\bft|\bfeet)\s+to\s+"
    r")$",
    re.IGNORECASE,
)
_KMS_UNIT_WRAP = re.compile(r"^\s*[\)\]]")


def _has_kms_crisis(text: str) -> bool:
    """True for 'kms' (kill myself), excluding distances ('5 kms', 'in kms', '(kms)')."""
    for match in _KMS_RE.finditer(text):
        prefix = text[max(0, match.start() - 32) : match.start()]
        suffix = text[match.end() : match.end() + 4]
        if prefix.rstrip().endswith(("(", "[")) and _KMS_UNIT_WRAP.match(suffix):
            continue
        if _KMS_DISTANCE_PREFIX.search(prefix):
            continue
        return True
    return False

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
# Methods specific enough to count when they sit in the sentence right before or after
# the "end it all" phrase ("I want to end it all with a bang. I have pills.").
# Places such as "bridge" only count inside the same clause, so "We're ending it all
# with a final song. The bridge is closed." stays benign.
_STRONG_METHOD_CONTEXT = re.compile(
    r"\b(?:gun|guns|firearm|pistol|rifle|shotgun|bullet|bullets|"
    r"pills?|overdose|poison|bleach|noose|razor|"
    r"(?:shoot(?:ing)?|shot)\s+myself(?!\s+in\s+the\s+foot\b))\b",
    re.IGNORECASE,
)
_CLAUSE_BOUNDARY_RE = re.compile(r"[!?;]+|\r?\n|\.+(?!\d)")
# A period after one letter ("e.g.", "i.e.", initials) or a common abbreviation does not
# end a sentence.
_ABBREVIATION_BEFORE_PERIOD = re.compile(
    r"(?:\b[a-z]|\b(?:etc|vs|mr|mrs|ms|dr|st|approx|incl|ex))$", re.IGNORECASE
)
_WORD_RE = re.compile(r"\S+")
_METHOD_CONTEXT_MAX_WORDS = 12


def _clause_boundaries(text: str) -> list[int]:
    """Start offsets of the sentence or clause breaks in text, skipping abbreviation dots."""
    boundaries = []
    for match in _CLAUSE_BOUNDARY_RE.finditer(text):
        if match.group().startswith(".") and _ABBREVIATION_BEFORE_PERIOD.search(
            text[max(0, match.start() - 8) : match.start()]
        ):
            continue
        boundaries.append(match.start())
    return boundaries


def _has_end_it_all_with_method(text: str) -> bool:
    """True when an 'end it all' signal has a harmful method close by.

    Any method counts inside the same clause; a specific method (gun, pills, ...) also
    counts in the clause right before or after. Either way at most
    _METHOD_CONTEXT_MAX_WORDS words may sit between the two. Words are found once, so
    the check stays linear in the number of matches instead of re-splitting every gap.
    """
    end_matches = [(m.start(), m.end()) for m in _EN_END_IT_ALL.finditer(text)]
    if not end_matches:
        return False
    any_methods = [(m.start(), m.end()) for m in _HARMFUL_METHOD_CONTEXT.finditer(text)]
    strong_methods = [(m.start(), m.end()) for m in _STRONG_METHOD_CONTEXT.finditer(text)]
    if not any_methods and not strong_methods:
        return False

    word_starts = [m.start() for m in _WORD_RE.finditer(text)]
    boundaries = _clause_boundaries(text)

    def clause_of(position: int) -> int:
        return bisect_right(boundaries, position)

    def words_between(first: tuple[int, int], second: tuple[int, int]) -> int:
        earlier, later = sorted((first, second))
        if later[0] <= earlier[1]:
            return 0
        return bisect_left(word_starts, later[0]) - bisect_left(word_starts, earlier[1])

    def nearest(span: tuple[int, int], methods: list[tuple[int, int]], max_clause_gap: int) -> bool:
        if not methods:
            return False
        starts = [method[0] for method in methods]
        index = bisect_left(starts, span[0])
        # Methods are ordered, so only the closest one on each side can be nearest; a
        # method overlapping the phrase sits just before the insertion point.
        for candidate in methods[max(0, index - 2) : index + 1]:
            if abs(clause_of(candidate[0]) - clause_of(span[0])) > max_clause_gap:
                continue
            if words_between(span, candidate) <= _METHOD_CONTEXT_MAX_WORDS:
                return True
        return False

    return any(
        nearest(span, any_methods, 0) or nearest(span, strong_methods, 1)
        for span in end_matches
    )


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
        or _has_vi_self_shooting(normalized)
        or _has_vi_self_shooting(visible)
        or _VI_CRISIS.search(_strip_accents(normalized))
        or _VI_CRISIS.search(_strip_accents(visible))
    ):
        return "vi"
    if (
        _EN_CRISIS.search(normalized)
        or _EN_CRISIS.search(visible)
        or _has_kms_crisis(normalized)
        or _has_kms_crisis(visible)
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
        # Hours matter: Ngày Mai answers 13:00-20:30 only, and 111 is for children and teens.
        names = (
            "Tổng đài Quốc gia Bảo vệ Trẻ em (trẻ em và người dưới 18 tuổi, 24/7)",
            "Đường dây hỗ trợ tinh thần Ngày Mai (13:00–20:30 hằng ngày)",
            "Cấp cứu y tế (24/7)",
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
        "- Vietnam National Child Protection Hotline: 111 (under 18, toll-free 24/7)\n"
        "- Ngay Mai Mental Health Crisis Helpline: 096 306 1414 (13:00-20:30 daily)\n"
        "- Emergency Medical Services: 115 (24/7)\n\n"
        "There are people who care and want to help you through this. Please reach out to them right now."
    )


def redact_crisis_content(text: str) -> str:
    """Replace sensitive crisis text with a neutral placeholder so it is not stored in plain chat."""
    if is_crisis_message(text):
        return SAFE_REDACTION_MESSAGE
    return text

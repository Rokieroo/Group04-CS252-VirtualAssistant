"""Clause splitting, quoted-span stripping, intent/negation guards, and trigger regexes.

Pure domain module (ADR 003): no HTTP, database, or LLM dependencies.
"""

from __future__ import annotations

import re
from unicodedata import normalize

from app.companion.actions.models import CurrentSettings
from app.companion.mina import MinaLanguage, fold_text, mina_language


# Re-export fold_text helper keeping punctuation for date/time parsing.
def fold_keep_punct(text: str) -> str:
    return fold_text(text, keep_punct=True)


QUOTED_SPAN_RE = re.compile(
    r"```[\s\S]*?```|`[^`]*`|\"[^\"]*\"|“[^”]*”|(?:^|(?<!\w))['‘][^'‘’\n]*['’](?!\w)"
)

_VI_ACTION_HINT_RE = re.compile(
    r"\b(?:doi|chuyen|tat|bat|them|xoa|bo|xep|sap xep|lich|nhac nho|huong dan|"
    r"ngon ngu|giao dien|tinh cach|gioi han|phut|gio|tieng|ruoi|tuan|ngay mai|"
    r"hom nay|thu [2-7]|thu (?:hai|ba|tu|nam|sau|bay)|chu nhat|sang|chieu|toi|"
    r"ban|ranh|giup|minh|to|chi|mat khau|tai khoan|che do|cap hoc|khong|dung)\b"
)
_EN_ACTION_HINT_RE = re.compile(
    r"\b(?:change|switch|set|update|turn|enable|disable|hide|show|add|remove|"
    r"delete|block|replan|reschedule|schedule|daily|weekly|limit|reminder|"
    r"reminders|guide|language|interface|personality|tone|warm|direct|playful|"
    r"busy|available|availability|tomorrow|today|tonight|morning|afternoon|"
    r"evening|monday|tuesday|wednesday|thursday|friday|saturday|sunday|hours?|"
    r"minutes?|mins?|half|password|email|account|please|my|the|for|from|to|"
    r"off|on|meeting|class|exam|english|vietnamese)\b"
)

_HYPOTHETICAL_RE = re.compile(
    r"\b(?:what if|if i|if we|if you|suppose|assuming|imagine|hypothetically|"
    r"in case i|whether (?:i|to)|thinking about|wondering if|wonder if|"
    r"maybe i should|might want to|mentioned|talked about|read about|"
    r"someone said|my friend said|docs say|the docs say|asked me to|"
    r"neu (?:minh|toi|em|anh|chi|to|ban|ta)|gia su|gia dinh|biet dau|tuong tuong|"
    r"khong biet co nen|lieu co nen|thi sao|se ra sao|nhac den|noi ve|"
    r"doc thay|ban minh noi|ban minh nhan|ai do noi|tai lieu ghi)\b"
)

_INFO_QUESTION_RE = re.compile(
    r"\b(?:how (?:do|can|to|does|would|should) (?:i|we|you)?|where (?:do|can|to|is|are)|"
    r"what (?:is|are|does|do|would|happens?)|why (?:do|does|did|is|are|should)|"
    r"is it possible to|can i\b|could i\b|may i\b|am i able to|do you know how|"
    r"lam sao|lam the nao|bang cach nao|cach nao|o dau|cho nao|la gi|nghia la|"
    r"co nghia|tai sao|vi sao|nhu the nao|bao nhieu la|"
    r"(?:minh|toi|em|anh|chi|to) co the\b|"
    r"(?<!ban )(?<!mina )(?<!em )co (?:the )?(?:doi|chuyen|tat|bat|them|xoa|xep|sap xep|cap nhat)\b|"
    r"co (?:doi|chuyen|tat|bat|them|xoa|xep|sap xep|cap nhat) duoc\b)\b"
)

_POLITE_QUESTION_CUE_RE = re.compile(
    r"\b(?:can you|could you|would you|will you|please|giup|ho (?:minh|em|anh|chi|to|toi)|"
    r"cho (?:minh|em|anh|chi|to|toi)|(?:duoc|dc)\s+khong|duoc k\b|nhe|nha|"
    r"(?:ban|mina|em) co the)\b"
)

_EN_NEGATION_RE = re.compile(
    r"\b(?:don't|dont|do not|didn't|didnt|did not|won't|wont|will not|"
    r"wouldn't|wouldnt|would not|can't|cant|cannot|can not|couldn't|couldnt|"
    r"shouldn't|shouldnt|should not|never|avoid|without|no need to|"
    r"rather than|instead of|not going to|don t|do n't|"
    r"stop\s+(?:changing|updating|switching|replanning|trying|editing|modifying))\b"
    r"|\bnot\s+(?:change|switch|set|update|turn|enable|disable|add|remove|delete|"
    r"replan|reschedule|busy|available|free|want|need)\b"
    r"|^\s*no(?:\s*,|\s+(?:need|thanks|thank you|way|longer|more|change|replan)\b)"
)

_VI_ACCENTED_NEGATION_RE = re.compile(r"\b(?:đừng|tránh)\b")

_VI_NEGATION_RE = re.compile(
    r"\b(?:khong|ko|chua|chang|khong muon|khong can|khong phai|thoi dung|"
    r"dung co|ngung)\b"
    r"|\bdung\s+(?:doi|chuyen|dat|sua|cap nhat|chinh|tat|bat|mo|an|hien|dong|"
    r"them|tao|chan|xoa|bo|go|huy|xep|sap xep|lap|len|co)\b"
    r"|\btranh\s+(?:doi|chuyen|tat|bat|them|xoa|xep|sap xep|lich|ban|khung\s+gio|buoi|ngay|gio|thu\s*(?:[2-7]|hai|ba|tu|bon|nam|sau|bay)|chu\s+nhat|cn)\b"
    r"|(?:^|\s)k\s+(?:doi|chuyen|tat|bat|them|xoa|xep|ban|ranh|can|muon)\b"
)

_VI_POLITE_TAIL_RE = re.compile(
    r"\b(?:duoc|dc)\s+khong(?:\s+(?:a|nhi|nhe|nha|vay|the|mina))?\s*$"
)

_IMPERATIVE_CUE_RE = re.compile(
    r"\b(?:change|switch|set|update|adjust|make|turn|enable|disable|hide|show|dismiss|"
    r"add|create|block|mark|remove|delete|drop|clear|replan|reschedule|rearrange|"
    r"rebuild|reorganize|plan|schedule|use|speak|reply|put|keep|verify|confirm|please|help|"
    r"can you|could you|would you|will you|i want|i d like|i would like|i need|let s|lets|"
    r"doi|chuyen|dat|sua|cap nhat|chinh|tang|giam|tat|bat|mo|an|hien|hien thi|dong|"
    r"them|bo sung|chan|dang ky|xoa|bo|go|huy|xep|sap xep|lap|len|toi uu|dung|noi|"
    r"xac minh|xac nhan|hay|giup|nho|lam on|vui long|muon|can|cho (?:minh|em|anh|chi|to|toi)|nhe|nha)\b"
)

# Forbidden / sensitive settings: Mina must direct the learner to the Settings page.
FORBIDDEN_SETTING_RE = re.compile(
    r"\b(?:"
    r"(?:change|update|reset|set|edit|modify)\s+(?:my\s+|the\s+)?(?:account\s+)?"
    r"(?:password|e-?mail(?:\s+address)?|time\s*zone|account[_\s-]?level|companion[_\s-]?mode|birth[_\s-]?year|name)\b|"
    r"(?:doi|thay doi|sua|cap nhat|dat lai|chuyen)\s+(?:lai\s+)?"
    r"(?:mat khau|pass\b|e-?mail|dia chi mail|mui gio|cap hoc|loai tai khoan|che do(?:\s+(?:mina|ban gai|nguoi yeu|dong hanh|hoc tap|co van|buddy|mentor|girlfriend))?|nam sinh|ten(?:\s+(?:cua minh|tai khoan|hien thi))?)\b|"
    r"(?:switch|change)\s+(?:to\s+)?(?:girlfriend|buddy|mentor)\s+mode\b|"
    r"(?:chuyen|doi|sang|qua|bat|mo|tat)\s+(?:che do\s+)?(?:ban gai|nguoi yeu|girlfriend|buddy|mentor)\b|"
    r"(?:turn\s+(?:off|on)|pause|disable|enable)\s+mina\b|"
    r"(?:tat|bat)\s+mina\b|"
    r"adult[_\s-]?verified|"
    r"(?:verify|confirm)\s+(?:(?:that\s+)?i\s+am\s+|my\s+)?(?:an?\s+)?(?:adult|age|18)\b|"
    r"xac\s+(?:minh|nhan)\s+(?:(?:minh|toi|em|anh|chi|to)\s+)?(?:tuoi|tren\s+18|du\s+18|nguoi\s+lon)\b|"
    r"(?:delete|remove|close|deactivate)\s+(?:my\s+)?account\b|"
    r"(?:xoa|huy|dong)\s+tai khoan\b|"
    r"(?:change|update|remove|revoke|set)\s+(?:my\s+)?parental[_\s-]?consent\b|"
    r"(?:doi|cap nhat|huy|xoa)\s+dong y (?:cua )?phu huynh\b"
    r")\b"
)

# Preference triggers
DAILY_LIMIT_RE = re.compile(
    r"\b(?:"
    r"(?:gioi han|muc toi da|han muc|thoi gian|thoi luong)\s*(?:hoc\s*)?(?:moi ngay|hang ngay|trong ngay|1 ngay|mot ngay)|"
    r"(?:hoc toi da|gioi han hoc)\s*(?:moi ngay|hang ngay|trong ngay)?|"
    r"max[_\s-]*daily[_\s-]*minutes|"
    r"daily\s*(?:study\s*)?(?:limit|cap|max|maximum)|"
    r"max(?:imum)?\s*daily\s*(?:study\s*)?(?:minutes|time|limit|hours?)|"
    r"(?:study\s*)?(?:limit|cap|max(?:imum)?)\s*(?:per|a|each)\s*day"
    r")\b"
)

WEEKLY_HOURS_RE = re.compile(
    r"\b(?:"
    r"(?:so gio|gio hoc|muc tieu|thoi gian hoc|thoi luong hoc|gioi han hoc)\s*(?:moi tuan|hang tuan|trong tuan|1 tuan|mot tuan)|"
    r"(?:gio|tieng)\s*(?:/|moi|hang)\s*tuan|"
    r"weekly[_\s-]*hours|"
    r"weekly\s*(?:study\s*)?(?:hours|goal|target|limit|cap)|"
    r"(?:study\s*)?hours\s*(?:per|a|each)\s*week"
    r")\b"
)

WEEKLY_REMINDER_RE = re.compile(
    r"\b(?:"
    r"nhac nho\s*(?:hang tuan|moi tuan|cuoi tuan|tong ket tuan|tuan)|"
    r"thong bao\s*(?:hang tuan|moi tuan|tong ket tuan)|"
    r"nhac\s*tong ket\s*tuan|"
    r"weekly[_\s-]*(?:summary\s*)?reminders?|"
    r"sunday\s*reminders?|"
    r"weekly\s*notifications?"
    r")\b"
)

GUIDE_RE = re.compile(
    r"\b(?:"
    r"(?:huong dan|chi dan)\s+(?:bat dau|khoi dau|nguoi moi)\b|"
    r"(?:getting started|onboarding)\s+guide\b|"
    r"(?:turn\s+(?:on|off)|enable|disable|hide|show|dismiss)\s+(?:the\s+)?(?:learning\s+)?guide\b|"
    r"(?:bat|tat|an|hien|hien thi|dong)\s+(?:phan\s+|muc\s+)?(?:huong dan|chi dan)\s+(?:hoc tap|su dung|pathly|ung dung)\b|"
    r"guide[_\s-]*enabled"
    r")\b"
)

_THIS_CONTENT = r"this (?:sentence|paragraph|text|passage|question|word|essay|email|doc|problem|one)"
LANGUAGE_CONTENT_EXCLUSION_RE = re.compile(
    r"\b(?:"
    r"dich|tom tat|giai thich|giai|chuyen ngu|dien dat|paraphrase|"
    r"viet\s+(?:lai|doan|bai|cau|code|ham|van|email|thu|bao cao|tu|van ban)|"
    r"cau nay|doan nay|bai nay|tu nay|phan nay|van ban nay|tai lieu nay|email nay|"
    r"de bai nay|noi dung nay|chu nay|khai niem nay|dinh nghia nay|"
    r"ngon ngu lap trinh|ngon ngu may|ngon ngu bac cao|ngon ngu kich ban|ngon ngu hinh thuc|"
    r"translate|write|rewrite|summarize|summarise|explain|proofread|rephrase|answer|"
    + _THIS_CONTENT
    + r"|translate this|"
    r"programming language|assembly language|scripting language|formal language|"
    r"regular language|context free language|natural language"
    r")\b"
)

LANGUAGE_RE = re.compile(
    r"\b(?:"
    r"(?:doi|chuyen|dat|cap nhat|sua|chinh)\s+(?:lai\s+)?(?:ngon ngu|giao dien)(?:\s+(?:ung dung|app|he thong|hien thi|cua mina|cua minh|pathly))?\b|"
    r"(?:ngon ngu|giao dien)(?:\s+(?:ung dung|app|he thong|hien thi|cua mina|pathly))?\s+(?:sang|qua|thanh|la)\b|"
    r"(?:chuyen|doi)\s+(?:ung dung|app|he thong|pathly|mina)\s+(?:sang|qua|thanh)\s+tieng\b|"
    r"(?:chuyen|doi)\s+(?:sang|qua)\s+tieng\s+(?:anh|viet|nhat|han|phap|trung|duc|tay ban nha)\b|"
    r"dung\s+tieng\s+(?:anh|viet|nhat|han|phap|trung|duc|tay ban nha)\s+(?:cho\s+(?:giao dien|ung dung|app|he thong|pathly|mina)|lam\s+ngon ngu(?:\s+(?:giao dien|ung dung|app|he thong|pathly|mina))?)\b|"
    r"(?:change|switch|set|update)\s+(?:my\s+|the\s+|app\s+|ui\s+|interface\s+|mina(?:\s*s)?\s+)?(?:app\s+|ui\s+|interface\s+|display\s+)?(?:language|interface|ui)\b|"
    r"(?:switch|change)\s+(?:the\s+app\s+|pathly\s+|mina\s+|everything\s+)?to\s+(?:english|vietnamese|japanese|korean|french|chinese|spanish|german)\b|"
    r"(?:use|set)\s+(?:english|vietnamese)\s+(?:as\s+(?:my\s+|the\s+)?(?:app\s+|default\s+)?language|for\s+(?:the\s+app|pathly|mina|the\s+interface))\b"
    r")\b"
)

PERSONALITY_RE = re.compile(
    r"\b(?:"
    r"(?:doi|chuyen|chinh|sua|dat|cap nhat)\s+(?:lai\s+)?(?:tinh cach|phong cach|giong dieu|cach noi chuyen)\s+(?:cua\s+)?(?:mina|ban|tro ly)\b|"
    r"(?:doi|chuyen|chinh|sua|dat|cap nhat)\s+(?:lai\s+)?tinh cach\b|"
    r"(?:change|switch|set|update|make)\s+(?:mina(?:\s*s)?|your|companion(?:\s*s)?)\s+(?:personality|tone|style)\b|"
    r"(?:change|switch|set|update)\s+(?:the\s+|my\s+)?personality\b"
    r")\b"
)

_VI_SELF_PRONOUN = r"(?:minh|toi|em|anh|chi|to)"

_VI_NON_BUSY_RE = re.compile(r"\b(?:bạn|bán|bàn|bản)\b", re.IGNORECASE)

BUSY_RE = re.compile(
    r"\b(?:"
    rf"{_VI_SELF_PRONOUN}\s+ban\b|"
    # "bận ngày 26/12" is busy, but "ban ngày" alone is daytime: it needs a date after it.
    r"\bban\s+(?:vao|luc|tu|sang|trua|chieu|toi|dem|hom nay|ngay\s+(?:mai|kia|mot|\d+)|thu|chu nhat|t[2-7]|cn|\d+)|"
    r"(?:them|tao|dat|chan)\s+(?:lich|gio|khung gio|thoi gian)\s*ban|"
    r"chan\s+(?:lich|gio|khung gio)\b|"
    r"(?:i m|i am|im)\s+busy\b|"
    r"(?:add|create|set|mark|put)\s+(?:a\s+|an\s+)?(?:busy\s+(?:block|time|slot)|time\s*off)\b|"
    r"block\s+(?:out\s+)?(?:my\s+)?(?:time|calendar|schedule)\b|"
    r"block\s+(?:out\s+)?(?:today|tomorrow|tonight|this\s+(?:morning|afternoon|evening)|"
    r"next\s+(?:mon|tue|wed|thu|fri|sat|sun)|monday|mon|tuesday|tues|tue|wednesday|wed|"
    r"thursday|thurs|thur|thu|friday|fri|saturday|sat|sunday|sun|\d{1,2})\b"
    r")\b"
)

BUSY_CS_EXCLUSION_RE = re.compile(
    r"\b(?:busy\s+waiting|busy\s+wait|busy\s+loop|spin\s*lock|block\s+cipher|blockchain|"
    r"try\s+catch\s+block|code\s+block|memory\s+block|basic\s+block)\b"
)

AVAIL_ADD_RE = re.compile(
    r"\b(?:"
    r"(?:them|bo sung|dat|cap nhat|dang ky|mo)\s+(?:gio|khung gio|thoi gian|lich)\s*ranh|"
    rf"{_VI_SELF_PRONOUN}\s+ranh\b|"
    r"(?:add|set|include|mark)\s+(?:a\s+|my\s+|some\s+)?(?:free\s+(?:time|slot|window)|availability(?:\s+(?:window|slot|time))?|available\s+(?:time|slot|hours?))|"
    r"(?:i m|i am|im)\s+available\b|"
    # Only with a time ("9am", "14h", "9 to 11", "9 00"), not "free to do problem 2".
    r"(?:(?<=am )|(?<=pm ))(?:i m|i am|im)\s+free\b|"
    r"(?:i m|i am|im)\s+free\b(?=.{0,200}?(?<!\d)\d{1,2}(?:\s*(?:am|pm|h\d*)\b|\s(?:to\s|until\s)?\d))"
    r")\b"
)

AVAIL_CS_EXCLUSION_RE = re.compile(
    r"\b(?:high\s+availability|system\s+availability|service\s+availability|cap\s+theorem|"
    r"tinh\s+kha\s+dung)\b"
)

AVAIL_REMOVE_RE = re.compile(
    r"\b(?:"
    r"(?:xoa|bo|go|huy)\s+(?:gio|khung gio|thoi gian|lich)\s*ranh|"
    r"(?:remove|delete|drop|clear)\s+(?:my\s+|the\s+)?(?:free\s+(?:time|slot|window)|availability(?:\s+(?:window|slot|time))?|available\s+(?:time|slot|hours?))"
    r")\b"
)

REPLAN_RE = re.compile(
    r"\b(?:"
    r"(?:xep lai|sap xep lai|lap lai|len lai|cap nhat lai|dieu chinh lai|toi uu lai)\s+(?:lich hoc|lich|thoi khoa bieu|ke hoach hoc)|"
    r"(?:xep|sap xep|len)\s+(?:lai\s+)?(?:lich hoc|thoi khoa bieu)\b|"
    r"(?:replan|reschedule|rearrange|rebuild|reorganize|re plan|re schedule)\s+(?:my\s+|the\s+)?(?:study\s+)?(?:schedule|plan|calendar|week)\b|"
    r"(?:update|refresh)\s+(?:my\s+)?(?:study\s+)?schedule\b"
    r")\b"
)

REPLAN_CS_EXCLUSION_RE = re.compile(
    r"\b(?:cpu|process|thread|disk|io|packet|round\s+robin|sjf|fcfs|priority|gantt|algorithm|"
    r"bus|train|flight|tien\s+trinh|thuat\s+toan)\b"
)

EXPLICIT_SCHEDULE_CMD_RE = re.compile(
    r"\b(?:"
    r"(?:them|tao|dat|chan|bo sung|dang ky|mo|cap nhat|xoa|bo|go|huy)\s+(?:lich|gio|khung gio|thoi gian)\b|"
    r"(?:add|create|set|mark|put|block|include|remove|delete|drop|clear)\b"
    r")\b"
)

ENABLE_CUE_RE = re.compile(
    r"\b(?:bat(?!\s+dau)|mo|kich hoat|cho phep|hien|hien thi|turn on|enable|activate|resume|show|display|\bon\b)\b"
)
DISABLE_CUE_RE = re.compile(
    r"\b(?:tat|an|dong|huy|bo qua|turn off|disable|mute|pause|hide|dismiss|\boff\b)\b"
)


def detect_action_language(message: str, current_settings: CurrentSettings) -> MinaLanguage:
    """Resolve card/reply language from the message itself first, falling back to settings."""
    if mina_language(message) == "vi":
        return "vi"
    folded = fold_text(message)
    vi_hits = len(_VI_ACTION_HINT_RE.findall(folded))
    en_hits = len(_EN_ACTION_HINT_RE.findall(folded))
    if vi_hits > en_hits:
        return "vi"
    if en_hits > vi_hits:
        return "en"
    if current_settings.language in ("vi", "en"):
        return current_settings.language  # type: ignore[return-value]
    if current_settings.account_level == "k12":
        return "vi"
    return "en"


# Accented words that only look like a negation once folded: "tranh thủ" (make use of)
# folds like "tránh thứ", and "dùng"/"đúng"/"dụng" fold like an unaccented "đừng".
_VI_TRANH_THU_RE = re.compile(r"\btranh\s+thủ\b")
_VI_WORD_RE = re.compile(r"\w+")


def _vi_negation_fold(raw_clause: str, folded_clause: str) -> str:
    """``folded_clause`` without accented words that fold into a Vietnamese negation."""
    nfc = normalize("NFC", raw_clause).casefold()
    masked = _VI_TRANH_THU_RE.sub(" ", nfc)
    masked = _VI_WORD_RE.sub(
        lambda m: " " if m[0] not in ("dung", "đừng") and fold_text(m[0]) == "dung" else m[0],
        masked,
    )
    return folded_clause if masked == nfc else fold_text(masked)


def is_blocked_clause(raw_clause: str, folded_clause: str) -> bool:
    """Return True if the clause is negated, hypothetical, or an info question."""
    if not folded_clause:
        return True
    nfc_clause = normalize("NFC", raw_clause)
    if _HYPOTHETICAL_RE.search(folded_clause):
        return True
    if _INFO_QUESTION_RE.search(folded_clause):
        return True
    norm_en = nfc_clause.casefold().replace("’", "'")
    if _EN_NEGATION_RE.search(norm_en):
        return True
    if _VI_ACCENTED_NEGATION_RE.search(nfc_clause.casefold()):
        return True
    folded_for_vi_neg = _VI_POLITE_TAIL_RE.sub("", _vi_negation_fold(nfc_clause, folded_clause)).strip()
    if _VI_NEGATION_RE.search(folded_for_vi_neg):
        return True
    return bool(
        nfc_clause.rstrip().endswith("?") and not _POLITE_QUESTION_CUE_RE.search(folded_clause)
    )


def has_busy_cue(raw_clause: str, folded_clause: str) -> bool:
    """Match ``BUSY_RE`` while ignoring accented non-busy words that fold to ``ban``."""
    target = folded_clause
    nfc = normalize("NFC", raw_clause)
    if _VI_NON_BUSY_RE.search(nfc):
        target = fold_text(_VI_NON_BUSY_RE.sub(" ", nfc))
    return bool(BUSY_RE.search(target))


def has_imperative_or_schedule_intent(
    folded_clause: str, *, allow_declarative_schedule: bool = False
) -> bool:
    if _IMPERATIVE_CUE_RE.search(folded_clause):
        return True
    if allow_declarative_schedule:
        if re.search(
            rf"\b{_VI_SELF_PRONOUN}\s+(?:ban|ranh|co (?:lich|buoi|cuoc hop|lop|gio|ca|bai thi))\b",
            folded_clause,
        ):
            return True
        if re.search(
            r"\b(?:i m|i am|im)\s+(?:busy|available|free)\b|"
            r"\b(?:i have|i ve got|i got)\s+(?:a\s+)?(?:class|meeting|exam|appointment|shift|lecture)\b",
            folded_clause,
        ):
            return True
        if re.match(r"^(?:ban|ranh|busy|available)\b", folded_clause):
            return True
    return False


def settings_redirect_message(lang: MinaLanguage) -> str:
    if lang == "vi":
        return (
            "Mình không thể thay đổi cài đặt tài khoản, mật khẩu, email hay chế độ nhạy cảm "
            "từ khung chat. Bạn hãy mở trang Cài đặt (Settings) để thực hiện thay đổi này nhé."
        )
    return (
        "I can't change sensitive account, security, or companion mode settings from chat. "
        "Please use the Settings page to make that change."
    )


def split_clauses(cleaned: str) -> list[str]:
    """Split on sentence boundaries while keeping '?' attached to its clause."""
    raw_parts = re.split(r"(?<=[.!?])\s+|\n+|;\s*", cleaned)
    clauses: list[str] = []
    for part in raw_parts:
        part = part.strip()
        if not part:
            continue
        # Split on contrastive conjunctions so a negated half does not taint an affirmative half.
        sub_parts = re.split(r"\b(?:nhưng|nhung|but)\b", part, flags=re.IGNORECASE)
        for sub in sub_parts:
            sub = sub.strip(" ,;")
            if sub:
                clauses.append(sub)
    return clauses

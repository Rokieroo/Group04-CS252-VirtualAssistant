"""Deterministic bilingual parser for Mina companion setting & schedule proposals.

Pure domain logic (ADR 003): no FastAPI, Starlette, or database imports.
Mina never writes directly during chat; this module parses clear imperative requests
in Vietnamese (accent-insensitive) or English into validated action proposals for
the learner to review and confirm via existing endpoints.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal
from unicodedata import combining, normalize
from zoneinfo import ZoneInfo

from app.companion.mina import MinaLanguage, fold_text, mina_language

ActionKind = Literal[
    "update_preferences",
    "update_profile",
    "add_busy_block",
    "set_availability",
    "replan_schedule",
]

MIN_DAILY_MINUTES = 30
MAX_DAILY_MINUTES = 480
MIN_WEEKLY_HOURS = 2
MAX_WEEKLY_HOURS = 30
MAX_RANGE_DAYS = 90

_QUOTED_SPAN_RE = re.compile(
    r"```[\s\S]*?```|`[^`]*`|\"[^\"]*\"|“[^”]*”|(?:^|(?<!\w))['‘][^'‘’\n]*['’](?!\w)"
)

_VI_ACTION_HINT_RE = re.compile(
    r"\b(?:doi|chuyen|tat|bat|them|xoa|bo|xep|sap xep|lich|nhac nho|huong dan|"
    r"ngon ngu|giao dien|tinh cach|gioi han|phut|gio|tieng|ruoi|tuan|ngay mai|"
    r"hom nay|thu [2-7]|thu (?:hai|ba|tu|nam|sau|bay)|chu nhat|sang|chieu|toi|"
    r"ban|ranh|giup|minh|mat khau|tai khoan|che do|cap hoc|khong|dung)\b"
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
    r"neu (?:minh|toi|em|anh|ban|ta)|gia su|gia dinh|biet dau|tuong tuong|"
    r"khong biet co nen|lieu co nen|thi sao|se ra sao|nhac den|noi ve|"
    r"doc thay|ban minh noi|ban minh nhan|ai do noi|tai lieu ghi)\b"
)

_INFO_QUESTION_RE = re.compile(
    r"\b(?:how (?:do|can|to|does|would|should) (?:i|we|you)?|where (?:do|can|to|is|are)|"
    r"what (?:is|are|does|do|would|happens?)|why (?:do|does|did|is|are|should)|"
    r"is it possible to|can i\b|could i\b|may i\b|am i able to|do you know how|"
    r"lam sao|lam the nao|bang cach nao|cach nao|o dau|cho nao|la gi|nghia la|"
    r"co nghia|tai sao|vi sao|nhu the nao|bao nhieu la|"
    r"(?:minh|toi|em|anh) co the\b|"
    r"(?<!ban )(?<!mina )(?<!em )co (?:the )?(?:doi|chuyen|tat|bat|them|xoa|xep|sap xep|cap nhat)\b|"
    r"co (?:doi|chuyen|tat|bat|them|xoa|xep|sap xep|cap nhat) duoc\b)\b"
)

_POLITE_QUESTION_CUE_RE = re.compile(
    r"\b(?:can you|could you|would you|will you|please|giup|ho (?:minh|em|anh|toi)|"
    r"cho (?:minh|em|anh|toi)|(?:duoc|dc)\s+khong|duoc k\b|nhe|nha|"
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

_VI_NEGATION_RE = re.compile(
    r"\b(?:dung|khong|ko|chua|chang|khong muon|khong can|khong phai|thoi dung|"
    r"dung co|ngung|tranh)\b"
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
    r"xac minh|xac nhan|hay|giup|nho|lam on|vui long|muon|can|cho (?:minh|em|anh|toi)|nhe|nha)\b"
)

# Forbidden / sensitive settings: Mina must direct the learner to the Settings page.
_FORBIDDEN_SETTING_RE = re.compile(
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
    r"xac\s+(?:minh|nhan)\s+(?:(?:minh|toi|em|anh)\s+)?(?:tuoi|tren\s+18|du\s+18|nguoi\s+lon)\b|"
    r"(?:delete|remove|close|deactivate)\s+(?:my\s+)?account\b|"
    r"(?:xoa|huy|dong)\s+tai khoan\b|"
    r"(?:change|update|remove|revoke|set)\s+(?:my\s+)?parental[_\s-]?consent\b|"
    r"(?:doi|cap nhat|huy|xoa)\s+dong y (?:cua )?phu huynh\b"
    r")\b"
)

# Preference triggers
_DAILY_LIMIT_RE = re.compile(
    r"\b(?:"
    r"(?:gioi han|muc toi da|han muc|thoi gian|thoi luong)\s*(?:hoc\s*)?(?:moi ngay|hang ngay|trong ngay|1 ngay|mot ngay)|"
    r"(?:hoc toi da|gioi han hoc)\s*(?:moi ngay|hang ngay|trong ngay)?|"
    r"max[_\s-]*daily[_\s-]*minutes|"
    r"daily\s*(?:study\s*)?(?:limit|cap|max|maximum)|"
    r"max(?:imum)?\s*daily\s*(?:study\s*)?(?:minutes|time|limit|hours?)|"
    r"(?:study\s*)?(?:limit|cap|max(?:imum)?)\s*(?:per|a|each)\s*day"
    r")\b"
)

_WEEKLY_HOURS_RE = re.compile(
    r"\b(?:"
    r"(?:so gio|gio hoc|muc tieu|thoi gian hoc|thoi luong hoc|gioi han hoc)\s*(?:moi tuan|hang tuan|trong tuan|1 tuan|mot tuan)|"
    r"(?:gio|tieng)\s*(?:/|moi|hang)\s*tuan|"
    r"weekly[_\s-]*hours|"
    r"weekly\s*(?:study\s*)?(?:hours|goal|target|limit|cap)|"
    r"(?:study\s*)?hours\s*(?:per|a|each)\s*week"
    r")\b"
)

_WEEKLY_REMINDER_RE = re.compile(
    r"\b(?:"
    r"nhac nho\s*(?:hang tuan|hang tuan|moi tuan|cuoi tuan|tong ket tuan|tuan)|"
    r"thong bao\s*(?:hang tuan|moi tuan|tong ket tuan)|"
    r"nhac\s*tong ket\s*tuan|"
    r"weekly[_\s-]*(?:summary\s*)?reminders?|"
    r"sunday\s*reminders?|"
    r"weekly\s*notifications?"
    r")\b"
)

_GUIDE_RE = re.compile(
    r"\b(?:"
    r"(?:huong dan|chi dan)\s+(?:bat dau|khoi dau|nguoi moi)\b|"
    r"(?:getting started|onboarding)\s+guide\b|"
    r"(?:turn\s+(?:on|off)|enable|disable|hide|show|dismiss)\s+(?:the\s+)?(?:learning\s+)?guide\b|"
    r"(?:bat|tat|an|hien|hien thi|dong)\s+(?:phan\s+|muc\s+)?(?:huong dan|chi dan)\s+(?:hoc tap|su dung|pathly|ung dung)\b|"
    r"guide[_\s-]*enabled"
    r")\b"
)

_THIS_CONTENT = r"this (?:sentence|paragraph|text|passage|question|word|essay|email|doc|problem|one)"
_LANGUAGE_CONTENT_EXCLUSION_RE = re.compile(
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

_LANGUAGE_RE = re.compile(
    r"\b(?:"
    r"(?:doi|chuyen|dat|cap nhat|sua|chinh)\s+(?:lai\s+)?(?:ngon ngu|giao dien)(?:\s+(?:ung dung|app|he thong|hien thi|cua mina|cua minh|pathly))?\b|"
    r"(?:ngon ngu|giao dien)(?:\s+(?:ung dung|app|he thong|hien thi|cua mina|pathly))?\s+(?:sang|qua|thanh|la)\b|"
    r"(?:chuyen|doi)\s+(?:ung dung|app|he thong|pathly|mina)\s+(?:sang|qua|thanh)\s+tieng\b|"
    r"(?:chuyen|doi)\s+(?:sang|qua)\s+tieng\s+(?:anh|viet|nhat|han|phap|trung|duc|tay ban nha)\b|"
    r"(?:change|switch|set|update)\s+(?:my\s+|the\s+|app\s+|ui\s+|interface\s+|mina(?:\s*s)?\s+)?(?:app\s+|ui\s+|interface\s+|display\s+)?(?:language|interface|ui)\b|"
    r"(?:switch|change)\s+(?:the\s+app\s+|pathly\s+|mina\s+|everything\s+)?to\s+(?:english|vietnamese|japanese|korean|french|chinese|spanish|german)\b|"
    r"(?:use|set)\s+(?:english|vietnamese)\s+(?:as\s+(?:my\s+|the\s+)?(?:app\s+|default\s+)?language|for\s+(?:the\s+app|pathly|mina|the\s+interface))\b"
    r")\b"
)

_PERSONALITY_RE = re.compile(
    r"\b(?:"
    r"(?:doi|chuyen|chinh|sua|dat|cap nhat)\s+(?:lai\s+)?(?:tinh cach|phong cach|giong dieu|cach noi chuyen)\s+(?:cua\s+)?(?:mina|ban|tro ly)\b|"
    r"(?:doi|chuyen|chinh|sua|dat|cap nhat)\s+(?:lai\s+)?tinh cach\b|"
    r"(?:change|switch|set|update|make)\s+(?:mina(?:\s*s)?|your|companion(?:\s*s)?)\s+(?:personality|tone|style)\b|"
    r"(?:change|switch|set|update)\s+(?:the\s+|my\s+)?personality\b"
    r")\b"
)

_BUSY_RE = re.compile(
    r"\b(?:"
    r"(?:minh|toi|em|anh)\s+ban\b|"
    r"\bban\s+(?:vao|luc|tu|sang|trua|chieu|toi|dem|hom nay|ngay mai|ngay kia|thu|chu nhat|t[2-7]|cn|\d)|"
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

_BUSY_CS_EXCLUSION_RE = re.compile(
    r"\b(?:busy\s+waiting|busy\s+wait|busy\s+loop|spin\s*lock|block\s+cipher|blockchain|"
    r"try\s+catch\s+block|code\s+block|memory\s+block|basic\s+block)\b"
)

_AVAIL_ADD_RE = re.compile(
    r"\b(?:"
    r"(?:them|bo sung|dat|cap nhat|dang ky|mo)\s+(?:gio|khung gio|thoi gian|lich)\s*ranh|"
    r"(?:minh|toi|em|anh)\s+ranh\b|"
    r"(?:add|set|include|mark)\s+(?:a\s+|my\s+|some\s+)?(?:free\s+(?:time|slot|window)|availability(?:\s+(?:window|slot|time))?|available\s+(?:time|slot|hours?))|"
    r"(?:i m|i am|im)\s+available\b"
    r")\b"
)

_AVAIL_CS_EXCLUSION_RE = re.compile(
    r"\b(?:high\s+availability|system\s+availability|service\s+availability|cap\s+theorem|"
    r"tinh\s+kha\s+dung)\b"
)

_AVAIL_REMOVE_RE = re.compile(
    r"\b(?:"
    r"(?:xoa|bo|go|huy)\s+(?:gio|khung gio|thoi gian|lich)\s*ranh|"
    r"(?:remove|delete|drop|clear)\s+(?:my\s+|the\s+)?(?:free\s+(?:time|slot|window)|availability(?:\s+(?:window|slot|time))?|available\s+(?:time|slot|hours?))"
    r")\b"
)

_REPLAN_RE = re.compile(
    r"\b(?:"
    r"(?:xep lai|sap xep lai|lap lai|len lai|cap nhat lai|dieu chinh lai|toi uu lai)\s+(?:lich hoc|lich|thoi khoa bieu|ke hoach hoc)|"
    r"(?:xep|sap xep|len)\s+(?:lai\s+)?(?:lich hoc|thoi khoa bieu)\b|"
    r"(?:replan|reschedule|rearrange|rebuild|reorganize|re plan|re schedule)\s+(?:my\s+|the\s+)?(?:study\s+)?(?:schedule|plan|calendar|week)\b|"
    r"(?:update|refresh)\s+(?:my\s+)?(?:study\s+)?schedule\b"
    r")\b"
)

_REPLAN_CS_EXCLUSION_RE = re.compile(
    r"\b(?:cpu|process|thread|disk|io|packet|round\s+robin|sjf|fcfs|priority|gantt|algorithm|"
    r"bus|train|flight|tien\s+trinh|thuat\s+toan)\b"
)

_EXPLICIT_SCHEDULE_CMD_RE = re.compile(
    r"\b(?:"
    r"(?:them|tao|dat|chan|bo sung|dang ky|mo|cap nhat|xoa|bo|go|huy)\s+(?:lich|gio|khung gio|thoi gian)\b|"
    r"(?:add|create|set|mark|put|block|include|remove|delete|drop|clear)\b"
    r")\b"
)

_ENABLE_CUE_RE = re.compile(
    r"\b(?:bat(?!\s+dau)|mo|kich hoat|cho phep|hien|hien thi|turn on|enable|activate|resume|show|display|\bon\b)\b"
)
_DISABLE_CUE_RE = re.compile(
    r"\b(?:tat|an|dong|huy|bo qua|turn off|disable|mute|pause|hide|dismiss|\boff\b)\b"
)

_VI_WEEKDAYS: tuple[tuple[str, int], ...] = (
    (r"\b(?:chu nhat|cn)\b", 6),
    (r"\b(?:thu\s*(?:2|hai)|t2)\b", 0),
    (r"\b(?:thu\s*(?:3|ba)|t3)\b", 1),
    (r"\b(?:thu\s*(?:4|tu|bon)|t4)\b", 2),
    (r"\b(?:thu\s*(?:5|nam)|t5)\b", 3),
    (r"\b(?:thu\s*(?:6|sau)|t6)\b", 4),
    (r"\b(?:thu\s*(?:7|bay)|t7)\b", 5),
)

_EN_WEEKDAYS: tuple[tuple[str, int], ...] = (
    (r"\b(?:monday|mon)\b", 0),
    (r"\b(?:tuesday|tues|tue)\b", 1),
    (r"\b(?:wednesday|wed)\b", 2),
    (r"\b(?:thursday|thurs|thur|thu)\b", 3),
    (r"\b(?:friday|fri)\b", 4),
    (r"\b(?:saturday|sat)\b", 5),
    (r"\b(?:sunday|sun)\b", 6),
)

_EN_MONTHS: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_VI_DAY_NAMES = ("Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "Chủ nhật")
_EN_DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

_PERSONALITY_LABELS: dict[MinaLanguage, dict[str, str]] = {
    "vi": {"warm": "Ấm áp", "direct": "Thẳng thắn", "playful": "Vui vẻ"},
    "en": {"warm": "Warm", "direct": "Direct", "playful": "Playful"},
}
_LANGUAGE_LABELS: dict[MinaLanguage, dict[str, str]] = {
    "vi": {"vi": "Tiếng Việt", "en": "Tiếng Anh"},
    "en": {"vi": "Vietnamese", "en": "English"},
}


@dataclass(frozen=True)
class AvailabilityWindow:
    starts_at: datetime
    ends_at: datetime


@dataclass(frozen=True)
class CurrentSettings:
    language: str | None
    personality: str
    weekly_reminder: bool
    guide_enabled: bool
    weekly_hours: int | None
    max_daily_minutes: int | None
    account_level: str = "university"
    availability: tuple[AvailabilityWindow, ...] = ()


@dataclass(frozen=True)
class ActionDiff:
    label: str
    before: str
    after: str


@dataclass(frozen=True)
class CompanionAction:
    kind: ActionKind
    title: str
    changes: tuple[ActionDiff, ...]
    payload: dict[str, Any]


@dataclass(frozen=True)
class ActionParseResult:
    actions: tuple[CompanionAction, ...] = ()
    clarification: str | None = None
    settings_redirect: str | None = None


def _fold_keep_punct(text: str) -> str:
    decomposed = normalize("NFKD", (text or "").casefold().replace("đ", "d"))
    unaccented = "".join(ch for ch in decomposed if not combining(ch))
    unaccented = unaccented.replace("–", "-").replace("—", "-").replace("’", "'")
    return re.sub(r"\s+", " ", unaccented).strip()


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


def _to_utc_iso(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(second=0, microsecond=0).isoformat().replace("+00:00", "Z")


def _format_local_window(start: datetime, end: datetime, zone: ZoneInfo, lang: MinaLanguage) -> str:
    s_loc = start.astimezone(zone)
    e_loc = end.astimezone(zone)
    day_name = _VI_DAY_NAMES[s_loc.weekday()] if lang == "vi" else _EN_DAY_NAMES[s_loc.weekday()]
    if s_loc.date() == e_loc.date():
        return f"{day_name} {s_loc:%d/%m}, {s_loc:%H:%M}–{e_loc:%H:%M}"
    e_day = _VI_DAY_NAMES[e_loc.weekday()] if lang == "vi" else _EN_DAY_NAMES[e_loc.weekday()]
    return f"{day_name} {s_loc:%d/%m %H:%M}–{e_day} {e_loc:%d/%m %H:%M}"


def _format_local_date_range(start: datetime, end: datetime, zone: ZoneInfo, lang: MinaLanguage) -> str:
    s_loc = start.astimezone(zone)
    e_loc = end.astimezone(zone)
    if lang == "vi":
        return f"{s_loc:%d/%m %H:%M} đến {e_loc:%d/%m %H:%M}"
    return f"{s_loc:%d/%m %H:%M} to {e_loc:%d/%m %H:%M}"


def _is_blocked_clause(raw_clause: str, folded_clause: str) -> bool:
    """Return True if the clause is negated, hypothetical, or an info question."""
    if not folded_clause:
        return True
    if _HYPOTHETICAL_RE.search(folded_clause):
        return True
    if _INFO_QUESTION_RE.search(folded_clause):
        return True
    norm_en = raw_clause.casefold().replace("’", "'")
    if _EN_NEGATION_RE.search(norm_en):
        return True
    folded_for_vi_neg = _VI_POLITE_TAIL_RE.sub("", folded_clause).strip()
    if _VI_NEGATION_RE.search(folded_for_vi_neg):
        return True
    return bool(
        raw_clause.rstrip().endswith("?") and not _POLITE_QUESTION_CUE_RE.search(folded_clause)
    )


def _has_imperative_or_schedule_intent(folded_clause: str, *, allow_declarative_schedule: bool = False) -> bool:
    if _IMPERATIVE_CUE_RE.search(folded_clause):
        return True
    if allow_declarative_schedule:
        if re.search(
            r"\b(?:minh|toi|em|anh)\s+(?:ban|ranh|co (?:lich|buoi|cuoc hop|lop|gio|ca|bai thi))\b",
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


def _settings_redirect_message(lang: MinaLanguage) -> str:
    if lang == "vi":
        return (
            "Mình không thể thay đổi cài đặt tài khoản, mật khẩu, email hay chế độ nhạy cảm "
            "từ khung chat. Bạn hãy mở trang Cài đặt (Settings) để thực hiện thay đổi này nhé."
        )
    return (
        "I can't change sensitive account, security, or companion mode settings from chat. "
        "Please use the Settings page to make that change."
    )


_WORD_HOURS: dict[str, int] = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "mot": 1,
    "hai": 2,
    "ba": 3,
    "bon": 4,
    "tu": 4,
    "nam": 5,
    "sau": 6,
    "bay": 7,
    "tam": 8,
}
_HOUR_QTY_PATTERN = (
    r"(?:-?\d+|mot|hai|ba|bon|tu|nam|sau|bay|tam|an?|one|two|three|four|five|six|seven|eight)"
)


def _parse_hour_qty(token: str) -> int | None:
    if token in _WORD_HOURS:
        return _WORD_HOURS[token]
    try:
        return int(token)
    except ValueError:
        return None


def _extract_daily_minutes(raw_clause: str, lang: MinaLanguage) -> tuple[int | None, str | None]:
    """Return (minutes, error_or_clarification)."""
    text = _fold_keep_punct(raw_clause)

    # 1. Half-hour phrases: "1 tiếng rưỡi", "một giờ rưỡi", "an hour and a half", "1 and a half hours"
    ruoi_match = re.search(
        rf"(?<!\w)({_HOUR_QTY_PATTERN})\s*(?:h|g|gio|tieng)\s*ruoi\b",
        text,
    )
    if ruoi_match:
        hours = _parse_hour_qty(ruoi_match.group(1))
        if hours is None or hours < 0:
            return None, _daily_range_msg(lang)
        total = hours * 60 + 30
        if not (MIN_DAILY_MINUTES <= total <= MAX_DAILY_MINUTES):
            return None, _daily_range_msg(lang)
        return total, None

    en_half_after = re.search(
        rf"\b({_HOUR_QTY_PATTERN})\s*(?:hours?|hrs?)\s+and\s+a\s+half\b",
        text,
    )
    if en_half_after:
        hours = _parse_hour_qty(en_half_after.group(1))
        if hours is None or hours < 0:
            return None, _daily_range_msg(lang)
        total = hours * 60 + 30
        if not (MIN_DAILY_MINUTES <= total <= MAX_DAILY_MINUTES):
            return None, _daily_range_msg(lang)
        return total, None

    en_half_before = re.search(
        rf"\b({_HOUR_QTY_PATTERN})\s+and\s+a\s+half\s*(?:hours?|hrs?)\b",
        text,
    )
    if en_half_before:
        hours = _parse_hour_qty(en_half_before.group(1))
        if hours is None or hours < 0:
            return None, _daily_range_msg(lang)
        total = hours * 60 + 30
        if not (MIN_DAILY_MINUTES <= total <= MAX_DAILY_MINUTES):
            return None, _daily_range_msg(lang)
        return total, None

    if re.search(r"\b(?:nua\s*(?:gio|tieng)|half\s+(?:an\s+)?hour)\b", text):
        return 30, None

    # 2. Combined hours + minutes: "1h30", "1h30p", "1 tiếng 30 phút", "1 hour 30 min"
    combo = re.search(
        rf"(?<!\w)({_HOUR_QTY_PATTERN})\s*(?:h|g|gio|tieng|hours?|hrs?)\s*(?:and\s+|va\s+)?(\d{{1,2}})\s*(?:p|phut|m|mins?|minutes?)?\b",
        text,
    )
    if combo:
        hours = _parse_hour_qty(combo.group(1))
        mins = int(combo.group(2))
        if hours is None or hours < 0 or mins >= 60:
            return None, _daily_range_msg(lang)
        total = hours * 60 + mins
        if not (MIN_DAILY_MINUTES <= total <= MAX_DAILY_MINUTES):
            return None, _daily_range_msg(lang)
        return total, None

    # 3. Explicit minutes: "90 phut", "90p", "90 min", "90 minutes", "90m"
    min_match = re.search(
        r"(?<!\d)(-?\d+(?:[.,]\d+)?)\s*(?:phut|p\b|minutes?|mins?|m\b)",
        text,
    )
    if min_match:
        raw_val = float(min_match.group(1).replace(",", "."))
        if raw_val != int(raw_val):
            return None, _daily_range_msg(lang)
        val = int(raw_val)
        if not (MIN_DAILY_MINUTES <= val <= MAX_DAILY_MINUTES):
            return None, _daily_range_msg(lang)
        return val, None

    # 4. Explicit hours (integer, decimal, or word): "2h", "1.5 tiếng", "2,5 giờ", "1.5 hours", "an hour"
    hr_match = re.search(
        r"(?<!\d)(-?\d+(?:[.,]\d+)?)\s*(?:h\b|g\b|gio|tieng|hours?|hrs?)",
        text,
    )
    if hr_match:
        raw_val = float(hr_match.group(1).replace(",", "."))
        total_float = round(raw_val * 60, 6)
        if total_float != int(total_float):
            return None, _daily_range_msg(lang)
        total = int(total_float)
        if not (MIN_DAILY_MINUTES <= total <= MAX_DAILY_MINUTES):
            return None, _daily_range_msg(lang)
        return total, None

    word_hr = re.search(
        r"\b(an?|one|two|three|four|five|six|seven|eight|mot|hai|ba|bon|tu|nam|sau|bay|tam)\s*(?:gio|tieng|hours?|hrs?)\b",
        text,
    )
    if word_hr:
        hours = _parse_hour_qty(word_hr.group(1))
        if hours is not None:
            total = hours * 60
            if not (MIN_DAILY_MINUTES <= total <= MAX_DAILY_MINUTES):
                return None, _daily_range_msg(lang)
            return total, None

    # 5. Bare number after "thanh" / "con" / "to" / "is" / "="
    bare = re.search(r"\b(?:thanh|con|la|to|at|=)\s*(-?\d+(?:[.,]\d+)?)\b", text)
    if bare:
        raw_val = float(bare.group(1).replace(",", "."))
        if raw_val != int(raw_val):
            return None, _daily_range_msg(lang)
        val = int(raw_val)
        if 1 <= val <= 8:
            # Ambiguous: could mean hours or minutes
            return None, (
                f"Bạn muốn đặt giới hạn học mỗi ngày là {val} phút hay {val} giờ? "
                f"(Giá trị hợp lệ từ {MIN_DAILY_MINUTES} đến {MAX_DAILY_MINUTES} phút.)"
                if lang == "vi"
                else f"Did you mean {val} minutes or {val} hours per day? "
                f"(Valid range is {MIN_DAILY_MINUTES}–{MAX_DAILY_MINUTES} minutes.)"
            )
        if not (MIN_DAILY_MINUTES <= val <= MAX_DAILY_MINUTES):
            return None, _daily_range_msg(lang)
        return val, None

    return None, (
        f"Bạn muốn đặt giới hạn học mỗi ngày là bao nhiêu phút? "
        f"(Từ {MIN_DAILY_MINUTES} đến {MAX_DAILY_MINUTES} phút.)"
        if lang == "vi"
        else f"What daily study limit would you like to set? "
        f"(Choose between {MIN_DAILY_MINUTES} and {MAX_DAILY_MINUTES} minutes.)"
    )


def _daily_range_msg(lang: MinaLanguage) -> str:
    if lang == "vi":
        return (
            f"Giới hạn học mỗi ngày phải nằm trong khoảng từ {MIN_DAILY_MINUTES} đến "
            f"{MAX_DAILY_MINUTES} phút (tối đa 8 giờ). Bạn muốn chọn mức nào?"
        )
    return (
        f"The daily study limit must be between {MIN_DAILY_MINUTES} and "
        f"{MAX_DAILY_MINUTES} minutes (up to 8 hours). What value would you like?"
    )


def _extract_weekly_hours(raw_clause: str, lang: MinaLanguage) -> tuple[int | None, str | None]:
    text = _fold_keep_punct(raw_clause)
    hr_match = re.search(
        r"(?<!\d)(-?\d+(?:[.,]\d+)?)\s*(?:h\b|g\b|gio|tieng|hours?|hrs?)",
        text,
    )
    if not hr_match:
        hr_match = re.search(r"\b(?:thanh|la|to|at|=)\s*(-?\d+(?:[.,]\d+)?)\b", text)
    if not hr_match:
        return None, (
            f"Bạn muốn đặt mục tiêu học mỗi tuần là bao nhiêu giờ? "
            f"(Từ {MIN_WEEKLY_HOURS} đến {MAX_WEEKLY_HOURS} giờ/tuần.)"
            if lang == "vi"
            else f"How many weekly study hours would you like to set? "
            f"(Choose a whole number between {MIN_WEEKLY_HOURS} and {MAX_WEEKLY_HOURS}.)"
        )
    raw_val = float(hr_match.group(1).replace(",", "."))
    if raw_val != int(raw_val):
        return None, _weekly_range_msg(lang)
    val = int(raw_val)
    if not (MIN_WEEKLY_HOURS <= val <= MAX_WEEKLY_HOURS):
        return None, _weekly_range_msg(lang)
    return val, None


def _weekly_range_msg(lang: MinaLanguage) -> str:
    if lang == "vi":
        return (
            f"Số giờ học mỗi tuần phải là số nguyên từ {MIN_WEEKLY_HOURS} đến "
            f"{MAX_WEEKLY_HOURS} giờ. Bạn muốn chọn bao nhiêu giờ?"
        )
    return (
        f"Weekly study hours must be a whole number between {MIN_WEEKLY_HOURS} and "
        f"{MAX_WEEKLY_HOURS}. How many hours per week would you like?"
    )


def _extract_bool_toggle(folded_clause: str) -> bool | None:
    has_enable = bool(_ENABLE_CUE_RE.search(folded_clause))
    has_disable = bool(_DISABLE_CUE_RE.search(folded_clause))
    if has_enable and not has_disable:
        return True
    if has_disable and not has_enable:
        return False
    return None


def _extract_language(folded_clause: str, lang: MinaLanguage) -> tuple[str | None, str | None]:
    has_en = bool(re.search(r"\b(?:tieng anh|anh ngu|english)\b", folded_clause))
    has_vi = bool(re.search(r"\b(?:tieng viet|viet ngu|vietnamese)\b", folded_clause))
    if has_en and not has_vi:
        return "en", None
    if has_vi and not has_en:
        return "vi", None
    if has_en and has_vi:
        # Check directional phrasing like "from Vietnamese to English" / "tu tieng Viet sang tieng Anh"
        to_en = re.search(r"\b(?:sang|qua|thanh|to)\s+(?:tieng anh|english)\b", folded_clause)
        to_vi = re.search(r"\b(?:sang|qua|thanh|to)\s+(?:tieng viet|vietnamese)\b", folded_clause)
        if to_en and not to_vi:
            return "en", None
        if to_vi and not to_en:
            return "vi", None
    if re.search(
        r"\b(?:tieng nhat|tieng han|tieng phap|tieng trung|tieng duc|tieng tay ban nha|"
        r"japanese|korean|french|chinese|german|spanish)\b",
        folded_clause,
    ):
        return None, (
            "Hiện tại Pathly chỉ hỗ trợ Tiếng Việt và Tiếng Anh. Bạn muốn chọn ngôn ngữ nào?"
            if lang == "vi"
            else "Pathly currently supports English and Vietnamese only. Which one would you like?"
        )
    return None, (
        "Bạn muốn chuyển ngôn ngữ sang Tiếng Việt hay Tiếng Anh?"
        if lang == "vi"
        else "Would you like to switch the language to English or Vietnamese?"
    )


def _extract_personality(folded_clause: str, lang: MinaLanguage) -> tuple[str | None, str | None]:
    matches: list[str] = []
    if re.search(r"\b(?:warm|am ap|diu dang|than thien|nhe nhang|gentle)\b", folded_clause):
        matches.append("warm")
    if re.search(r"\b(?:direct|thang than|truc tiep|ngan gon|thuc te|concise|practical)\b", folded_clause):
        matches.append("direct")
    if re.search(r"\b(?:playful|vui ve|hai huoc|nhi nhanh|vui tinh|lighthearted)\b", folded_clause):
        matches.append("playful")
    if len(matches) == 1:
        return matches[0], None
    return None, (
        "Bạn muốn chọn phong cách nào cho Mina: Ấm áp (warm), Thẳng thắn (direct), hay Vui vẻ (playful)?"
        if lang == "vi"
        else "Which personality would you like for Mina: warm, direct, or playful?"
    )


def _detect_period_hint(raw_clause: str, folded: str) -> Literal["morning", "noon", "afternoon", "evening"] | None:
    raw_lower = (raw_clause or "").casefold()
    if (
        re.search(r"\b(?:tối|đêm)\b", raw_lower)
        or re.search(
            r"\b(?:buoi toi|dem|evening|night|tonight|"
            r"toi\s+(?:nay|mai|kia|thu|chu nhat|t[2-7]|cn))\b",
            folded,
        )
        or re.search(r"\d+\s*(?:h|g|gio)?(?:\s*\d+)?\s*toi\b(?!\s*\d)", folded)
    ):
        return "evening"
    if re.search(r"\b(?:chieu|afternoon)\b", folded):
        return "afternoon"
    if re.search(r"\b(?:trua|noon|midday)\b", folded):
        return "noon"
    if (
        re.search(r"\bsáng\b", raw_lower)
        or re.search(
            r"\b(?:buoi sang|morning|sang\s+(?:nay|mai|kia|thu|chu nhat|t[2-7]|cn))\b",
            folded,
        )
        or re.search(r"\d+\s*(?:h|g|gio)?(?:\s*\d+)?\s*sang\b", folded)
    ):
        return "morning"
    return None


_RANGE_END_TOMORROW_RE = re.compile(
    r"\b(?:den|toi|to|until)\s+\d{1,2}[^,;]{0,12}?\b(?:(?:sang\s+|ngay\s+)?mai|hom sau|tomorrow)\b"
)


def _parse_date_from_clause(
    raw_clause: str, folded_clause: str, local_now: datetime
) -> tuple[date | None, bool, str | None]:
    """Return (target_date, is_weekday_relative, error).

    ``is_weekday_relative`` is True when resolved from a bare weekday name (no explicit date
    or 'next week' modifier), so callers can bump by 7 days if today's time already passed.
    """
    text = _fold_keep_punct(raw_clause)
    today = local_now.date()
    # In "23h toi nay den 1h sang mai" the day of the start counts, not the end's.
    if re.search(r"\b(?:hom nay|toi nay|dem nay|tonight|today)\b", folded_clause):
        folded_clause = _RANGE_END_TOMORROW_RE.sub(" ", folded_clause)

    # 1. Explicit ISO date YYYY-MM-DD
    iso_m = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", text)
    if iso_m:
        try:
            return date(int(iso_m.group(1)), int(iso_m.group(2)), int(iso_m.group(3))), False, None
        except ValueError:
            return None, False, "invalid_date"

    # 2. Explicit DD/MM(/YYYY) or "ngay D thang M"
    dmy = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(20\d{2}))?\b", text)
    if dmy:
        day_num, month_num = int(dmy.group(1)), int(dmy.group(2))
        year_num = int(dmy.group(3)) if dmy.group(3) else today.year
        try:
            candidate = date(year_num, month_num, day_num)
        except ValueError:
            return None, False, "invalid_date"
        if not dmy.group(3) and candidate < today:
            try:
                candidate = date(year_num + 1, month_num, day_num)
            except ValueError:
                return None, False, "invalid_date"
        return candidate, False, None

    vi_dm = re.search(r"\bngay\s+(\d{1,2})\s+thang\s+(\d{1,2})(?:\s+nam\s+(20\d{2}))?\b", folded_clause)
    if vi_dm:
        day_num, month_num = int(vi_dm.group(1)), int(vi_dm.group(2))
        year_num = int(vi_dm.group(3)) if vi_dm.group(3) else today.year
        try:
            candidate = date(year_num, month_num, day_num)
        except ValueError:
            return None, False, "invalid_date"
        if not vi_dm.group(3) and candidate < today:
            try:
                candidate = date(year_num + 1, month_num, day_num)
            except ValueError:
                return None, False, "invalid_date"
        return candidate, False, None

    # 3. English Month Day ("Dec 25", "December 25") or Day Month ("25 Dec")
    en_md = re.search(
        r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
        r"aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?\b",
        folded_clause,
    )
    if en_md:
        month_num = _EN_MONTHS[en_md.group(1)]
        day_num = int(en_md.group(2))
        try:
            candidate = date(today.year, month_num, day_num)
        except ValueError:
            return None, False, "invalid_date"
        if candidate < today:
            try:
                candidate = date(today.year + 1, month_num, day_num)
            except ValueError:
                return None, False, "invalid_date"
        return candidate, False, None

    # 4. Relative days
    if re.search(r"\b(?:ngay kia|ngay mot|day after tomorrow)\b", folded_clause):
        return today + timedelta(days=2), False, None
    if re.search(r"\b(?:ngay mai|sang mai|trua mai|chieu mai|toi mai|dem mai|tomorrow)\b", folded_clause):
        return today + timedelta(days=1), False, None
    if re.search(
        r"\b(?:hom nay|sang nay|trua nay|chieu nay|toi nay|today|tonight|"
        r"this morning|this afternoon|this evening)\b",
        folded_clause,
    ):
        return today, False, None

    # 5. Weekdays (Vietnamese & English)
    target_wd: int | None = None
    for pattern, wd in _VI_WEEKDAYS + _EN_WEEKDAYS:
        if re.search(pattern, folded_clause):
            target_wd = wd
            break
    if target_wd is not None:
        if re.search(r"\b(?:tuan sau|tuan toi|next week)\b", folded_clause):
            days_to_next_mon = 7 - today.weekday()
            return today + timedelta(days=days_to_next_mon + target_wd), False, None
        if re.search(r"\b(?:tuan nay|this week)\b", folded_clause):
            mon = today - timedelta(days=today.weekday())
            return mon + timedelta(days=target_wd), False, None
        delta = (target_wd - today.weekday()) % 7
        if delta == 0 and re.search(r"\bnext\s+(?:mon|tue|wed|thu|fri|sat|sun)", folded_clause):
            delta = 7
        return today + timedelta(days=delta), True, None

    return None, False, None


_TIME_ATOM_START = (
    r"(?P<s_h>\d{1,2})"
    r"(?:"
    r":(?P<s_m_colon>\d{2})"
    r"|\s*(?P<s_h_unit>h|g|gio)\s*(?:(?P<s_m_h>\d{1,2})\s*(?:p|phut)?|(?P<s_ruoi>ruoi))?"
    r")?"
    r"(?:\s*(?P<s_meridiem>am|pm|sang|trua|chieu|dem|toi(?!\s*\d)))?"
)
_TIME_ATOM_END = (
    r"(?P<e_h>\d{1,2})"
    r"(?:"
    r":(?P<e_m_colon>\d{2})"
    r"|\s*(?P<e_h_unit>h|g|gio)\s*(?:(?P<e_m_h>\d{1,2})\s*(?:p|phut)?|(?P<e_ruoi>ruoi))?"
    r")?"
    r"(?:\s*(?P<e_meridiem>am|pm|sang|trua|chieu|dem|toi))?"
)

_TIME_RANGE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # "tu 19h den 21h", "from 7pm to 9pm", "between 8am and 11am"
    re.compile(
        r"\b(?:tu|from|between)\s+"
        + _TIME_ATOM_START
        + r"\s*(?:den|toi|to|and|-)\s*"
        + _TIME_ATOM_END
        + r"(?!\w)"
    ),
    # "8h-11h", "19:00 - 21:00", "7pm-9pm", "7-9pm", "8h den 11h", "7pm to 9pm", "7 to 9"
    re.compile(
        r"(?<!\d)"
        + _TIME_ATOM_START
        + r"\s*(?:-|den|toi|\bto\b)\s*"
        + _TIME_ATOM_END
        + r"(?!\w)"
    ),
)


def _extract_time_range(
    raw_clause: str, folded_clause: str, lang: MinaLanguage
) -> tuple[tuple[int, int, int, int] | None, str | None]:
    """Extract (start_h, start_m, end_h, end_m) in 24-hour clock or return a clarification."""
    text = _fold_keep_punct(raw_clause)
    # Strip date patterns like "25/12/2026" or "2026-12-25" and "thu 2..7" so their digits aren't matched as hours.
    scrubbed = re.sub(r"\b20\d{2}-\d{1,2}-\d{1,2}\b", " ", text)
    scrubbed = re.sub(r"\b\d{1,2}/\d{1,2}(?:/20\d{2})?\b", " ", scrubbed)
    scrubbed = re.sub(r"\bthu\s*[2-7]\b", " ", scrubbed)
    scrubbed = re.sub(r"\bt[2-7]\b", " ", scrubbed)
    # "23h toi nay den 1h sang mai": the day words sit between an hour and "den".
    scrubbed = re.sub(r"\b(sang|trua|chieu|toi|dem)\s+(?:nay|mai|hom sau)\b", r"\1", scrubbed)

    period_hint = _detect_period_hint(raw_clause, folded_clause)

    match: re.Match[str] | None = None
    for pat in _TIME_RANGE_PATTERNS:
        for candidate in pat.finditer(scrubbed):
            match = candidate
            break
        if match is not None:
            break

    if match is None:
        return None, (
            "Bạn muốn chọn khung giờ từ mấy giờ đến mấy giờ? (Ví dụ: 19h–21h hoặc 8:00–11:00.)"
            if lang == "vi"
            else "What start and end time would you like? (For example, 7pm–9pm or 08:00–11:00.)"
        )

    sh_raw = int(match.group("s_h"))
    eh_raw = int(match.group("e_h"))
    sm = (
        int(match.group("s_m_colon"))
        if match.group("s_m_colon") is not None
        else int(match.group("s_m_h"))
        if match.group("s_m_h") is not None
        else 30
        if match.group("s_ruoi") is not None
        else 0
    )
    em = (
        int(match.group("e_m_colon"))
        if match.group("e_m_colon") is not None
        else int(match.group("e_m_h"))
        if match.group("e_m_h") is not None
        else 30
        if match.group("e_ruoi") is not None
        else 0
    )

    if not (0 <= sh_raw <= 23 and 0 <= eh_raw <= 24 and 0 <= sm <= 59 and 0 <= em <= 59):
        return None, (
            "Khung giờ chưa hợp lệ. Bạn hãy nhập giờ từ 00:00 đến 23:59 nhé."
            if lang == "vi"
            else "That time range isn't valid. Please use valid hours (00:00–23:59)."
        )
    if eh_raw == 24 and em != 0:
        return None, (
            "Khung giờ chưa hợp lệ. Bạn hãy nhập lại giờ bắt đầu và kết thúc nhé."
            if lang == "vi"
            else "That time range isn't valid. Please provide a valid start and end time."
        )

    s_mer = match.group("s_meridiem")
    e_mer = match.group("e_meridiem")
    # Propagate trailing meridiem ("7-9pm" or "7-9h toi") to start if start has no meridiem and is 1..12.
    if s_mer is None and e_mer is not None and 1 <= sh_raw <= 12:
        s_mer = e_mer
    if e_mer is None and s_mer is not None and 1 <= eh_raw <= 12:
        e_mer = s_mer

    # Check ambiguous English 12h range without am/pm, without 24h indicator, and without period hint.
    s_is_24h = (
        sh_raw >= 13
        or sh_raw == 0
        or match.group("s_h").startswith("0")
        or match.group("s_h_unit") is not None
    )
    e_is_24h = (
        eh_raw >= 13
        or eh_raw == 0
        or match.group("e_h").startswith("0")
        or match.group("e_h_unit") is not None
    )
    if (
        s_mer is None
        and e_mer is None
        and period_hint is None
        and not s_is_24h
        and not e_is_24h
        and lang == "en"
    ):
        return None, (
            f"Did you mean {sh_raw}:{sm:02d}–{eh_raw}:{em:02d} AM or PM? Please specify AM/PM or 24-hour time."
        )

    sh = _resolve_hour(sh_raw, s_mer, period_hint)
    eh = _resolve_hour(eh_raw, e_mer, period_hint)
    if sh is None or eh is None:
        return None, (
            "Khung giờ chưa hợp lệ. Bạn hãy kiểm tra lại giờ bắt đầu và kết thúc nhé."
            if lang == "vi"
            else "That time range isn't valid. Please check the start and end time."
        )

    ends_at_night = match.group("e_meridiem") in (None, "am", "sang", "dem")
    if (eh, em) <= (sh, sm):
        # "22h den 1h", "11pm to 1am": the window runs past midnight.
        if sh >= 18 and eh_raw <= 6 and ends_at_night:
            return (sh, sm, 24 + eh_raw, em), None
        return None, (
            "Giờ kết thúc phải sau giờ bắt đầu. Bạn hãy kiểm tra lại khung giờ nhé."
            if lang == "vi"
            else "The end time must be after the start time. Please double-check the time range."
        )

    return (sh, sm, eh, em), None


def _resolve_hour(
    hour: int,
    meridiem: str | None,
    period_hint: Literal["morning", "noon", "afternoon", "evening"] | None,
) -> int | None:
    if meridiem in ("am", "sang"):
        if hour > 12:
            return None
        return 0 if hour == 12 else hour
    if meridiem in ("pm", "chieu", "toi", "dem"):
        if hour > 12:
            return hour if hour <= 23 else None
        return 12 if hour == 12 else hour + 12
    if meridiem == "trua":
        if hour == 12 or hour == 11:
            return hour
        if 1 <= hour <= 3:
            return hour + 12
        return hour if 11 <= hour <= 15 else None

    # No explicit meridiem on the token itself: apply clause-level period hint if <= 12.
    if hour >= 13 or hour == 0:
        return hour
    if period_hint == "evening":
        return 12 if hour == 12 else hour + 12
    if period_hint == "afternoon":
        return 12 if hour == 12 else (hour + 12 if 1 <= hour <= 7 else hour)
    if period_hint == "noon":
        return hour + 12 if 1 <= hour <= 3 else hour
    return hour


def _build_local_interval(
    target_date: date,
    sh: int,
    sm: int,
    eh: int,
    em: int,
    zone: ZoneInfo,
    local_now: datetime,
    is_weekday_relative: bool,
) -> tuple[datetime, datetime]:
    start_dt = datetime(target_date.year, target_date.month, target_date.day, sh, sm, tzinfo=zone)
    if eh >= 24:
        next_day = target_date + timedelta(days=1)
        end_dt = datetime(next_day.year, next_day.month, next_day.day, eh - 24, em, tzinfo=zone)
    else:
        end_dt = datetime(target_date.year, target_date.month, target_date.day, eh, em, tzinfo=zone)
    if is_weekday_relative and start_dt <= local_now:
        start_dt = start_dt + timedelta(days=7)
        end_dt = end_dt + timedelta(days=7)
    return start_dt, end_dt


def _extract_busy_title(folded_clause: str, lang: MinaLanguage) -> str:
    label_map: tuple[tuple[str, str, str], ...] = (
        (r"\b(?:hop nhom|hop|meeting)\b", "Họp", "Meeting"),
        (r"\b(?:lop hoc|di hoc|hoc them|class|lecture)\b", "Lớp học", "Class"),
        (r"\b(?:thi|kiem tra|exam)\b", "Thi / Kiểm tra", "Exam"),
        (r"\b(?:di lam|ca lam|work|shift)\b", "Làm việc", "Work"),
        (r"\b(?:kham|bac si|appointment|doctor)\b", "Lịch hẹn", "Appointment"),
    )
    for pattern, vi_title, en_title in label_map:
        if re.search(pattern, folded_clause):
            return vi_title if lang == "vi" else en_title
    return "Bận" if lang == "vi" else "Busy"


def _subtract_window(
    existing: tuple[AvailabilityWindow, ...],
    rem_start: datetime,
    rem_end: datetime,
) -> tuple[list[tuple[datetime, datetime]], bool]:
    """Subtract [rem_start, rem_end] from existing windows without dropping unrelated windows."""
    rem_s = rem_start.astimezone(UTC).replace(second=0, microsecond=0)
    rem_e = rem_end.astimezone(UTC).replace(second=0, microsecond=0)
    kept: list[tuple[datetime, datetime]] = []
    changed = False
    for w in existing:
        ws = w.starts_at.astimezone(UTC).replace(second=0, microsecond=0)
        we = w.ends_at.astimezone(UTC).replace(second=0, microsecond=0)
        if we <= rem_s or ws >= rem_e:
            kept.append((ws, we))
            continue
        changed = True
        if ws < rem_s:
            kept.append((ws, rem_s))
        if we > rem_e:
            kept.append((rem_e, we))
    kept.sort(key=lambda pair: pair[0])
    return kept, changed


def _add_window(
    existing: tuple[AvailabilityWindow, ...],
    add_start: datetime,
    add_end: datetime,
) -> list[tuple[datetime, datetime]]:
    """Preserve all existing windows and add the new window (deduplicating exact matches)."""
    add_s = add_start.astimezone(UTC).replace(second=0, microsecond=0)
    add_e = add_end.astimezone(UTC).replace(second=0, microsecond=0)
    result: list[tuple[datetime, datetime]] = [
        (
            w.starts_at.astimezone(UTC).replace(second=0, microsecond=0),
            w.ends_at.astimezone(UTC).replace(second=0, microsecond=0),
        )
        for w in existing
    ]
    if (add_s, add_e) not in result:
        result.append((add_s, add_e))
    result.sort(key=lambda pair: pair[0])
    return result


def _build_replan_window(
    folded_clause: str, local_now: datetime, zone: ZoneInfo
) -> tuple[datetime, datetime]:
    now_min = local_now.replace(second=0, microsecond=0)
    today = local_now.date()
    if re.search(r"\b(?:tuan sau|tuan toi|next week)\b", folded_clause):
        next_mon = today + timedelta(days=7 - today.weekday())
        start_dt = datetime.combine(next_mon, time(0, 0), tzinfo=zone)
        end_dt = datetime.combine(next_mon + timedelta(days=7), time(0, 0), tzinfo=zone)
        return start_dt, end_dt
    if re.search(r"\b(?:tuan nay|this week)\b", folded_clause):
        days_left = 6 - today.weekday()
        end_dt = datetime.combine(today + timedelta(days=days_left + 1), time(0, 0), tzinfo=zone)
        return now_min, end_dt
    if re.search(r"\b(?:ngay mai|tomorrow)\b", folded_clause):
        tmrw = today + timedelta(days=1)
        start_dt = datetime.combine(tmrw, time(0, 0), tzinfo=zone)
        end_dt = datetime.combine(tmrw + timedelta(days=1), time(0, 0), tzinfo=zone)
        return start_dt, end_dt
    if re.search(r"\b(?:hom nay|today)\b", folded_clause):
        end_dt = datetime.combine(today + timedelta(days=1), time(0, 0), tzinfo=zone)
        return now_min, end_dt
    return now_min, now_min + timedelta(days=7)


def _split_clauses(cleaned: str) -> list[str]:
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


def parse_companion_actions(
    message: str,
    current_settings: CurrentSettings,
    local_now: datetime,
    timezone: str,
) -> ActionParseResult:
    """Deterministically parse a learner's message into validated companion action proposals."""
    zone = ZoneInfo(timezone)
    local_dt = (
        local_now.replace(tzinfo=zone)
        if local_now.tzinfo is None
        else local_now.astimezone(zone)
    )
    lang = detect_action_language(message, current_settings)

    cleaned = _QUOTED_SPAN_RE.sub(" ", message or "").strip()
    if not cleaned:
        return ActionParseResult()

    pref_payload: dict[str, Any] = {}
    pref_diffs: list[ActionDiff] = []
    profile_payload: dict[str, Any] = {}
    profile_diffs: list[ActionDiff] = []
    other_actions: list[CompanionAction] = []
    clarifications: list[str] = []
    saw_forbidden = False

    for clause in _split_clauses(cleaned):
        folded = fold_text(clause)
        if _is_blocked_clause(clause, folded):
            continue

        # 1. Sensitive / forbidden settings -> redirect to Settings page (never propose)
        if _FORBIDDEN_SETTING_RE.search(folded):
            if _has_imperative_or_schedule_intent(folded):
                saw_forbidden = True
            continue

        # 2. Update preferences (max_daily_minutes, weekly_hours, weekly_reminder, guide_enabled)
        if _DAILY_LIMIT_RE.search(folded) and _has_imperative_or_schedule_intent(folded):
            val, err = _extract_daily_minutes(clause, lang)
            if err is not None:
                clarifications.append(err)
            elif val is not None:
                pref_payload["max_daily_minutes"] = val
                cur = current_settings.max_daily_minutes
                before = (
                    (f"{cur} phút" if cur is not None else "Chưa đặt")
                    if lang == "vi"
                    else (f"{cur} min" if cur is not None else "Not set")
                )
                after = f"{val} phút" if lang == "vi" else f"{val} min"
                pref_diffs.append(
                    ActionDiff(
                        label="Giới hạn học mỗi ngày" if lang == "vi" else "Daily study limit",
                        before=before,
                        after=after,
                    )
                )

        if _WEEKLY_HOURS_RE.search(folded) and _has_imperative_or_schedule_intent(folded):
            val, err = _extract_weekly_hours(clause, lang)
            if err is not None:
                clarifications.append(err)
            elif val is not None:
                pref_payload["weekly_hours"] = val
                cur = current_settings.weekly_hours
                before = (
                    (f"{cur} giờ/tuần" if cur is not None else "Chưa đặt")
                    if lang == "vi"
                    else (f"{cur} h/week" if cur is not None else "Not set")
                )
                after = f"{val} giờ/tuần" if lang == "vi" else f"{val} h/week"
                pref_diffs.append(
                    ActionDiff(
                        label="Mục tiêu giờ học mỗi tuần" if lang == "vi" else "Weekly study hours",
                        before=before,
                        after=after,
                    )
                )

        if _WEEKLY_REMINDER_RE.search(folded) and _has_imperative_or_schedule_intent(folded):
            toggle = _extract_bool_toggle(folded)
            if toggle is None:
                clarifications.append(
                    "Bạn muốn bật hay tắt nhắc nhở hằng tuần?"
                    if lang == "vi"
                    else "Would you like to turn weekly reminders on or off?"
                )
            else:
                pref_payload["weekly_reminder"] = toggle
                on_txt, off_txt = ("Bật", "Tắt") if lang == "vi" else ("On", "Off")
                pref_diffs.append(
                    ActionDiff(
                        label="Nhắc nhở hằng tuần" if lang == "vi" else "Weekly reminder",
                        before=on_txt if current_settings.weekly_reminder else off_txt,
                        after=on_txt if toggle else off_txt,
                    )
                )

        if _GUIDE_RE.search(folded) and _has_imperative_or_schedule_intent(folded):
            toggle = _extract_bool_toggle(folded)
            if toggle is None:
                clarifications.append(
                    "Bạn muốn bật hay tắt hướng dẫn bắt đầu?"
                    if lang == "vi"
                    else "Would you like to turn the getting started guide on or off?"
                )
            else:
                pref_payload["guide_enabled"] = toggle
                on_txt, off_txt = ("Bật", "Tắt") if lang == "vi" else ("On", "Off")
                pref_diffs.append(
                    ActionDiff(
                        label="Hướng dẫn bắt đầu" if lang == "vi" else "Getting started guide",
                        before=on_txt if current_settings.guide_enabled else off_txt,
                        after=on_txt if toggle else off_txt,
                    )
                )

        # 3. Update profile (ONLY language & personality)
        if (
            _LANGUAGE_RE.search(folded)
            and not _LANGUAGE_CONTENT_EXCLUSION_RE.search(folded)
            and _has_imperative_or_schedule_intent(folded)
        ):
            target_lang, err = _extract_language(folded, lang)
            if err is not None:
                clarifications.append(err)
            elif target_lang is not None:
                profile_payload["language"] = target_lang
                default_lang = "vi" if current_settings.account_level == "k12" else "en"
                cur_label = (
                    _LANGUAGE_LABELS[lang][current_settings.language]
                    if current_settings.language in ("vi", "en")
                    else (
                        f"Mặc định ({_LANGUAGE_LABELS[lang][default_lang]})"
                        if lang == "vi"
                        else f"Default ({_LANGUAGE_LABELS[lang][default_lang]})"
                    )
                )
                profile_diffs.append(
                    ActionDiff(
                        label="Ngôn ngữ" if lang == "vi" else "Language",
                        before=cur_label,
                        after=_LANGUAGE_LABELS[lang][target_lang],
                    )
                )

        if _PERSONALITY_RE.search(folded) and _has_imperative_or_schedule_intent(folded):
            target_p, err = _extract_personality(folded, lang)
            if err is not None:
                clarifications.append(err)
            elif target_p is not None:
                profile_payload["personality"] = target_p
                cur_p = _PERSONALITY_LABELS[lang].get(
                    current_settings.personality, current_settings.personality
                )
                profile_diffs.append(
                    ActionDiff(
                        label="Tính cách của Mina" if lang == "vi" else "Mina's personality",
                        before=cur_p,
                        after=_PERSONALITY_LABELS[lang][target_p],
                    )
                )

        # 4. Set availability (add or remove free time; always preserves other existing windows)
        is_avail_remove = bool(_AVAIL_REMOVE_RE.search(folded))
        is_avail_add = not is_avail_remove and bool(_AVAIL_ADD_RE.search(folded))
        if (
            (is_avail_add or is_avail_remove)
            and not _AVAIL_CS_EXCLUSION_RE.search(folded)
            and _has_imperative_or_schedule_intent(folded, allow_declarative_schedule=is_avail_add)
        ):
            is_explicit_cmd = is_avail_remove or bool(_EXPLICIT_SCHEDULE_CMD_RE.search(folded))
            target_date, is_wd_rel, date_err = _parse_date_from_clause(clause, folded, local_dt)
            time_tuple, time_err = _extract_time_range(clause, folded, lang)
            # Declarative chat ("Mình rảnh rồi, giải thích Dijkstra giúp mình") without date or time is not a schedule action.
            if not is_explicit_cmd and target_date is None and time_tuple is None:
                continue
            if date_err is not None:
                clarifications.append(
                    "Ngày bạn nhập chưa hợp lệ. Bạn hãy kiểm tra lại ngày tháng nhé."
                    if lang == "vi"
                    else "That date isn't valid. Please double-check the day and month."
                )
                continue
            if target_date is None:
                clarifications.append(
                    "Bạn muốn cập nhật giờ rảnh vào ngày nào (ví dụ: ngày mai, thứ 7)?"
                    if lang == "vi"
                    else "Which day would you like to update your availability for?"
                )
                continue
            if time_err is not None or time_tuple is None:
                clarifications.append(time_err or "")
                continue
            start_dt, end_dt = _build_local_interval(
                target_date, *time_tuple, zone, local_dt, is_wd_rel
            )
            if end_dt <= local_dt:
                if is_explicit_cmd:
                    clarifications.append(
                        "Khung giờ đó đã qua rồi. Bạn hãy chọn một khung giờ trong tương lai nhé."
                        if lang == "vi"
                        else "That time window has already ended. Please choose a future time window."
                    )
                continue
            if (end_dt - start_dt).days > MAX_RANGE_DAYS:
                clarifications.append(
                    "Khung giờ không được vượt quá 90 ngày."
                    if lang == "vi"
                    else "A time range cannot exceed 90 days."
                )
                continue
            window_label = _format_local_window(start_dt, end_dt, zone, lang)
            existing_count = len(current_settings.availability)
            if is_avail_remove:
                new_windows, changed = _subtract_window(
                    current_settings.availability, start_dt, end_dt
                )
                if not changed:
                    clarifications.append(
                        f"Mình không tìm thấy khung giờ rảnh nào trùng với {window_label} để xóa."
                        if lang == "vi"
                        else f"I couldn't find an existing availability window overlapping {window_label}."
                    )
                    continue
                other_actions.append(
                    CompanionAction(
                        kind="set_availability",
                        title="Xóa khung giờ rảnh" if lang == "vi" else "Remove availability window",
                        changes=(
                            ActionDiff(
                                label="Giờ rảnh" if lang == "vi" else "Availability",
                                before=(
                                    f"{existing_count} khung giờ"
                                    if lang == "vi"
                                    else f"{existing_count} window(s)"
                                ),
                                after=(
                                    f"− {window_label} (còn {len(new_windows)} khung giờ)"
                                    if lang == "vi"
                                    else f"− {window_label} ({len(new_windows)} remaining)"
                                ),
                            ),
                        ),
                        payload={
                            "windows": [
                                {"starts_at": _to_utc_iso(s), "ends_at": _to_utc_iso(e)}
                                for s, e in new_windows
                            ],
                            "keep_sessions": False,
                        },
                    )
                )
            else:
                new_windows = _add_window(current_settings.availability, start_dt, end_dt)
                other_actions.append(
                    CompanionAction(
                        kind="set_availability",
                        title="Thêm khung giờ rảnh" if lang == "vi" else "Add availability window",
                        changes=(
                            ActionDiff(
                                label="Giờ rảnh" if lang == "vi" else "Availability",
                                before=(
                                    f"{existing_count} khung giờ"
                                    if existing_count
                                    else "Chưa có"
                                )
                                if lang == "vi"
                                else (
                                    f"{existing_count} window(s)"
                                    if existing_count
                                    else "None"
                                ),
                                after=(
                                    f"+ {window_label} (tổng {len(new_windows)} khung giờ)"
                                    if lang == "vi"
                                    else f"+ {window_label} ({len(new_windows)} total)"
                                ),
                            ),
                        ),
                        payload={
                            "windows": [
                                {"starts_at": _to_utc_iso(s), "ends_at": _to_utc_iso(e)}
                                for s, e in new_windows
                            ],
                            "keep_sessions": True,
                        },
                    )
                )
            continue

        # 5. Add busy block
        if (
            _BUSY_RE.search(folded)
            and not _BUSY_CS_EXCLUSION_RE.search(folded)
            and _has_imperative_or_schedule_intent(folded, allow_declarative_schedule=True)
        ):
            is_explicit_cmd = bool(_EXPLICIT_SCHEDULE_CMD_RE.search(folded))
            target_date, is_wd_rel, date_err = _parse_date_from_clause(clause, folded, local_dt)
            time_tuple, time_err = _extract_time_range(clause, folded, lang)
            # Declarative chat ("I'm busy with finals, help me focus") without date or time is not a calendar command.
            if not is_explicit_cmd and target_date is None and time_tuple is None:
                continue
            if date_err is not None:
                clarifications.append(
                    "Ngày bạn nhập chưa hợp lệ. Bạn hãy kiểm tra lại ngày tháng nhé."
                    if lang == "vi"
                    else "That date isn't valid. Please double-check the day and month."
                )
                continue
            if target_date is None:
                clarifications.append(
                    "Bạn bận vào ngày nào (ví dụ: hôm nay, ngày mai, tối thứ 3)?"
                    if lang == "vi"
                    else "Which day are you busy (for example, today, tomorrow, or Tuesday)?"
                )
                continue
            if time_err is not None or time_tuple is None:
                clarifications.append(time_err or "")
                continue
            start_dt, end_dt = _build_local_interval(
                target_date, *time_tuple, zone, local_dt, is_wd_rel
            )
            if end_dt <= local_dt:
                if is_explicit_cmd:
                    clarifications.append(
                        "Khung giờ đó đã qua rồi. Bạn hãy chọn một khung giờ trong tương lai nhé."
                        if lang == "vi"
                        else "That time window has already ended. Please choose a future time window."
                    )
                continue
            if (end_dt - start_dt).days > MAX_RANGE_DAYS:
                clarifications.append(
                    "Khung giờ bận không được vượt quá 90 ngày."
                    if lang == "vi"
                    else "A busy block cannot exceed 90 days."
                )
                continue
            block_title = _extract_busy_title(folded, lang)
            window_label = _format_local_window(start_dt, end_dt, zone, lang)
            other_actions.append(
                CompanionAction(
                    kind="add_busy_block",
                    title="Thêm khung giờ bận" if lang == "vi" else "Add busy block",
                    changes=(
                        ActionDiff(
                            label="Lịch bận" if lang == "vi" else "Busy block",
                            before="Chưa chặn" if lang == "vi" else "Not blocked",
                            after=f"{block_title} · {window_label}",
                        ),
                    ),
                    payload={
                        "title": block_title,
                        "starts_at": _to_utc_iso(start_dt),
                        "ends_at": _to_utc_iso(end_dt),
                    },
                )
            )
            continue

        # 6. Replan schedule
        if (
            _REPLAN_RE.search(folded)
            and not _REPLAN_CS_EXCLUSION_RE.search(folded)
            and _has_imperative_or_schedule_intent(folded)
        ):
            start_dt, end_dt = _build_replan_window(folded, local_dt, zone)
            daily_limit = current_settings.max_daily_minutes or 120
            weekly_limit = (
                current_settings.weekly_hours * 60
                if current_settings.weekly_hours is not None
                else 10080
            )
            range_text = _format_local_date_range(start_dt, end_dt, zone, lang)
            other_actions.append(
                CompanionAction(
                    kind="replan_schedule",
                    title="Xếp lại lịch học" if lang == "vi" else "Replan study schedule",
                    changes=(
                        ActionDiff(
                            label="Khoảng thời gian" if lang == "vi" else "Planning window",
                            before="Lịch hiện tại" if lang == "vi" else "Current schedule",
                            after=range_text,
                        ),
                        ActionDiff(
                            label="Giới hạn mỗi ngày" if lang == "vi" else "Daily limit",
                            before=f"{daily_limit} phút" if lang == "vi" else f"{daily_limit} min",
                            after=f"{daily_limit} phút" if lang == "vi" else f"{daily_limit} min",
                        ),
                    ),
                    payload={
                        "starts_at": _to_utc_iso(start_dt),
                        "ends_at": _to_utc_iso(end_dt),
                        "max_session_minutes": 60,
                        "min_session_minutes": 15,
                        "daily_limit_minutes": daily_limit,
                        "weekly_limit_minutes": weekly_limit,
                        "commit": True,
                    },
                )
            )

    actions: list[CompanionAction] = []
    if pref_payload:
        actions.append(
            CompanionAction(
                kind="update_preferences",
                title="Cập nhật tùy chọn học tập" if lang == "vi" else "Update learning preferences",
                changes=tuple(pref_diffs),
                payload=pref_payload,
            )
        )
    if profile_payload:
        actions.append(
            CompanionAction(
                kind="update_profile",
                title="Cập nhật hồ sơ" if lang == "vi" else "Update profile",
                changes=tuple(profile_diffs),
                payload=profile_payload,
            )
        )
    actions.extend(other_actions)

    if actions:
        return ActionParseResult(actions=tuple(actions))
    if saw_forbidden:
        return ActionParseResult(settings_redirect=_settings_redirect_message(lang))
    if clarifications:
        return ActionParseResult(clarification=" ".join(c for c in clarifications if c).strip())
    return ActionParseResult()


def format_action_confirmation_reply(
    actions: tuple[CompanionAction, ...], lang: MinaLanguage
) -> str:
    """Format Mina's reply when actions are proposed: prepared, needs confirmation, never done."""
    titles = ", ".join(action.title for action in actions)
    if lang == "vi":
        return (
            f"Mình đã chuẩn bị đề xuất thay đổi ({titles}) ở thẻ bên dưới. "
            "Thay đổi chưa được lưu — bạn hãy kiểm tra và nhấn Áp dụng để xác nhận, "
            "hoặc nhấn Hủy nếu không muốn thực hiện nhé."
        )
    return (
        f"I've prepared the proposed change ({titles}) in the card below. "
        "Nothing has been saved yet — please review it and click Apply to confirm, "
        "or Cancel to dismiss."
    )

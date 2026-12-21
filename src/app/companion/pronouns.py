"""Vietnamese pronoun resolution, detection, and role-aware fallback replacement.

Pure domain module (ADR 003): no HTTP, database, or LLM dependencies.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from unicodedata import normalize


@dataclass(frozen=True)
class VietnamesePronouns:
    """Resolved Vietnamese pronoun pair (Mina's self-reference, learner address)."""

    self_term: Literal["mình", "em", "chị", "anh"] = "mình"
    user_term: Literal["bạn", "anh", "em", "chị"] = "bạn"


DEFAULT_VIETNAMESE_PRONOUNS = VietnamesePronouns("mình", "bạn")

_GENDERED_PRONOUNS = frozenset({"anh", "em", "chị"})
_SENTENCE_START_RE = re.compile(r"(?:^|[.!?…:\n—–])\s*$")

_VI_DIACRITIC_RE = re.compile(
    r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]"
)
_UNACCENTED_VI_CUE_RE = re.compile(
    r"\b(?:chao|cam on|hom nay|hom qua|ngay mai|minh|ban|giup|khong|nhe|nha|nhi|"
    r"met|vui|buon|hoc|xong|roi|qua|lam|oi|goi|xung|dung|thoi|ke|chuyen|khoe)\b"
)

# Exclusions: words containing anh / em / chị that are NOT address or self pronouns.
_NON_ADDRESS_CASE_SENSITIVE_RE = re.compile(
    r"\bEM\b"
    r"|\b(?:Minh|Lan|Tuấn|Quốc|Hải|Ngọc|Đức|Việt|Hoàng|Thảo|Phương|Quỳnh|Khánh|"
    r"Bảo|Gia|Nhật|Thế|Hồng|Mai|Linh|Tú|Kiều|Trâm|Tâm|Vân|Hà|Huy|Duy|Nam|Đình|"
    r"Trung|Xuân|Kim|Thanh|Quang)\s+Anh\b"
)
_NON_ADDRESS_VI_RE = re.compile(
    r"(?:"
    r"\b(?:tiếng|tieng|nước|nuoc|người|nguoi|vương quốc|vuong quoc|đế quốc|de quoc|"
    r"bảng|bang|môn|mon|bài|bai|từ|tu|chữ|chu|sách|sach|lớp|lop|thi|học|hoc|"
    r"dịch(?:\s+sang)?|dich(?:\s+sang)?|nói|noi|viết|viet|bằng|bang|sang)\s+anh\b"
    r"|\banh\s+(?:văn|van|ngữ|ngu|hùng|hung|dũng|dung|minh|tài|tai|tuấn|tuan|quốc|quoc|mỹ|my)\b"
    r"|\b(?:anh\s*[-–/]\s*(?:việt|viet)|(?:việt|viet)\s*[-–/]\s*anh)\b"
    r"|\b(?:tinh|tình)\s+anh\b"
    r"|\b(?:đàn|dan)\s+(?:anh|chị|chi|em)\b"
    r"|\b(?:trẻ|tre)\s+em\b"
    r"|\bem\s+(?:bé|be|nhỏ|nho|út|ut|gái|gai|trai|ruột|ruot|họ|ho|dâu|dau|rể|re|"
    r"ấy|ay|ta|kia|đó|do|này|nay)\b"
    r"|\banh\s+(?:trai|ruột|ruot|cả|ca|hai|ba|tư|tu|họ|ho|rể|re|"
    r"ấy|ay|ta|kia|đó|do|này|nay|bạn|ban|em|chị|chi)\b"
    r"|\b(?:chị|chi)\s+(?:gái|gai|ruột|ruot|cả|ca|hai|ba|họ|ho|dâu|dau|"
    r"ấy|ay|ta|kia|đó|do|này|nay|em)\b"
    r"|\b(?:ông|ong|thằng|thang|người|nguoi|cậu|cau|bác|bac)\s+anh\b"
    r"|\b(?:cô|co|thằng|thang|đứa|dua|người|nguoi|bé|be|chú|chu)\s+em\b"
    r"|\b(?:bà|ba|cô|co|người|nguoi)\s+(?:chị|chi)\b"
    r"|\b(?:anh|chị|chi|em)\s+(?:(?:của|cua)\s+)?(?:mình|minh|tôi|toi|tớ|to|"
    r"bạn|ban|cậu|cau|họ|ho|nó|no|nhà\s+mình|nha\s+minh|nhà\s+bạn|nha\s+ban)\b"
    r"|(?:\d+(?:\.\d+)?)\s*em\b"
    r"|\b(?:đơn vị|don vi|thẻ|the|thuật toán|thuat toan|sóng|song|mô hình|mo hinh)\s+em\b"
    r"|['’]em\b"
    r"|\bchi[-\s]?(?:square|squared|test)\b"
    r")",
    re.IGNORECASE,
)

# Explicit reset to neutral mình/bạn (checked on NFC-lowercased text with quotes unwrapped).
_NEUTRAL_RESET_RE = re.compile(
    r"(?:"
    r"\b(?:gọi|goi|xưng(?:\s+hô)?|xung(?:\s+ho)?|cứ gọi|cu goi|chỉ gọi|chi goi)\s+"
    r"(?:mình|minh|tôi|toi|tớ|to|nhau)?\s*(?:là|la|bằng|bang)?\s*"
    r"(?:mình\s*[/,\-–\s]\s*bạn|minh\s*[/,\-–\s]\s*ban|"
    r"bạn\s*[/,\-–\s]\s*mình|ban\s*[/,\-–\s]\s*minh|"
    r"bạn|ban)(?:\s+(?:thôi|thoi|nhé|nhe|nha|đi|di|nhỉ|nhi))?\b"
    r"|\b(?:đừng|dung|không cần|khong can|khỏi|khoi|thôi đừng|thoi dung)\s+"
    r"(?:gọi|goi|xưng|xung)(?:\s+(?:mình|minh|tôi|toi|tớ|to))?\s+"
    r"(?:là|la)?\s*(?:anh|em|chị|chi)\b"
    r"|\b(?:mình|minh|tôi|toi|tớ|to)\s+(?:không|khong)\s+(?:phải|phai)\s+"
    r"(?:là|la)?\s*(?:anh|chị|chi|em)\b"
    r"|\b(?:xưng|xung|dùng|dung)\s+(?:mình|minh)\s*(?:/|-|và|va|với|voi)\s*(?:bạn|ban)\b"
    r")"
)

_EXPLICIT_USER_ANH_RE = re.compile(
    r"\b(?:gọi|goi)\s+(?:mình|minh|tôi|toi|anh)?\s*(?:là|la)\s+anh\b"
    r"|\b(?:xưng|xung)\s+em\s+(?:gọi|goi|với|voi)\s+anh\b"
    r"|\b(?:xưng|xung)\s+anh\s*[/,\-–\s]\s*em\b"
)
_EXPLICIT_USER_CHI_RE = re.compile(
    r"\b(?:gọi|goi)\s+(?:mình|minh|tôi|toi|chị|chi)?\s*(?:là|la)\s+(?:chị|chi)\b"
    r"|\b(?:xưng|xung)\s+em\s+(?:gọi|goi|với|voi)\s+(?:chị|chi)\b"
    r"|\b(?:xưng|xung)\s+(?:chị|chi)\s*[/,\-–\s]\s*em\b"
)
_EXPLICIT_USER_EM_WITH_ANH_RE = re.compile(
    r"\b(?:gọi|goi)\s+(?:mình|minh|tôi|toi|em)?\s*(?:là|la)\s+em\b.*\b(?:xưng|xung)\s+anh\b"
    r"|\b(?:xưng|xung)\s+anh\b.*\b(?:gọi|goi)\s+(?:mình|minh|tôi|toi|em)?\s*(?:là|la)\s+em\b"
    r"|\b(?:xưng|xung)\s+anh\s+(?:gọi|goi|với|voi)\s+em\b"
)
_EXPLICIT_USER_EM_RE = re.compile(
    r"\b(?:gọi|goi)\s+(?:mình|minh|tôi|toi|em)?\s*(?:là|la)\s+em\b"
    r"|\b(?:xưng|xung)\s+(?:chị|chi)\b.*\b(?:gọi|goi)\s+(?:mình|minh|tôi|toi|em)?\s*(?:là|la)\s+em\b"
    r"|\b(?:xưng|xung)\s+(?:chị|chi)\s+(?:gọi|goi|với|voi)\s+em\b"
)

# Direct address toward Mina in user messages.
_USER_CALLS_MINA_CHI_RE = re.compile(
    r"\b(?:chào|chao|cảm ơn|cam on|nhờ|nho|hỏi|hoi|giúp|giup)\s+chị\b"
    r"|\bchị\s+(?:ơi|oi|mina|à|a|nhé|nhe|nha|có thể|co the|giúp|giup|kể|ke|khỏe|khoe|thế nào|the nao)\b"
)
_USER_CALLS_MINA_CHI_UNACCENTED_RE = re.compile(
    r"\b(?:chao|cam on|nho|hoi|giup)\s+chi\b"
    r"|\bchi\s+(?:oi|mina|nhe|nha|co the|giup|ke|khoe|the nao)\b"
)
_USER_CALLS_MINA_ANH_RE = re.compile(
    r"\b(?:chào|chao|cảm ơn|cam on|nhờ|nho|hỏi|hoi)\s+anh\b"
    r"|\banh\s+(?:ơi|oi|mina|có thể|co the|giúp|giup|kể|ke|khỏe|khoe|thế nào|the nao)\b"
)
_USER_CALLS_MINA_EM_RE = re.compile(
    r"\b(?:chào|chao|cảm ơn|cam on|nhờ|nho|hỏi|hoi|nhớ|nho|thương|thuong|yêu|yeu|"
    r"tin|hiểu|hieu|nghe|thấy|thay|thích|thich|khen|gặp|gap)\s+em\b"
    r"|\bem\s+(?:ơi|oi|mina|à|a|ạ|nhé|nhe|nha|nhỉ|nhi|nè|ne|khỏe|khoe|thế nào|the nao|"
    r"có thể|co the|kể|ke|giúp|giup|nghĩ sao|nghi sao|thấy sao|thay sao|"
    r"nói đúng|noi dung|dễ thương|de thuong|đáng yêu|dang yeu|tuyệt|tuyet|giỏi|gioi|"
    r"thông minh|thong minh|tốt bụng|tot bung|chu đáo|chu dao|tâm lý|tam ly|xinh|đẹp|dep)\b"
    r"|\b(?:nhé|nhe|nha|nhỉ|nhi|nè|ne|à|a|ạ|đi|di|đó|do|đấy|day)\s+em(?=\s*[,!?.…:;)]|$)"
)
_USER_NEUTRAL_SELF_RE = re.compile(r"\b(?:mình|minh|tôi|toi|tớ|to)\b")
_EXPLICIT_LEARNER_SELF_EM_RE = re.compile(
    r"\bem\s+(?:mệt|met|buồn|buon|vui|lo|sợ|so|đang|dang|đã|da|vừa|vua|sẽ|se|"
    r"muốn|muon|cần|can|không|khong|ko|chưa|chua|cũng|cung|mới|moi|học|hoc|"
    r"làm|lam|thi|ngủ|ngu|ăn|an|rảnh|ranh|bận|ban|xong|bị|bi|tên|ten|hỏi|hoi|nhờ|nho)\b"
    r"|\b(?:cho|giúp|giup|của|cua)\s+em\b"
)


def _find_protected_spans(
    text: str, protected_terms: Sequence[str] = ()
) -> list[tuple[int, int]]:
    """Return character spans in ``text`` that must never count as gendered address."""
    spans: list[tuple[int, int]] = []
    for match in _NON_ADDRESS_CASE_SENSITIVE_RE.finditer(text):
        spans.append(match.span())
    for match in _NON_ADDRESS_VI_RE.finditer(text):
        spans.append(match.span())
    for term in protected_terms:
        cleaned = (term or "").strip()
        if not cleaned:
            continue
        is_pronoun_homograph = cleaned.casefold() in _GENDERED_PRONOUNS
        flags = 0 if is_pronoun_homograph else re.IGNORECASE
        for match in re.finditer(rf"(?<!\w){re.escape(cleaned)}(?!\w)", text, flags=flags):
            if is_pronoun_homograph and _SENTENCE_START_RE.search(text[: match.start()]):
                # Sentence-initial "Anh" / "Em" / "Chị" is usually a capitalized pronoun, not a name.
                continue
            spans.append(match.span())
    return spans


def _mask_spans(text: str, spans: list[tuple[int, int]]) -> str:
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        for idx in range(start, end):
            chars[idx] = " "
    return "".join(chars)


def _is_vietnamese_user_message(text: str) -> bool:
    from app.companion.mina import _ENGLISH_WORD, fold_text, mina_language

    if _VI_DIACRITIC_RE.search(text.casefold()):
        return True
    if mina_language(text) == "vi":
        return True
    folded = fold_text(text)
    vi_hits = len(_UNACCENTED_VI_CUE_RE.findall(folded))
    en_hits = len(_ENGLISH_WORD.findall(text.casefold()))
    return vi_hits >= 2 and vi_hits >= en_hits


def _pronoun_choice_in_user_message(
    raw_message: str, protected_terms: Sequence[str] = ()
) -> VietnamesePronouns | None:
    """Return the pronoun pair explicitly chosen in one user message, or None."""
    text = normalize("NFC", raw_message or "").strip()
    if not text or not _is_vietnamese_user_message(text):
        return None
    unquoted = re.sub(r'["“”\'‘’`]', " ", text).casefold()
    unquoted = re.sub(r"\s+", " ", unquoted).strip()

    # 1. Explicit neutral reset and explicit pair commands win over incidental mentions.
    if _NEUTRAL_RESET_RE.search(unquoted):
        return DEFAULT_VIETNAMESE_PRONOUNS
    if _EXPLICIT_USER_ANH_RE.search(unquoted):
        return VietnamesePronouns("em", "anh")
    if _EXPLICIT_USER_CHI_RE.search(unquoted):
        return VietnamesePronouns("em", "chị")
    if _EXPLICIT_USER_EM_WITH_ANH_RE.search(unquoted):
        return VietnamesePronouns("anh", "em")
    if _EXPLICIT_USER_EM_RE.search(unquoted):
        return VietnamesePronouns("chị", "em")

    # 2. Mask non-address exclusions (tiếng Anh, nước Anh, anh trai mình, trẻ em, learner names, ...).
    masked = _mask_spans(text, _find_protected_spans(text, protected_terms)).casefold()
    has_diacritics = bool(_VI_DIACRITIC_RE.search(text.casefold()))

    # Detect who the learner called Mina.
    calls_mina_chi = bool(_USER_CALLS_MINA_CHI_RE.search(masked)) or (
        not has_diacritics and bool(_USER_CALLS_MINA_CHI_UNACCENTED_RE.search(masked))
    )
    calls_mina_anh = bool(_USER_CALLS_MINA_ANH_RE.search(masked))

    # Remove direct Mina-vocatives before checking how the learner refers to themselves.
    without_mina_addr = _USER_CALLS_MINA_CHI_RE.sub(" ", masked)
    if not has_diacritics:
        without_mina_addr = _USER_CALLS_MINA_CHI_UNACCENTED_RE.sub(" ", without_mina_addr)
    without_mina_addr = _USER_CALLS_MINA_ANH_RE.sub(" ", without_mina_addr)
    without_mina_addr = _USER_CALLS_MINA_EM_RE.sub(" ", without_mina_addr)

    self_anh = bool(re.search(r"\banh\b", without_mina_addr))
    self_chi = bool(re.search(r"\bchị\b", without_mina_addr))
    has_neutral_self = bool(_USER_NEUTRAL_SELF_RE.search(without_mina_addr))
    self_em = not has_neutral_self and bool(_EXPLICIT_LEARNER_SELF_EM_RE.search(without_mina_addr))

    if self_anh:
        return VietnamesePronouns("em", "anh")
    if self_chi:
        return VietnamesePronouns("em", "chị")
    if calls_mina_chi:
        return VietnamesePronouns("chị", "em")
    if calls_mina_anh:
        return VietnamesePronouns("anh", "em")
    if self_em:
        return VietnamesePronouns("chị", "em")
    # Calling Mina "em" alone without an explicit learner-self pronoun must NOT infer ("chị", "em").
    return None


def resolve_vietnamese_pronouns(
    message: str,
    history: Sequence[tuple[str, str]],
    protected_terms: Sequence[str] = (),
) -> VietnamesePronouns:
    """Resolve the Vietnamese pronoun pair from the learner's OWN messages only.

    Scans user rows in ``history`` chronologically followed by ``message``; never reads
    assistant rows or context values. Most recent explicit choice wins; defaults to mình/bạn.
    """
    resolved = DEFAULT_VIETNAMESE_PRONOUNS
    for role, content in history:
        if role != "user":
            continue
        choice = _pronoun_choice_in_user_message(content, protected_terms)
        if choice is not None:
            resolved = choice
    current_choice = _pronoun_choice_in_user_message(message, protected_terms)
    if current_choice is not None:
        resolved = current_choice
    return resolved


def has_unchosen_vietnamese_pronoun(
    reply: str,
    expected: VietnamesePronouns,
    protected_terms: Sequence[str] = (),
) -> bool:
    """Return True if a Vietnamese reply uses gendered anh/em/chị not chosen by the learner."""
    text = normalize("NFC", reply or "")
    if not text:
        return False
    allowed = {expected.self_term, expected.user_term}
    disallowed = _GENDERED_PRONOUNS - allowed
    if not disallowed:
        return False
    masked = _mask_spans(text, _find_protected_spans(text, protected_terms)).casefold()
    pattern = r"\b(?:" + "|".join(sorted(disallowed)) + r")\b"
    return bool(re.search(pattern, masked))


def _match_case(original: str, target: str) -> str:
    if original.isupper() and len(original) > 1:
        return target.upper()
    if original and original[0].isupper():
        return target[0].upper() + target[1:]
    return target


_USER_PRE_RE = re.compile(
    r"(?:hả|à|ạ|nhé|nha|nhỉ|ơi|nè|nhá|đấy|đó|chứ|ha|hen|"
    r"chào|cảm ơn|chúc|thương|yêu|nhớ|mừng cho|ủng hộ|động viên|khen|tự hào về|"
    r"kể cho|nói với|nhắn cho|giúp cho|hiểu cho|"
    r"hôm nay|tối nay|sáng nay|chiều nay|hôm qua|ngày mai|tuần này|lúc này|bây giờ|giờ|"
    r"chắc|có vẻ)\s+$",
    re.IGNORECASE,
)
_USER_POST_RE = re.compile(
    r"^\s+(?:ơi|à|ạ|nhé|nha|nhỉ|nè|nhá|đấy|đó|hả|ha|hen|"
    r"học|làm|nghỉ|ngủ|ăn|uống|đừng|chưa|giỏi|tuyệt|mệt|buồn|ổn|khỏe|"
    r"thử|xem|xong|bận|rảnh|cố|đạt|hoàn thành|chọn|giữ|tập trung|"
    r"thế nào|sao|quá|hơi|nên|hãy|cứ|cần)\b",
    re.IGNORECASE,
)
_SELF_PRE_RE = re.compile(
    r"(?:để|thì|là|và|nhưng|mà|nên|vì|nếu|khi|rằng)\s+$",
    re.IGNORECASE,
)
_SELF_POST_RE = re.compile(
    r"^\s+(?:luôn\s+ở\s+đây|ở\s+đây|đang\s+nghe|lắng\s+nghe|sẵn\s+sàng|có\s+đấy|có\s+mặt|"
    r"sẽ\s+giúp|giúp|nghe|hiểu|nghĩ|biết|tin|mong|hy\s+vọng|hứa|xin|cảm\s+ơn|"
    r"chào|chúc|mừng|tự\s+hào|thấy|vui|đồng\s+hành|kể|nói|hỏi|cũng|luôn|vẫn|có|"
    r"đây|cạnh|bên|thương|nhớ|sẽ)\b",
    re.IGNORECASE,
)
_CHO_SELF_RE = re.compile(r"cho\s+$", re.IGNORECASE)
_CHO_SELF_POST_RE = re.compile(r"^\s+(?:hỏi|xem|biết|thử|xin|nghe|nói|kể|giúp)\b", re.IGNORECASE)
_USER_AFTER_OBJECT_PRE_RE = re.compile(
    r"(?:với|cho|của|về|cùng|bên|cạnh|giúp|nghe|hỏi|kể|nói|nhắn|thấy|hiểu|tin)\s+$",
    re.IGNORECASE,
)


def _classify_pronoun_role(
    text: str, start: int, end: int
) -> Literal["self", "user"] | None:
    """Classify an occurrence of ``anh``/``chị``/``em`` as speaker-self or user-address.

    Returns ``None`` when the context is ambiguous so callers leave the word untouched.
    """
    before = text[:start]
    after = text[end:]

    user_score = 0
    self_score = 0

    if _USER_PRE_RE.search(before):
        user_score += 2
    if re.search(r",\s*$", before) and re.match(r"^\s*(?:[,!?.…:;)]|$)", after):
        user_score += 2
    if _USER_POST_RE.search(after):
        user_score += 2
    if _SELF_PRE_RE.search(before):
        self_score += 2
    if _SELF_POST_RE.search(after):
        self_score += 2
    if re.search(r"\b(?:giúp|cho)\s+(?:anh|chị|bạn)\b", after, re.IGNORECASE):
        self_score += 2
    if _CHO_SELF_RE.search(before) and _CHO_SELF_POST_RE.search(after):
        self_score += 2
    elif _USER_AFTER_OBJECT_PRE_RE.search(before) and user_score == 0 and self_score == 0:
        user_score += 1

    if user_score > self_score:
        return "user"
    if self_score > user_score:
        return "self"
    if (
        user_score == 0
        and self_score == 0
        and _SENTENCE_START_RE.search(before)
        and re.match(r"^\s*[,!?.…]", after)
    ):
        return "user"
    return None


def replace_unchosen_vietnamese_pronouns(
    reply: str,
    expected: VietnamesePronouns,
    protected_terms: Sequence[str] = (),
) -> str:
    """Carefully replace clearly-classified unchosen gendered pronouns, keeping capitalisation.

    Distinguishes speaker self-reference (rewritten to ``expected.self_term``) from
    learner address (rewritten to ``expected.user_term``) to avoid role inversions.
    Leaves protected non-address spans and ambiguous occurrences untouched.
    """
    text = normalize("NFC", reply or "")
    if not text:
        return text
    allowed = {expected.self_term, expected.user_term}
    disallowed = _GENDERED_PRONOUNS - allowed
    if not disallowed:
        return text

    protected = _find_protected_spans(text, protected_terms)

    def _in_protected(start: int, end: int) -> bool:
        return any(ps < end and start < pe for ps, pe in protected)

    pattern = re.compile(
        r"\b(" + "|".join(sorted(disallowed)) + r")\b",
        re.IGNORECASE,
    )
    parts: list[str] = []
    cursor = 0
    for match in pattern.finditer(text):
        start, end = match.span()
        if _in_protected(start, end):
            continue
        role = _classify_pronoun_role(text, start, end)
        if role is None:
            continue
        target = expected.self_term if role == "self" else expected.user_term
        parts.append(text[cursor:start])
        parts.append(_match_case(match.group(1), target))
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)

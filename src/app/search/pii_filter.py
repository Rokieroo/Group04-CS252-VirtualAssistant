"""PII filtering for search queries (spec 11.1 and safeguard 6).

Every query must pass through :func:`filter_pii` before it leaves the process:
syllabi can contain lecturer names, student names, email addresses, phone
numbers, and student IDs.  Search engines never need those values.
"""

from __future__ import annotations

import re

__all__ = ["contains_pii", "filter_pii", "strip_pii"]

# Uppercase letters used by Vietnamese (including accented forms).  We avoid
# the broad ``A-ZÀ-Ỹ`` range because it also contains lowercase characters.
_VN_UPPER = (
    "A-Z"
    "ÀÁÂÃÈÉÊÌÍÒÓÔÕÙÚÝ"
    "ĂĐĨŨƠƯ"
    "ẠẢẤẦẨẪẬẮẰẲẴẶẸẺẼẾỀỂỄỆỈỊỌỎỐỒỔỖỘỚỜỞỠỢỤỦỨỪỬỮỰỲỴỶỸ"
)
_NAME_WORD = rf"[{_VN_UPPER}][^\W\d_]*(?:-[{_VN_UPPER}][^\W\d_]*)*"
# Names never span lines: ``\s`` would swallow the start of the next syllabus line.
_GAP = r"[^\S\n]+"
_NAME = rf"{_NAME_WORD}(?:{_GAP}{_NAME_WORD}){{0,5}}"
_TITLE = r"(?i:(?:ThS|TS|PGS|GS|Dr|Prof|Mr|Mrs|Ms|Th\.S|PGS\.TS|GS\.TS)\.?\s+)"
_HONORIFIC_TITLE = (
    r"(?i:\b(?:Thầy|Cô|ThS|TS|PGS|GS|Dr|Prof|Mr|Mrs|Ms|Th\.S|PGS\.TS|GS\.TS)"
    r"\.?\s+)"
)

_EMAIL = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+"
    r"@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+"
)

# Vietnamese mobile numbers start with 0 or +84; allow spaces, dots, and dashes
# commonly used in syllabi (090 123 4567, 090.123.4567, +84 90 123 4567,
# (028) 3835 4266).
_PHONE = re.compile(
    r"(?<![\w+])(?:\(\s*(?:\+?84|0)|\+?84|0)(?:[ .\-()]{0,2}\d){9,10}(?!\w)"
)

_ID_LABEL = re.compile(
    r"(?P<label>(?i:\b(?:mssv|mã\s*(?:số\s*)?sinh\s*viên|mã\s*sv|"
    r"student\s*(?:id|code|number)|sv\s*(?:id|code)|id)\b)"
    r"\s*[:：\-–—|*]?\s*)"
    r"(?P<value>[A-Za-z]{0,4}\d{5,12}[A-Za-z0-9]*)"
)

# Standalone student IDs are typically 7-12 digits.  Keep the range away from
# years (4 digits) and course codes (for example CSC10014, CS252).
_ID_GENERIC = re.compile(r"\b\d{7,12}\b")
_ID_PREFIXED = re.compile(r"\b[A-Za-z]{1,2}\d{6,10}\b")

_NAME_LABEL = re.compile(
    r"(?P<label>(?i:\b(?:"
    r"(?:"
    r"họ\s+(?:và\s+)?tên(?:\s+(?:sinh\s+viên|sv|giảng\s+viên|gv|giáo\s+viên))?|"
    r"họ\s+tên(?:\s+(?:sinh\s+viên|sv|giảng\s+viên|gv|giáo\s+viên))?|"
    r"tên(?:\s+(?:sinh\s+viên|sv|giảng\s+viên|gv|giáo\s+viên))?|"
    r"giảng\s+viên(?:\s+(?:phụ\s+trách|hướng\s+dẫn|chính|bộ\s+môn))?|"
    r"giáo\s+viên|"
    r"gv(?:\s*(?:hd|pt|chính))?|cbgd|"
    r"người\s+(?:hướng\s+dẫn|thực\s+hiện)|trợ\s+giảng|teaching\s+assistant|"
    r"sinh\s+viên(?:\s+(?:thực\s+hiện|thực\s+tập))?|sv|học\s+viên|"
    r"teacher(?:\s+name)?|instructor(?:\s+name)?|lecturer(?:\s+name)?|"
    r"student\s+name|full\s+name"
    r")\b(?!\s+(?i:sv|sinh\s+viên|gv|giảng\s+viên|giáo\s+viên)\b)\s*(?:[:：\-–—|*]\s*)?|"
    r"(?:student(?!\s+(?:id|code|number)\b)|name)\b\s*[:：\-–—|*]\s*"
    r")))"
    rf"(?P<title>(?:{_TITLE})*)"
    # A title is never the name; this also keeps masking idempotent.
    rf"(?!{_HONORIFIC_TITLE})(?P<name>{_NAME})"
)

_HONORIFIC = re.compile(
    rf"(?P<title>(?:{_HONORIFIC_TITLE})+)(?P<name>{_NAME})"
)

# A bare Vietnamese name has no label to anchor it.  A short surname list plus
# the uppercase-word shape catches the common case without masking ordinary
# topic phrases (for example, "Problem framing" or "Do Not Forget Base Case").
# Exclude common English words ("Do", "Go", "To", "He") from unaccented bare
# surnames; unaccented "Do" only matches when followed by a Vietnamese middle name.
_SURNAME = (
    r"(?:Nguyễn|Nguyen|Trần|Tran|Lê|Le|Phạm|Pham|Hoàng|Hoang|Huỳnh|Huynh|"
    r"Phan|Vũ|Vu|Võ|Vo|Đặng|Dang|Bùi|Bui|Đỗ|Hồ|Ho|Ngô|Ngo|Dương|Duong|"
    r"Lý|Ly|Đinh|Dinh|Trịnh|Trinh|Lưu|Luu|Trương|Truong|Tạ|Ta|Phùng|Phung|"
    r"Mai|Tô|Đoàn|Doan|Vương|Vuong|Lâm|Lam|Thái|Thai)"
)
_VN_MIDDLE = (
    r"(?:Van|Thi|Quang|Minh|Hoang|Duc|Ngoc|Thanh|Hong|Gia|Huu|Xuan|Trung|"
    r"Quoc|Tuan|Bao|Khanh|Phuong|Nhat|Tien|Cong|Duy|Thao|Thuy)"
)
_BARE_NAME = re.compile(
    rf"\b(?:(?i:{_SURNAME}){_GAP}{_NAME_WORD}(?:{_GAP}{_NAME_WORD}){{0,4}}|"
    rf"(?i:Do){_GAP}(?i:{_VN_MIDDLE}){_GAP}{_NAME_WORD}(?:{_GAP}{_NAME_WORD}){{0,3}})\b"
)


# Secrets pasted into syllabi (#526, from the retired catalog/privacy.py): access
# tokens by their vendor prefix, and any value written after a password/token label.
_SECRET_TOKEN = re.compile(
    r"\b(?:xox[abprs]-[A-Za-z0-9-]{8,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"github_pat_[A-Za-z0-9_]{20,}|AIza[A-Za-z0-9_-]{30,}|sk-[A-Za-z0-9_-]{20,})"
)
_BEARER_TOKEN = re.compile(r"(?i:\bbearer\s+)[A-Za-z0-9._\-+/=]{8,}")
_SECRET_LABEL = re.compile(
    r"(?P<label>(?i:\b(?:password|passwd|pass|mật\s*khẩu|token|secret|api[\s_-]*key)\b)"
    # The value runs to the end of the line, or to a separator that starts another
    # "label: ..." pair, so a secret holding "," or ";" is never cut short.
    r"\s*[:=：]\s*)(?P<value>[^\r\n]+?)"
    r"(?=\s*(?:[,;|]\s*[^\W\d][\w .-]{0,30}?\s*[:=：]|[\r\n]|$))"
)
# US social security numbers and North American phone numbers: full 10-digit
# forms, plus the 555-xxxx numbers used in examples. Vietnamese ones are ``_PHONE``.
_SSN = re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])")
# Bank account and card numbers run longer than any student ID.
_LONG_NUMBER = re.compile(r"\b\d{13,19}\b")
_US_PHONE = re.compile(
    r"(?<![\w-])(?:(?:\+?1[ .-]?)?(?:\(\d{3}\) ?|\d{3}[ .-])\d{3}[ .-]\d{4}|555-\d{4})(?![\w-])"
)


def _mask_labeled_name(match: re.Match[str]) -> str:
    # Keep the label, separator, and title so the syllabus line stays readable.
    return match.group(0)[: match.start("name") - match.start()] + "[NAME]"


def _mask_honorific(match: re.Match[str]) -> str:
    return f"{match.group('title')}[NAME]"


def filter_pii(text: str) -> str:
    """Return ``text`` with secrets, emails, phones, names, and IDs masked.

    Masking is intentionally conservative: it is always safe to remove a word
    from a search query, while leaking a student's identity is not.
    """

    if not text:
        return text
    cleaned = _SECRET_TOKEN.sub("[SECRET]", text)
    cleaned = _BEARER_TOKEN.sub("Bearer [SECRET]", cleaned)
    cleaned = _SECRET_LABEL.sub(lambda m: f"{m.group('label')}[SECRET]", cleaned)
    cleaned = _EMAIL.sub("[EMAIL]", cleaned)
    cleaned = _PHONE.sub("[PHONE]", cleaned)
    cleaned = _SSN.sub("[ID]", cleaned)
    cleaned = _US_PHONE.sub("[PHONE]", cleaned)
    cleaned = _ID_LABEL.sub(lambda m: f"{m.group('label')}[STUDENT_ID]", cleaned)
    cleaned = _LONG_NUMBER.sub("[ID]", cleaned)
    cleaned = _ID_GENERIC.sub("[STUDENT_ID]", cleaned)
    cleaned = _ID_PREFIXED.sub("[STUDENT_ID]", cleaned)
    cleaned = _NAME_LABEL.sub(_mask_labeled_name, cleaned)
    cleaned = _HONORIFIC.sub(_mask_honorific, cleaned)
    cleaned = _BARE_NAME.sub("[NAME]", cleaned)
    return cleaned


def contains_pii(text: str) -> bool:
    """Whether :func:`filter_pii` would change ``text``."""

    return bool(text) and filter_pii(text) != text


# The name spec 13 and the vetting pipeline use for the same masking (issue #64).
strip_pii = filter_pii

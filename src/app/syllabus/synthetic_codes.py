"""Single source of truth for synthetic course codes derived from curriculum titles.

Pure domain logic (ADR 003): no FastAPI, Starlette, or SQLAlchemy dependencies.
Shared by syllabus classification/extraction (``classifier.py``, ``extract.py``) and
Program Map re-import reconciliation (``program_repository.py``) so generation and
recognition rules never drift out of sync.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata

from app.concepts.normalize import slugify

COURSE_CODE_MAX_LEN = 32
SYNTHETIC_HASH_PREFIX_LEN = 25
SYNTHETIC_SUFFIX_PREFIX_LEN = 29
LEGACY_ARROW_CODE_MAX_LEN = 16

_BARE_GRADE_TITLE = re.compile(
    r"^\s*(?:(?:môn|chương\s+trình|thpt|gdpt|2018)\s+)*"
    r"(?:(?:toán|vật\s*l[ýí]|(?:hóa|hoá)\s*học|sinh\s*học|tin\s*học|tiếng\s*anh|ngữ\s*văn)\s+)?"
    r"(?:lớp|grade)\s*(?:10|11|12)"
    r"(?:\s+(?:thpt|gdpt|2018))*\s*$",
    re.IGNORECASE,
)
_GRADE_NUMBER_RE = re.compile(r"(?:lớp|grade)\s*(10|11|12)\b", re.IGNORECASE)

# Vietnamese tone and letter marks (grave, acute, tilde, hook, dot below, circumflex,
# breve, horn). Folding only these keeps "Toán rời rạc" readable as TOAN-ROI-RAC.
_VIETNAMESE_MARKS = frozenset("\u0300\u0301\u0303\u0309\u0323\u0302\u0306\u031b")
_PLAIN_TITLE = re.compile(r"[A-Za-z0-9]+(?: [A-Za-z0-9]+)*")


def course_title_slug(title: str) -> str:
    """Fold ``title`` to an uppercase ASCII slug (`đ`/`Đ` -> `D`, non-alnum -> `-`)."""
    folded = unicodedata.normalize("NFKD", title.replace("đ", "d").replace("Đ", "D"))
    ascii_text = "".join(ch for ch in folded if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^A-Z0-9]+", "-", ascii_text.upper()).strip("-")


def normalized_title_key(title: str) -> str:
    """NFKC-normalized, whitespace-collapsed, casefolded title key."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", title)).strip().casefold()


def legacy_arrow_course_code(title: str) -> str:
    """Legacy arrow-chain code format (`slugify(title)` stripped to 16 uppercase chars)."""
    return slugify(title).replace("-", "").upper()[:LEGACY_ARROW_CODE_MAX_LEN]


def next_suffixed_code(base_code: str, reserved_codes: set[str]) -> str:
    """Return the first unreserved `<base>-<N>` code starting at `-2`."""
    prefix = base_code[:SYNTHETIC_SUFFIX_PREFIX_LEN].rstrip("-") or "COURSE"
    suffix = 2
    candidate = f"{prefix}-{suffix}"
    while candidate in reserved_codes:
        suffix += 1
        candidate = f"{prefix}-{suffix}"
    return candidate


def _folds_cleanly_to_base(title: str) -> bool:
    """True when ``title`` is plain words whose only lost detail is Vietnamese accents.

    Titles with punctuation ("Data-Science") or other marks ("CŠ101") could share a base
    code with a plainer sibling, so they always get a title hash instead.
    """
    decomposed = unicodedata.normalize("NFD", title.replace("đ", "d").replace("Đ", "D"))
    folded = "".join(ch for ch in decomposed if ch not in _VIETNAMESE_MARKS)
    return bool(_PLAIN_TITLE.fullmatch(re.sub(r"\s+", " ", folded).strip()))


def _is_lossy_fallback_code(title: str, *, is_grade_code: bool) -> bool:
    """True when the base fallback code drops distinguishing words from ``title``."""
    if is_grade_code:
        return not _BARE_GRADE_TITLE.match(title)
    return len(course_title_slug(title)) > COURSE_CODE_MAX_LEN


def stable_synthetic_code(
    title: str,
    *,
    base_code: str,
    is_grade_code: bool,
    reserved_codes: set[str],
) -> str:
    """Derive a stable synthetic course code per printed title without sequential `-2`/`-3` drift.

    Whether a title keeps the readable base code depends only on the title itself (and on a
    printed code already owning the base), never on how many other titles fold to the same
    base, so adding or removing a sibling title does not change this title's code.
    """
    if (
        base_code not in reserved_codes
        and _folds_cleanly_to_base(title)
        and not _is_lossy_fallback_code(title, is_grade_code=is_grade_code)
    ):
        return base_code
    norm_title = normalized_title_key(title)
    prefix = base_code[:SYNTHETIC_HASH_PREFIX_LEN].rstrip("-") or "COURSE"
    attempt = 1
    while True:
        seed = norm_title if attempt == 1 else f"{norm_title}#{attempt}"
        digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:6].upper()
        candidate = f"{prefix}-{digest}"
        if candidate not in reserved_codes:
            return candidate
        attempt += 1


def is_generated_course_code(title: str, code: str | None) -> bool:
    """True when ``code`` matches any synthetic code scheme derived from ``title``.

    Covers:
    - accent-folded slug (truncated at ``COURSE_CODE_MAX_LEN``)
    - slug prefix plus a 6-character title hash (``-<HEX6>``)
    - legacy sequential collision suffixes (``-<N>``)
    - legacy arrow-chain codes (``legacy_arrow_course_code``)
    - K-12 grade codes such as ``TOAN-10``, ``TOAN-10-1A2B3C``, or ``TOAN-10-2``

    A printed curriculum code (e.g. ``CS402`` for ``Data Structures``) returns ``False``.
    """
    normalized_code = (code or "").strip().upper()
    if not normalized_code:
        return False
    slug = course_title_slug(title)
    if not slug:
        return False
    if normalized_code == slug[:COURSE_CODE_MAX_LEN].rstrip("-"):
        return True
    hash_prefix = slug[:SYNTHETIC_HASH_PREFIX_LEN].rstrip("-")
    if hash_prefix and re.fullmatch(re.escape(hash_prefix) + r"-[0-9A-F]{6}", normalized_code):
        return True
    suffix_prefix = slug[:SYNTHETIC_SUFFIX_PREFIX_LEN].rstrip("-")
    if suffix_prefix and re.fullmatch(re.escape(suffix_prefix) + r"-\d+", normalized_code):
        return True
    legacy = legacy_arrow_course_code(title)
    if legacy and normalized_code == legacy:
        return True
    grade = _GRADE_NUMBER_RE.search(title)
    return bool(
        grade
        and re.fullmatch(
            r"[A-Z]+(?:-[A-Z]+)*-" + grade.group(1) + r"(?:-[0-9A-F]{6}|-\d+)?",
            normalized_code,
        )
    )

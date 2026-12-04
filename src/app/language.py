"""Lightweight language cues for English and Vietnamese text."""

# Shared accents such as "é" do not identify Vietnamese by themselves.
_VIETNAMESE = frozenset(
    "ăđơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ"
)


def detect_language(text: str) -> str:
    """Return a rough `vi`, `en` or `other` label from the letters alone."""
    letters = [char for char in text.casefold() if char.isalpha()]
    if not letters:
        return "other"
    if sum(char in _VIETNAMESE for char in letters) >= 0.01 * len(letters):
        return "vi"
    if sum(char.isascii() for char in letters) >= 0.9 * len(letters):
        return "en"
    return "other"

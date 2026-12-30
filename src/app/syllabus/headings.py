"""How a course plan names its units, weeks and assessments: one vocabulary for every parser."""

from __future__ import annotations

import re

LEADING_BULLET = r"(?:[-−–—•*·▪◦●○\uf0b7\uf02d\uf0a7]\s*)?"

# "Chương 2: ...", "Buổi 3 - ...": groups are the kind of unit, its number and its title.
UNIT_LINE = re.compile(
    rf"^\s*{LEADING_BULLET}"
    r"(chương|chapter|chủ\s*đề|chuyên\s*đề|phần|module|bài|buổi|lecture|session|class|unit)"
    r"\s+(\d{1,2}[a-z]?(?:-[a-z]+)?|[ivxlc]+)\s*[.:)\-–]\s*(.+)$",
    re.IGNORECASE,
)

# What may stand between "Week 1" and its topic: a mark, or only a space before a capital
# ("Week 1 Arrays", but not the sentence "Week 1 is an introduction").
_CAPITAL = "A-ZĐĂƠƯÀ-ÖØ-Ý" + "".join(c for c in map(chr, range(0x1EA0, 0x1EFA)) if c.isupper())
WEEK_SEPARATOR = rf"(?:\s*[:|.\-–]\s*|\s+(?-i:(?=[{_CAPITAL}])))"

ASSESSMENT_HINT = re.compile(
    r"midterm|final|quiz|exam|homework|assignment|project|lab|test|rubric|attendance|participation"
    r"|giữa\s*k[ỳì]|cuối\s*k[ỳì]|kiểm\s*tra|bài\s*tập(?:\s*lớn)?|đồ\s*án|thực\s*hành"
    r"|chuyên\s*cần|thường\s*k[ỳì]|quá\s*trình",
    re.IGNORECASE,
)

"""Tags of an untrusted HTML page, found in linear time (#629).

``html.parser`` is not used: before Python 3.13.6 it rescans the rest of the page
for every unclosed tag. A pattern from here always matches once a tag opens and
never overlaps another match, so no part of a page is read twice.
"""

import re


def tag_pattern(name: str) -> re.Pattern[str]:
    """Matches from ``<name`` up to the ``>`` that ends the tag, or to the end of the page.

    As in a browser, a ``>`` or ``<`` inside a quoted attribute value belongs to the tag.
    """
    return re.compile(
        rf"""<{name}\b(?:[^>=]++|=\s*+"[^"]*+"|=\s*+'[^']*+'|=)*+""", re.IGNORECASE
    )

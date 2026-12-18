"""Word equations (OMML, ``m:oMath``) as plain LaTeX-style text.

Word keeps equations in their own namespace with ``m:t`` text, so a reader that
only collects ``w:t`` drops every formula. This turns the common OMML structures
(fractions, scripts, roots, n-ary operators, limits, delimiters, matrices) into
text a student and the LLM can read, e.g. ``\\frac{1}{x^{2}}``.

Only ElementTree-style access (iteration, ``find``, ``get``, ``text``) is used, so
it works on python-docx's lxml elements and on ``xml.etree`` alike.
"""

from collections.abc import Callable
from typing import Any

M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

MATH = M + "oMath"
MATH_PARA = M + "oMathPara"

_ON = frozenset({"1", "on", "true"})
_NARY = {
    "∑": r"\sum",
    "∏": r"\prod",
    "∫": r"\int",
    "∬": r"\iint",
    "∭": r"\iiint",
    "∮": r"\oint",
    "⋃": r"\bigcup",
    "⋂": r"\bigcap",
}
_ACCENT = {
    "\u0302": r"\hat",
    "\u0303": r"\tilde",
    "\u0304": r"\bar",
    "\u20d7": r"\vec",
    "\u0307": r"\dot",
    "\u0308": r"\ddot",
}
# Function names Word types upright; written as LaTeX commands so "sinx" stays readable.
_FUNCTIONS = frozenset({
    "sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan",
    "sinh", "cosh", "tanh", "log", "ln", "exp", "lim", "max", "min", "sup",
    "inf", "det", "gcd",
})


def math_text(node) -> str:
    """One ``m:oMath`` or ``m:oMathPara`` as ``$...$`` text; empty equations give ''."""
    if node.tag == MATH_PARA:
        return " ".join(filter(None, (math_text(m) for m in node.iter(MATH))))
    text = _children(node).strip()
    return f"${text}$" if text else ""


def _val(node, path: str, default: str) -> str:
    found = node.find(path)
    if found is None:
        return default
    return found.get(M + "val", default)


def _flag(node, path: str) -> bool:
    """ECMA-376 ST_OnOff flag; missing means off, bare element defaults to on."""
    found = node.find(path)
    if found is None:
        return False
    return found.get(M + "val", "1").lower() in _ON


def _part(node, name: str) -> str:
    found = node.find(M + name)
    return "" if found is None else _children(found)


def _children(node) -> str:
    return "".join(_convert(child) for child in node)


def _group(text: str) -> str:
    return "{" + text + "}"


def _format_func(name: str) -> str:
    stripped = name.strip()
    return f"\\{stripped}" if stripped in _FUNCTIONS else stripped


def _fraction(node) -> str:
    num, den = _part(node, "num"), _part(node, "den")
    kind = _val(node, f"{M}fPr/{M}type", "bar")
    if kind == "noBar":
        return r"\binom" + _group(num) + _group(den)
    if kind == "lin":
        return f"{num}/{den}"
    return r"\frac" + _group(num) + _group(den)


def _sup(node) -> str:
    return _group(_part(node, "e")) + "^" + _group(_part(node, "sup"))


def _sub(node) -> str:
    return _group(_part(node, "e")) + "_" + _group(_part(node, "sub"))


def _sub_sup(node) -> str:
    return (
        _group(_part(node, "e"))
        + "_" + _group(_part(node, "sub"))
        + "^" + _group(_part(node, "sup"))
    )


def _pre(node) -> str:
    return (
        "{}_" + _group(_part(node, "sub"))
        + "^" + _group(_part(node, "sup"))
        + _group(_part(node, "e"))
    )


def _rad(node) -> str:
    hidden = _flag(node, f"{M}radPr/{M}degHide")
    degree = "" if hidden else _part(node, "deg").strip()
    root = r"\sqrt" + (f"[{degree}]" if degree else "")
    return root + _group(_part(node, "e"))


def _nary(node) -> str:
    symbol = _val(node, f"{M}naryPr/{M}chr", "∫")
    text = _NARY.get(symbol, symbol)
    lower = "" if _flag(node, f"{M}naryPr/{M}subHide") else _part(node, "sub")
    upper = "" if _flag(node, f"{M}naryPr/{M}supHide") else _part(node, "sup")
    if lower:
        text += "_" + _group(lower)
    if upper:
        text += "^" + _group(upper)
    body = _part(node, "e")
    return f"{text} {body}" if body.strip() else text


def _delim(node) -> str:
    begin = _val(node, f"{M}dPr/{M}begChr", "(")
    end = _val(node, f"{M}dPr/{M}endChr", ")")
    separator = _val(node, f"{M}dPr/{M}sepChr", "|")
    items = [_children(e) for e in node.findall(M + "e")]
    return begin + separator.join(items) + end


def _func(node) -> str:
    function = _format_func(_part(node, "fName"))
    body = _part(node, "e")
    if function and body.strip():
        return f"{function} {body}"
    return function or body


def _lim_low(node) -> str:
    return _format_func(_part(node, "e")) + "_" + _group(_part(node, "lim"))


def _lim_upp(node) -> str:
    raw = _part(node, "e")
    base = _format_func(raw) if raw.strip() in _FUNCTIONS else _group(raw)
    return base + "^" + _group(_part(node, "lim"))


def _acc(node) -> str:
    accent = _val(node, f"{M}accPr/{M}chr", "\u0302")
    return _ACCENT.get(accent, r"\hat") + _group(_part(node, "e"))


def _bar(node) -> str:
    cmd = r"\underline" if _val(node, f"{M}barPr/{M}pos", "top") == "bot" else r"\overline"
    return cmd + _group(_part(node, "e"))


def _eq_arr(node) -> str:
    return r" \\ ".join(_children(e) for e in node.findall(M + "e"))


def _matrix(node) -> str:
    rows = [
        " & ".join(_children(e) for e in row.findall(M + "e"))
        for row in node.findall(M + "mr")
    ]
    return r"\begin{matrix}" + r" \\ ".join(rows) + r"\end{matrix}"


_HANDLERS: dict[str, Callable[[Any], str]] = {
    "f": _fraction,
    "sSup": _sup,
    "sSub": _sub,
    "sSubSup": _sub_sup,
    "sPre": _pre,
    "rad": _rad,
    "nary": _nary,
    "d": _delim,
    "func": _func,
    "limLow": _lim_low,
    "limUpp": _lim_upp,
    "acc": _acc,
    "bar": _bar,
    "eqArr": _eq_arr,
    "m": _matrix,
}


def _convert(node) -> str:
    tag = node.tag
    if not isinstance(tag, str):  # comments and processing instructions
        return ""
    if tag in (M + "t", W + "t"):
        return node.text or ""
    if not tag.startswith(M):
        return ""  # run properties, bookmarks, Word-side markup
    name = tag[len(M):]
    if name.endswith("Pr"):
        return ""  # m:rPr, m:fPr, m:naryPr ... carry formatting, not content
    handler = _HANDLERS.get(name)
    # Unlisted containers (m:r, m:e, m:box, m:borderBox, m:groupChr, m:phant, ...) pass through.
    return handler(node) if handler is not None else _children(node)

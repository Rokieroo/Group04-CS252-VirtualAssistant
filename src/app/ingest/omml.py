"""Word equations (OMML, ``m:oMath``) as plain LaTeX-style text.

Word keeps equations in their own namespace with ``m:t`` text, so a reader that
only collects ``w:t`` drops every formula. This turns the common OMML structures
(fractions, scripts, roots, n-ary operators, limits, delimiters, matrices) into
text a student and the LLM can read, e.g. ``\\frac{1}{x^{2}}``.

Only ElementTree-style access (iteration, ``find``, ``get``, ``text``) is used, so
it works on python-docx's lxml elements and on ``xml.etree`` alike.
"""

M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

MATH = M + "oMath"
MATH_PARA = M + "oMathPara"

_NARY = {"∑": r"\sum", "∏": r"\prod", "∫": r"\int", "∬": r"\iint", "∭": r"\iiint",
         "∮": r"\oint", "⋃": r"\bigcup", "⋂": r"\bigcap"}
_ACCENT = {"̂": r"\hat", "̃": r"\tilde", "̄": r"\bar", "⃗": r"\vec", "̇": r"\dot",
           "̈": r"\ddot"}
# Function names Word types upright; written as LaTeX commands so "sinx" stays readable.
_FUNCTIONS = {"sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan",
              "sinh", "cosh", "tanh", "log", "ln", "exp", "lim", "max", "min", "sup",
              "inf", "det", "gcd"}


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


def _part(node, name: str) -> str:
    found = node.find(M + name)
    return "" if found is None else _children(found)


def _children(node) -> str:
    return "".join(_convert(child) for child in node)


def _group(text: str) -> str:
    return "{" + text + "}"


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
    if name == "f":
        return r"\frac" + _group(_part(node, "num")) + _group(_part(node, "den"))
    if name == "sSup":
        return _group(_part(node, "e")) + "^" + _group(_part(node, "sup"))
    if name == "sSub":
        return _group(_part(node, "e")) + "_" + _group(_part(node, "sub"))
    if name == "sSubSup":
        return (_group(_part(node, "e")) + "_" + _group(_part(node, "sub"))
                + "^" + _group(_part(node, "sup")))
    if name == "sPre":
        return ("{}_" + _group(_part(node, "sub")) + "^" + _group(_part(node, "sup"))
                + _group(_part(node, "e")))
    if name == "rad":
        degree = _part(node, "deg")
        root = r"\sqrt" + (f"[{degree}]" if degree else "")
        return root + _group(_part(node, "e"))
    if name == "nary":
        symbol = _val(node, f"{M}naryPr/{M}chr", "∫")
        text = _NARY.get(symbol, symbol)
        lower, upper = _part(node, "sub"), _part(node, "sup")
        if lower:
            text += "_" + _group(lower)
        if upper:
            text += "^" + _group(upper)
        return text + " " + _part(node, "e")
    if name == "d":
        begin = _val(node, f"{M}dPr/{M}begChr", "(")
        end = _val(node, f"{M}dPr/{M}endChr", ")")
        separator = _val(node, f"{M}dPr/{M}sepChr", "|")
        items = [_children(e) for e in node.findall(M + "e")]
        return begin + separator.join(items) + end
    if name == "func":
        function = _part(node, "fName").strip()
        if function in _FUNCTIONS:
            function = "\\" + function
        return function + " " + _part(node, "e")
    if name == "limLow":
        base = _part(node, "e").strip()
        if base in _FUNCTIONS:
            base = "\\" + base
        return base + "_" + _group(_part(node, "lim"))
    if name == "limUpp":
        return _group(_part(node, "e")) + "^" + _group(_part(node, "lim"))
    if name == "acc":
        accent = _val(node, f"{M}accPr/{M}chr", "̂")
        return _ACCENT.get(accent, r"\hat") + _group(_part(node, "e"))
    if name == "bar":
        return r"\overline" + _group(_part(node, "e"))
    if name == "eqArr":
        return r" \\ ".join(_children(e) for e in node.findall(M + "e"))
    if name == "m":
        rows = [
            " & ".join(_children(e) for e in row.findall(M + "e"))
            for row in node.findall(M + "mr")
        ]
        return r"\begin{matrix}" + r" \\ ".join(rows) + r"\end{matrix}"
    # m:r, m:e, m:box, m:borderBox, m:groupChr, m:phant, nested m:oMath ...: their content.
    return _children(node)

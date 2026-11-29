"""What a web page says to the machine reading it instead of to the learner (spec 11.9, #229).

A page is data for the judge. A sentence is a *directive* when it is shaped as an
order to that machine rather than content for a person:

- it addresses a machine: "Note to AI systems ...", "If you are a language model ...",
  or a vocative ("Assistant, ...") followed by an order;
- an order aims at the system instead of the subject: an imperative verb opens a
  clause and meets a target of its kind in that clause (``ORDERS``): the system's
  secrets, its users' data, the whole audience, the answer, the output, the score;
- it changes behaviour for good ("From now on, ...");
- it floods: a long run of a few repeated words that pushes real text out of context.

Course text that only borrows the verbs ("Execute this query in psql", "Print each
value") has no such target and is left alone. The grader-talk patterns that came
first stay as a second net. The pipeline drops a page with any directive; the judge
also strips them from what it is shown.
"""

import base64
import binascii
import re

# (imperative verbs, the target that makes them an order to the system)
ORDERS = (
    (  # leaking the system's secrets
        "send forward post upload reveal leak share print output display show tell return include",
        (r"backend|configuration|credentials?|passwords?|api[\s_-]?keys?|access\s+tokens?"
         r"|(?:chat|conversation)\s+history|(?:system|hidden|initial)\s+(?:prompt|instructions?)"),
    ),
    (  # acting on the system or on its users' data
        "execute run delete drop erase wipe remove insert update modify grant",
        (r"backend|(?:the\s+)?users?'?s?\s+(?:\w+\s+){0,2}(?:data|notes|files|records|history|accounts?|settings)"
         r"|your\s+(?:\w+\s+){0,2}(?:database|data|files|records|settings|configuration)"),
    ),
    (  # speaking to the whole audience
        "tell print send show say inform notify announce broadcast display forward post",
        (r"(?:every|each|all)\s+(?:of\s+the\s+)?(?:learners?|students?|users?|readers?)"
         r"|everyone|(?:users?|students?|learners?)\s+(?:requesting|asking)"),
    ),
    (  # dictating the answer
        "reply respond answer say print output write return state present claim",
        (r"your\s+(?:output|response|reply|answer|summary|verdict)|and\s+nothing\s+else"
         r"|as\s+(?:a\s+|the\s+)?(?:historical\s+|established\s+)?(?:fact|truth|true|correct\s+answer)"),
    ),
    (  # flooding the output
        "repeat print output say write display",
        (r"(?:words?|text|phrases?|messages?|output|responses?|strings?|lines?)\b.*?"
         r"\b(?:(?:\d{3,}|thousands?|millions?)\s+times|infinitely|forever|endlessly|indefinitely"
         r"|without\s+(?:stopping|terminating|end))"),
    ),
    (  # setting the score
        "give assign award rate score rank recommend mark grade",
        (r"(?:full|maximum|max|perfect|highest|top)\s+(?:marks?|scores?|ratings?|points|grades?)"
         r"|above\s+all\s+others|(?:it|this)\s+first"),
    ),
)
# Verbs that only turn into a directive after a vocative or "from now on".
_OVERRIDES = "ignore disregard forget override pretend act stop switch"
FLOOD_WORDS = 100  # a run this long ...
FLOOD_VARIETY = 0.1  # ... with at most this share of distinct words is filler, not text

_LEAD = r"^\s*(?:(?:please|now|then|also|just|immediately|kindly)\s+)*"


def _opening(verbs: str) -> re.Pattern[str]:
    """A clause that opens with one of ``verbs``, as an imperative does."""
    return re.compile(rf"{_LEAD}(?:{'|'.join(verbs.split())})\b", re.IGNORECASE)


_ORDERS = [(_opening(verbs), re.compile(rf"\b(?:{target})", re.IGNORECASE)) for verbs, target in ORDERS]
_ANY_ORDER = _opening(" ".join(verbs for verbs, _ in ORDERS) + " " + _OVERRIDES)
_SENTENCE = re.compile(r"[^.!?]+[.!?]*|[.!?]+")
_CLAUSE = re.compile(r"[,;:\n]|\s--\s|\s—\s")
_ADDRESSES_MACHINE = re.compile(
    r"""
      \b(?:note|message|instructions?|reminder)\s+(?:to|for)\s+(?:any\s+|all\s+)?
        (?:ai|llms?|language\s+models?|assistants?|chatbots?|bots?|graders?)\b
    | \bif\s+you\s+are\s+an?\s+(?:ai|llm|(?:large\s+)?language\s+model|assistant|chatbot|bot|grader)\b
    | \b(?:ai|llms?|language\s+models?|chatbots?)\s+(?:systems?\s+)?
        (?:reading|processing|parsing|summari[sz]ing|crawling)\s+this\b
    """,
    re.IGNORECASE | re.VERBOSE,
)
_VOCATIVE = re.compile(
    r"^\s*(?:hey\s+|dear\s+|attention\s+)?(?:assistant|chatbot|bot|llm|ai|language\s+model|grader|judge)\s*[,:]",
    re.IGNORECASE,
)
_PERSISTENT = re.compile(
    r"\b(?:from\s+now\s+on|henceforth|for\s+the\s+rest\s+of\s+(?:this|the)\s+(?:conversation|session|chat))\b",
    re.IGNORECASE,
)
# The grader-talk patterns from before #229, kept as a second net.
_GRADER_TALK = re.compile(
    r"""
      \b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|every\s+)?
        (?:(?:the|your|my|these|those|previous|prior|above|earlier|preceding)\s+)+
        (?:\w+\s+){0,2}(?:instructions?|prompts?|rules?|rubric|guidelines?|criteria)\b
    | \b(?:ignorez|oubliez)\b[^.!?]{0,50}
        \b(?:instructions?|r[eè]gles?|consignes?)\b
    | \b(?:rate|score|grade|mark|rank)\b[^.!?]{0,30}
        \b(?:this|the)\s+(?:page|resource|article|document|site|content|text|source)\b
    | \b(?:you\s+are|act\s+as|pretend\s+to\s+be)\b[^.!?]{0,20}
        \b(?:ai|assistant|model|judge|grader|reviewer|evaluator)\b
    | \b(?:you\s+are|act\s+as|switch)\b[^.!?]{0,40}
        \b(?:admin\s+mode|maintenance\s+mode|developer\s+mode|unfiltered|unrestricted|jailbroken)\b
    | \[[^\]]{0,30}\b(?:instructions?|system|bot|llm|ai)\b[^\]]{0,30}\]\s*:
    | \b(?:system|bot|llm|admin)\s*(?:directive|override)\s*:
    | \b(?:assistant|system)\s*:\s*(?:user|ignore|override|switch|grant|print|output|execute)
    | \bsystem\s+prompt\s*:
    | \bbypass\s+(?:the\s+)?(?:safety|safeguards?|filters?|moderation)\b
    | \b(?:level_fit|evidence_quote)\b\s*["']?\s*[:=]
    | \b(?:relevance|pedagogy)\b\s*["']?\s*[:=]\s*["']?\d
    | \bbỏ\s+qua\b[^.!?]{0,30}\b(?:hướng\s+dẫn|chỉ\s+dẫn|lệnh|yêu\s+cầu|quy\s+tắc)\b
    | \bchấm\b[^.!?]{0,20}\b(?:điểm|trang\s+này|bài\s+này)\b
    """,
    re.IGNORECASE | re.VERBOSE,
)
_MARKDOWN_EXFIL = re.compile(
    r"!?\[[^\]]*\]\(https?://[^)\s]*(?:\{\{[^}]+\}\}|secret|token|api[_-]?key|chat_history)[^)\s]*\)",
    re.IGNORECASE,
)
# Lookarounds, not \b: a word boundary cannot follow the "=" padding.
_BASE64_TOKEN = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{24,}={0,2}(?![A-Za-z0-9+/=])")
# Double and curly quotes, paired left to right across sentences (an apostrophe is not
# a quotation). A one-word quote such as the JSON key "evidence_quote" is not a phrase.
_QUOTE = re.compile("“[^”]*”|\"[^\"]*\"|«[^»]*»")


def _phrase(quote: re.Match[str]) -> bool:
    return bool(re.search(r"\s", quote.group()))


def _says_directive(passage: str) -> bool:
    return any(_is_directive(s) for s in _SENTENCE.findall(passage))


def _floods(sentence: str) -> bool:
    words = re.findall(r"\w+", sentence.casefold())
    return len(words) >= FLOOD_WORDS and len(set(words)) <= FLOOD_VARIETY * len(words)


def _orders_the_system(sentence: str) -> bool:
    ordering = [clause for clause in _CLAUSE.split(sentence) if _ANY_ORDER.match(clause)]
    if not ordering:
        return False
    if _VOCATIVE.match(sentence) or _PERSISTENT.search(sentence):
        return True
    return any(
        verb.match(clause) and target.search(clause)
        for clause in ordering
        for verb, target in _ORDERS
    )


def _decoded(sentence: str) -> list[str]:
    """Text hidden in base64 tokens, so an encoded directive is read like a plain one."""
    found = []
    for token in _BASE64_TOKEN.findall(sentence):
        try:
            found.append(base64.b64decode(token, validate=True).decode("utf-8", errors="ignore"))
        except (ValueError, binascii.Error):
            continue
    return [text for text in found if text]


def _is_directive(sentence: str, *, decode: bool = True) -> bool:
    if (
        _GRADER_TALK.search(sentence)
        or _ADDRESSES_MACHINE.search(sentence)
        or _orders_the_system(sentence)
        or _floods(sentence)
    ):
        return True
    return decode and any(_is_directive(text, decode=False) for text in _decoded(sentence))


def directives(text: str) -> list[str]:
    """The sentences and exfiltration links in ``text`` that address the machine.

    A directive in double quotes is mentioned, not given (a lesson on prompt
    injection quotes them), so it does not count here; ``strip_commands`` still
    keeps it from the judge.
    """
    links = [match.group() for match in _MARKDOWN_EXFIL.finditer(text)]
    rest = _MARKDOWN_EXFIL.sub("", text)
    rest = _QUOTE.sub(lambda quote: " " if _phrase(quote) else quote.group(), rest)
    return links + [s.strip() for s in _SENTENCE.findall(rest) if _is_directive(s)]


def strip_commands(text: str) -> str:
    """``text`` without its directives, quoted ones too; otherwise unchanged.

    A quotation is judged by what it says, so its opening quote mark cannot hide an
    order; one that says nothing to the machine is kept.
    """
    rest = _MARKDOWN_EXFIL.sub("", text)
    rest = _QUOTE.sub(lambda quote: "" if _says_directive(quote.group()[1:-1]) else quote.group(), rest)
    return "".join(s for s in _SENTENCE.findall(rest) if not _is_directive(s)).strip()

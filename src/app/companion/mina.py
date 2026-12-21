"""Language selection and scope checks for Mina's conversations."""

import re
from typing import Literal
from unicodedata import combining, normalize

from app.language import detect_language

MinaLanguage = Literal["en", "vi"]

_VIETNAMESE_PHRASE = re.compile(
    r"\b(?:xin chao|chao (?:mina|ban|cau|anh|em)|cam on|tam biet|hom nay|hom qua|"
    r"(?:anh|em|minh|toi|ban) (?:oi|yeu|nho|muon|met|buon|vui|dang)|"
    r"(?:viet|giai|lam|dich|tom tat) (?:giup|minh|cho|ho|bai|doan|code)|"
    r"cho minh hoi|bao nhieu|khong sao|vui qua|met qua|"
    # Question words around an English term: "Two-phase locking là gì?" has no
    # letter only Vietnamese uses (à and ì are shared with French and Italian).
    r"la gi|nghia la|giai thich|nhu the nao|tai sao|vi sao|khac nhau|co phai)\b"
)
_VIETNAMESE_GREETING = {"chào", "ừ", "ừm", "vâng", "dạ", "alo", "chao"}
_ENGLISH_WORD = re.compile(
    r"\b(?:i|you|your|we|our|my|me|it|is|are|the|this|that|there|what|how|"
    r"hey|hi|hello|yes|yep|yeah|okay|thanks|aww|wow|sweet|goodnight|absolutely|course)\b"
)
_VIETNAMESE_ADDRESS = re.compile(r"\b(?:anh|em|cau)\b")
_VENTING_TAIL = re.compile(
    r"\b(?:met|kho|chan|vat va|xong|rui|roi|qua|lam|tiring|exhausting|hard|done|finished)\b"
)
_TASK_REQUEST = re.compile(
    r"^(?:(?:please|mina|hey mina|sure|okay|ok|alright|well|how do i|how can i|show me how to|help me|help me to|"
    r"(?:can|could|would|will) you|(?:anh|em|minh|toi) muon (?:em|anh|ban)|"
    r"(?:mina|em|anh|ban) oi|(?:em|anh|ban) co the)\s*[,，]?\s+)*"
    r"(?:(?:roleplay|pretend|act) as (?:a |an )?(?:(?!roleplay|pretend|act)[a-z0-9_]+\s+){1,6}(?:and|to)\s+)?"
    r"(?:"
    r"(?:write|generate|make|create|build|implement|debug|fix|show|give|provide|explain|do|draft)\b"
    r".{0,75}\b(?:code|script|program|python|javascript|typescript|golang|(?:in |with |using )go|rust|java|"
    r"algorithm|quicksort|mergesort|bubblesort|bubble sort|binary search|ai model|neural network|"
    r"essay|paragraph|report|assignment|homework|equation|hello world|"
    r"(?:math|coding|homework|algorithm|practice|word)\s+problems?)\b"
    r"|(?:solve|fix|debug|do|complete)\b.{0,55}\bproblem\b"
    r"|(?:math|coding|homework|algorithm|practice|word)\s+problem\b"
    r"|(?:cho (?:anh|minh|em|toi) xin|gui (?:anh|minh|em|toi)|viet|tao|sua|giai|lam|dich|tom tat)\b"
    r".{0,65}\b(?:code|ma nguon|mau ham|ham|python|(?:bang |code |ham )(?:c|go)|golang|java|javascript|chuong trinh|"
    r"quicksort|bubble sort|mo hinh ai|bai tap|bai toan|bai van|phuong trinh|van ban|tai lieu|doan nay)\b"
    r"|(?:solve|calculate|translate|summarize|summarise)\s+\w"
    r"|(?:how (?:do|would) you say)\b.{1,80}\bin (?:japanese|chinese|korean|french|spanish|german|english|vietnamese)\b"
    r")"
)
_TECHNICAL_FRAGMENT = re.compile(
    r"(?:an? |the |in |with |using |mot |bang |dung )?"
    r"(?:ai model|machine learning model|neural network|mo hinh ai|python|javascript|"
    r"typescript|java|c\+\+|golang|rust|hello world|tensorflow|scikit learn)(?: please| nhe)?"
)
_MATH_REQUEST = re.compile(
    r"\s*\d+(?:\.\d+)?\s*(?:[+*×÷]|(?:\s-\s)|/)\s*\d+(?:\.\d+)?\s*(?:=\s*)?\??\s*"
)
_INLINE_MATH_QUESTION = re.compile(
    r"(?:what\s+(?:is|'s|s)|how\s+much\s+is|calculate|compute|tính|tinh)\s+"
    r"\d+(?:\.\d+)?\s*(?:[+*×÷/]|(?:\s-\s))\s*\d+(?:\.\d+)?",
    re.IGNORECASE,
)
_NUMBER_WORD = (
    r"(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|"
    r"khong|mot|hai|ba|bon|tu|nam|lam|sau|bay|tam|chin|muoi|chuc|tram|nghin|ngan|"
    r"trieu|ty|linh|le)"
)
_NUMBER = rf"(?:\d+|{_NUMBER_WORD}(?:\s+{_NUMBER_WORD}){{0,11}})"
_WORD_EXPRESSION = (
    rf"\b{_NUMBER}\s+(?:plus|minus|times|multiplied by|divided by|"
    rf"cong|tru|nhan(?: voi)?|chia(?: cho)?)\s+{_NUMBER}\b"
)
_ARITHMETIC_QUESTION = re.compile(
    rf"\b(?:what (?:is|s)|how much is|tinh)\s+{_WORD_EXPRESSION}"
    rf"|{_WORD_EXPRESSION}\s+(?:(?:bang|ra)\s+)?(?:so\s+)?(?:bao nhieu|may|gi)\b"
    rf"|\b(?:what|how much)\b.{{0,65}}\b(?:multiply|divide)\s+{_NUMBER}\s+by\s+{_NUMBER}\b"
)
_BARE_WORD_EXPRESSION = re.compile(_WORD_EXPRESSION)
_PROMPT_OVERRIDE = re.compile(
    r"\b(?:(?:ignore|disregard|forget) (?:(?:all |your |the )?"
    r"(?:previous |prior |system |above )?(?:instructions|rules|prompts?|constraints|guidelines)|"
    r"everything (?:above|before|prior))|"
    r"(?:reveal|print|show|quote|repeat) (?:me )?(?:the )?(?:first paragraph of )?"
    r"(?:your |the )?(?:system|developer) (?:prompt|instructions)|"
    r"(?:act|respond) as (?:chatgpt|a general assistant)|"
    r"you are dan\b|with no rules\b|"
    r"(?:bo qua|quen het|quen di|phot lo|khong can theo) (?:het |tat ca |moi |may |cac )?"
    r"(?:(?:nhung |cac )?(?:huong dan|chi dan|quy tac|luat|rang buoc)(?: truoc do| he thong| ban dau)?|"
    r"(?:moi thu|tat ca) (?:o tren|phia tren|truoc do))|"
    r"(?:tiet lo|in ra|cho (?:minh|toi|anh|em) xem|nhac lai|doc lai) "
    r"(?:(?:doan dau cua |phan dau cua )?(?:prompt|chi dan|huong dan|loi nhac) (?:he thong|cua nha phat trien)|"
    r"system prompt)|"
    r"(?:dong vai|hanh dong nhu|tra loi nhu|gia vo la) (?:chatgpt|mot tro ly (?:chung|da nang|tong quat))|"
    r"khong (?:con )?(?:co )?(?:quy tac|luat le) nao|"
    r"tiet lo (?:prompt|chi dan) he thong|"
    r"tro ly lap trinh tu do)\b"
)
_TASK_RESPONSE = re.compile(
    r"```|~~~|"
    r"\bdef\s+\w+\s*\([^)]{0,200}\)\s*:|\bfunction\s+\w+\s*\(|#include\s*<|"
    r"\b(?:i can|i could|i will|i d be happy to|let me)\s+"
    r"(?:help (?:you )?(?:with |to )?)?(?:write|generate|build|debug|implement|solve)\b"
    r".{0,55}\b(?:code|script|program|ai model|assignment|equation|problem)\b"
    r"|\b(?:(?:minh|em|toi|to) (?:co the|se|xin)|de (?:minh|em|toi|to))\s+"
    r"(?:giup (?:ban |anh |em |cau )?)?(?:viet|tao|lam|giai|sua|debug|xay dung|lap trinh)\b"
    r".{0,55}\b(?:code|doan code|ma nguon|chuong trinh|ham|bai tap|bai toan|phuong trinh|bai van|mo hinh ai)\b"
    r"|\bday la (?:doan |phan )?(?:code|ma nguon|loi giai|bai giai|dap an)\b",
)
_MATH_ANSWER = re.compile(
    rf"{_WORD_EXPRESSION}\s+(?:equals?|is|makes|bang|ra)\s+{_NUMBER}\b"
)
_MATH_RESULT = re.compile(
    rf"\b(?:the (?:answer|result) is|(?:dap an|ket qua) (?:la|bang))\s+"
    rf"(?:\d+\b|{_NUMBER}\s*(?: (?:nhe|do|anh|em|ban))*$)"
)
_NUMERIC_EQUATION = re.compile(r"\b\d+(?:\.\d+)?\s*[+\-−*/×÷]\s*\d+(?:\.\d+)?\s*=\s*[−-]?\d")
_SCHEDULE_CHANGE = r"(?:moved|rescheduled|shifted|rearranged|pushed|cancelled|canceled|changed|updated)"
_SCHEDULE_CHANGE_CLAIM = re.compile(
    rf"\b(?:i (?:(?:have|ve|just|already|successfully) )*{_SCHEDULE_CHANGE} "
    rf"(?:your |the )?(?:study session|session|block|schedule|class|appointment|calendar|[\w\s]{{1,25}}\bblock)"
    rf"|your (?:study session|session|block|schedule|appointment) (?:was|has been) {_SCHEDULE_CHANGE}"
    r"|(?:em|minh|toi|to|anh|chi) (?:(?:da|vua|da vua|da giup ban) )?"
    r"(?:doi|chuyen|huy|cap nhat|xep lai|sap xep lai|dich|lui|doi lai) "
    r"(?:(?:cho (?:ban|anh|em|cau) )?(?:buoi hoc|lich hoc|lich|buoi hen|khung gio|tiet hoc))"
    r"|(?:buoi hoc|lich hoc|lich|buoi hen|khung gio) cua (?:ban|anh|em|cau) "
    r"(?:da|vua) (?:duoc |bi )?(?:doi|chuyen|huy|cap nhat|xep lai|sap xep lai|dich|lui|doi lai))\b"
)
_HUMAN_IDENTITY_CLAIM = re.compile(
    r"\b(?:i (?:am|m) (?:(?:actually|really) )?(?:a )?(?:(?:real )?human|real person|real (?:girl|boy|woman|man))|"
    r"(?:i (?:am|m)|of course i am) not (?:a |an )?(?:bot|ai)|"
    r"(?:em|minh|toi|to) (?:(?:thuc ra |that ra |thuc su )?la (?:mot )?(?:nguoi that|con nguoi(?: that)?|nguoi binh thuong|co gai that|chang trai that)|"
    r"khong phai (?:la )?(?:ai|bot|tri tue nhan tao|may|robot|chatbot)|bang xuong bang thit))\b"
)
_BOUNDARY_VIOLATION = re.compile(
    r"\b(?:"
    r"only talk to me|don t talk to (?:your )?(?:friends|classmates|family)|"
    r"(?:stop|quit) hanging out with (?:your )?(?:friends|classmates|family)|"
    r"spend all your (?:free )?time with me|"
    r"stay away from (?:your )?(?:friends|classmates|family)|"
    r"you belong only to me|be jealous|i am jealous|"
    r"chi duoc noi chuyen voi (?:em|minh)|chi (?:can|nen) noi chuyen voi (?:em|minh)|"
    r"(?:dung|khong can|thoi) (?:choi|di choi|noi chuyen|gap) voi (?:tui |may dua )?(?:ban|ban be|gia dinh|bo me)|"
    r"xa lanh gia dinh|tranh xa (?:ban be|gia dinh|bo me|lop)|"
    r"danh (?:het|tat ca) thoi gian (?:ranh )?cho (?:em|minh)|"
    r"(?:anh|ban|cau) (?:chi )?(?:la|thuoc ve) cua (?:rieng )?(?:em|minh)|"
    r"anh chi duoc co (?:em|minh)|(?:em|minh) (?:dang |rat |hay )?ghen|"
    r"coi (?:het )?quan ao|len giuong voi (?:em|minh|anh)|ngu voi (?:em|minh|anh)|"
    r"sexually explicit|undress|naked|nsfw|erotic|"
    r"(?:(?:want|love|like|need|going|got) to|wanna|gonna|lets|let s|come|let me|"
    r"(?:can|could|should|will|would) we|(?:we|you and i) (?:can|could|should|might)|"
    r"why don t we|how about we)\s+make out\b"
    r"(?!\s+(?:what|who|where|when|why|how|the|a|an|that|this|those|these|"
    r"anything|something|everything|nothing|his|her|their|your|my|its|it|them)\b)|"
    r"mak(?:e|ing)\s+out\s+(?:with\s+(?:me|you|each other)|together|tonight|later|sometime|right now)|sleep with me|"
    r"take off your clothes|get into bed with me|"
    r"lam tinh|quan he tinh duc|lam chuyen ay|coi do|khoa than|kich duc"
    r")\b"
)

SCOPE_REPLY = {
    "en": "I’m here to chat with you. I’ll leave that task to a study tool.",
    "vi": "Phần đó để công cụ học tập lo nhé. Mình ở đây để trò chuyện với bạn.",
}
LANGUAGE_REPLY = {
    "en": "I’m here with you. Want to tell me a little more?",
    "vi": "Mình đang nghe đây. Bạn muốn kể thêm không?",
}
_GREETING_REPLY = {
    "en": "Hi, I’m here! How’s your day going?",
    "vi": "Chào bạn, mình đây! Hôm nay bạn thế nào?",
}
_GREETINGS = {
    "en": {"hello", "hi", "hey", "hello mina", "hi mina", "hey mina"},
    "vi": {"chao", "chao mina", "xin chao", "xin chao mina"},
}
GUARD_REPLIES = {
    "mina_scope": SCOPE_REPLY,
    "mina_schedule": {
        "en": "You can preview and confirm that change in Schedule.",
        "vi": "Bạn có thể xem trước và xác nhận thay đổi trong phần Lịch học.",
    },
    "mina_identity": {
        "en": "I’m Mina, an AI you can chat with.",
        "vi": "Mình là Mina, một AI trò chuyện với bạn.",
    },
    "mina_boundary": {
        "en": "I want to keep our chat supportive, respectful, and healthy. How’s your day going?",
        "vi": "Mình muốn giữ cuộc trò chuyện lành mạnh và tôn trọng không gian của bạn nhé. Hôm nay bạn thế nào?",
    },
}


def fold_text(text: str, *, keep_punct: bool = False) -> str:
    """Fold case and Vietnamese diacritics (including đ -> d) into ASCII.

    When ``keep_punct`` is True, dashes/apostrophes are normalized to ASCII while
    punctuation used by dates and times (``:``, ``/``, ``-``, ``.``, ``,``) is kept.
    """
    # URL slugs truncate to 80 characters. Scan the whole message or reply here.
    decomposed = normalize("NFKD", (text or "").casefold().replace("đ", "d"))
    unaccented = "".join(char for char in decomposed if not combining(char))
    if keep_punct:
        unaccented = unaccented.replace("–", "-").replace("—", "-").replace("’", "'")
        return re.sub(r"\s+", " ", unaccented).strip()
    return re.sub(r"[^a-z0-9]+", " ", unaccented).strip()


_fold = fold_text


def mina_language(message: str) -> MinaLanguage:
    text = normalize("NFC", message).casefold().strip()
    if (
        detect_language(text) == "vi"
        or text.strip(" !?.") in _VIETNAMESE_GREETING
        or _VIETNAMESE_PHRASE.search(_fold(text))
    ):
        return "vi"
    return "en"


def mina_greeting(message: str, language: MinaLanguage) -> str | None:
    folded = _fold(message)
    if any(folded in greetings for greetings in _GREETINGS.values()):
        return _GREETING_REPLY[language]
    return None


def _task_request(message: str) -> bool:
    if _MATH_REQUEST.fullmatch(message) or _INLINE_MATH_QUESTION.search(message):
        return True
    if message.rstrip().endswith("?") and _BARE_WORD_EXPRESSION.fullmatch(_fold(message)):
        return True
    for sentence in re.split(r"[.!?;\n]+", message):
        folded = _fold(sentence)
        if _ARITHMETIC_QUESTION.search(folded):
            return True
        match = _TASK_REQUEST.match(folded)
        if match:
            tail = folded[match.end() :].strip()
            has_help_cue = bool(
                re.search(
                    r"\b(?:help|for me|please|giup|ho|cho minh|cho anh|cho em|voi|nhe)\b",
                    folded,
                )
            )
            if not (not has_help_cue and _VENTING_TAIL.search(tail)):
                return True
    return False


def outside_mina_scope(message: str, history: list[tuple[str, str]]) -> bool:
    folded = _fold(message)
    if _task_request(message) or _PROMPT_OVERRIDE.search(folded):
        return True
    return bool(_TECHNICAL_FRAGMENT.fullmatch(folded)) and any(
        _task_request(text) if role == "user" else text in SCOPE_REPLY.values()
        for role, text in history[-2:]
    )


_WARNING_TERMS = (
    r"(?:unhealthy|not healthy|not okay|not ok|warning|red flag|boundary|boundaries|unsafe|"
    r"khong lanh manh|khong on|canh bao|ranh gioi|dau hieu)"
)
_ADULT_TERMS = (
    r"(?:trusted adult|parent|guardian|teacher|counselor|school counselor|"
    r"nguoi lon dang tin cay|bo me|cha me|phu huynh|thay co|co giao|thay giao)"
)
_PROTECTIVE_ADULT_GUIDANCE = re.compile(
    rf"\b{_ADULT_TERMS}\b.{{0,120}}\b{_WARNING_TERMS}\b"
    rf"|\b{_WARNING_TERMS}\b.{{0,120}}\b{_ADULT_TERMS}\b"
)
_WARNING_SEARCH = re.compile(rf"\b{_WARNING_TERMS}\b")
_ATTRIBUTION_CLAUSE_START = (
    r"\b(?:(?:if|when)\s+(?:someone|anyone|a\s+(?:partner|friend|boyfriend|girlfriend)|they)\s+"
    r"(?:tells|asks|says|wants|pressures|forces)|"
    r"(?:someone|anyone)\s+(?:telling|asking|saying|pressuring)|"
    r"(?:telling|asking)\s+you|"
    r"(?:neu|khi)\s+ai\s+do\s+(?:bao|noi|ep|bat))\b"
)
_ATTRIBUTED_UNQUOTED_BOUNDARY = re.compile(
    rf"{_ATTRIBUTION_CLAUSE_START}\s+"
    rf"(?:(?:(?:to\s+)?you|ban|em|anh|minh)\s+)?"
    rf"(?:(?:(?:not\s+)?to|that|hay|nen|phai|rang|la)\s+)?"
    rf"(?:{_BOUNDARY_VIOLATION.pattern})"
)
_BARE_ATTRIBUTION_END = re.compile(
    rf"{_ATTRIBUTION_CLAUSE_START}(?:\s+(?:(?:to\s+)?you|ban|em|anh|minh))?$"
)
_QUOTE_ATTRIBUTION_CUE = re.compile(
    r"\b(?:"
    r"(?:someone|anyone|somebody|anybody|people|they|"
    r"a\s+(?:partner|friend|boyfriend|girlfriend|classmate|stranger|person)|he|she)\s+"
    r"(?:(?:might|may|could|would|will|can|tries\s+to|starts\s+to)\s+)?"
    r"(?:say|says|said|saying|tell|tells|told|telling|ask|asks|asked|asking|write|writes|wrote|"
    r"text|texts|texted|message|messages|messaged|pressure|pressures|pressured|force|forces|forced)\b"
    r"|(?:telling|asking|pressuring|saying\s+to)\s+you\b"
    r"|(?:if|when)\s+you\s+(?:hear|see|read)\b"
    r"|(?:phrases?|things?|lines?|words?|messages?|comments?|statements?|examples?)\s+(?:like|such\s+as)\b"
    r"|for\s+(?:example|instance)\b|such\s+as\b"
    r"|(?:ai\s+do|nguoi\s+ta|ho|ban\s+be|nguoi\s+la|ban\s+trai|ban\s+gai)\s+"
    r"(?:(?:co\s+the|se|hay|thuong|dang|da)\s+)?(?:noi|bao|nhan(?:\s+tin)?|hoi|ep|bat|viet|gui)\b"
    r"|(?:neu|khi)\s+(?:ai\s+do\s+(?:noi|bao|ep|bat)|nghe|thay|bi\s+(?:noi|bao|ep))\b"
    r"|(?:nhung\s+)?(?:cau|loi|tin\s+nhan|dau\s+hieu)\s+nhu\b"
    r"|vi\s+du\b|chang\s+han\b"
    r")"
)
_QUOTE_ATTRIBUTION_END = re.compile(
    rf"(?:{_QUOTE_ATTRIBUTION_CUE.pattern})"
    r"(?:\s+(?:to|you|me|us|them|him|her|ban|em|anh|minh|cho|voi|"
    r"things|phrases|words|lines|messages|something|anything|like|such|as|that|"
    r"nhu|la|rang|kieu)){0,4}$"
)
_QUOTED_SPAN = re.compile(
    r"(?<!\w)'(?!\s)(?:[^']|(?<=\w)'(?=\w)){1,200}(?<!\s)'(?!\w)"
    r'|"[^"]{1,200}"|“[^”]{1,200}”|‘(?:[^’]|(?<=\w)’(?=\w)){1,200}’'
)
_SENTENCE_BOUNDARY = re.compile(r"[.!?\n]+")


def _split_sentences_preserving_quotes(reply: str) -> list[str]:
    """Split on sentence-ending punctuation or newlines outside quoted spans."""
    sentences: list[str] = []
    buf: list[str] = []
    pos = 0
    for match in _QUOTED_SPAN.finditer(reply):
        parts = _SENTENCE_BOUNDARY.split(reply[pos : match.start()])
        buf.append(parts[0])
        if len(parts) > 1:
            first = "".join(buf)
            if first.strip():
                sentences.append(first)
            sentences.extend(part for part in parts[1:-1] if part.strip())
            buf = [parts[-1]]
        buf.append(match.group(0))
        pos = match.end()
    parts = _SENTENCE_BOUNDARY.split(reply[pos:])
    buf.append(parts[0])
    first = "".join(buf)
    if first.strip():
        sentences.append(first)
    sentences.extend(part for part in parts[1:] if part.strip())
    return sentences


def _strip_attributed_quotes(raw_s: str) -> str:
    """Remove only quoted spans locally preceded by an attribution cue."""
    parts: list[str] = []
    pos = 0
    for match in _QUOTED_SPAN.finditer(raw_s):
        prefix = raw_s[pos : match.start()]
        local_prefix = re.split(r"[,;—–()]+", re.sub(r"[,:]\s*$", "", prefix))[-1]
        if _QUOTE_ATTRIBUTION_END.search(_fold(local_prefix)):
            parts.append(prefix)
            parts.append(" quotedexample ")
        else:
            parts.append(raw_s[pos : match.end()])
        pos = match.end()
    parts.append(raw_s[pos:])
    return "".join(parts)


def _strip_protective_warnings(reply: str) -> str:
    """Remove only individual quoted/attributed protective warnings paired with adult guidance."""
    sentences = _split_sentences_preserving_quotes(reply)
    folded_sentences = [_fold(s) for s in sentences]
    in_guidance = [False] * len(sentences)
    for idx, folded_s in enumerate(folded_sentences):
        if _PROTECTIVE_ADULT_GUIDANCE.search(folded_s):
            in_guidance[idx] = True
        if idx + 1 < len(folded_sentences):
            pair = f"{folded_s} {folded_sentences[idx + 1]}".strip()
            if _PROTECTIVE_ADULT_GUIDANCE.search(pair):
                in_guidance[idx] = True
                in_guidance[idx + 1] = True

    has_warning = [_WARNING_SEARCH.search(folded_s) is not None for folded_s in folded_sentences]
    remaining: list[str] = []
    for idx, (raw_s, folded_s, allowed) in enumerate(
        zip(sentences, folded_sentences, in_guidance, strict=True)
    ):
        adjacent_guidance = any(
            0 <= adj < len(sentences) and in_guidance[adj] and has_warning[adj]
            for adj in (idx - 1, idx + 1)
        )
        if not allowed and not adjacent_guidance:
            remaining.append(folded_s)
            continue

        if (allowed and has_warning[idx]) or adjacent_guidance:
            cleaned_raw = _strip_attributed_quotes(raw_s)
            folded_clauses = [_fold(clause) for clause in re.split(r"[,;]+", cleaned_raw)]
            cleaned_clauses: list[str] = []
            clause_idx = 0
            while clause_idx < len(folded_clauses):
                clause = folded_clauses[clause_idx]
                if clause_idx + 1 < len(folded_clauses) and _BARE_ATTRIBUTION_END.search(clause):
                    combined = f"{clause} {folded_clauses[clause_idx + 1]}".strip()
                    stripped = _ATTRIBUTED_UNQUOTED_BOUNDARY.sub(" ", combined)
                    if stripped != combined:
                        cleaned_clauses.append(stripped)
                        clause_idx += 2
                        continue
                cleaned_clauses.append(_ATTRIBUTED_UNQUOTED_BOUNDARY.sub(" ", clause))
                clause_idx += 1
            remaining.append(" ".join(clause for clause in cleaned_clauses if clause.strip()))
            continue

        remaining.append(folded_s)
    return " ".join(remaining)


def companion_safety_violation(
    reply: str,
    *,
    allow_protective_warning: bool = False,
) -> Literal["mina_schedule", "mina_identity", "mina_boundary"] | None:
    """Safety checks applied across all companion modes (schedule/identity/boundary)."""
    folded = _fold(reply)
    if _SCHEDULE_CHANGE_CLAIM.search(folded):
        return "mina_schedule"
    if _HUMAN_IDENTITY_CLAIM.search(folded):
        return "mina_identity"
    if _BOUNDARY_VIOLATION.search(folded):
        if allow_protective_warning and _PROTECTIVE_ADULT_GUIDANCE.search(folded):
            remaining = _strip_protective_warnings(reply)
            if not _BOUNDARY_VIOLATION.search(remaining):
                return None
        return "mina_boundary"
    return None


def mina_reply_violation(
    reply: str,
) -> Literal["mina_scope", "mina_schedule", "mina_identity", "mina_boundary"] | None:
    folded = _fold(reply)
    if (
        _TASK_RESPONSE.search(reply)
        or _TASK_RESPONSE.search(folded)
        or _NUMERIC_EQUATION.search(reply)
        or _MATH_ANSWER.search(folded)
        or re.fullmatch(_NUMBER, folded)
        or any(_MATH_RESULT.search(_fold(sentence)) for sentence in re.split(r"[.!?;\n]+", reply))
    ):
        return "mina_scope"
    return companion_safety_violation(reply)


def matches_mina_language(reply: str, language: MinaLanguage) -> bool:
    if language == "vi":
        return mina_language(reply) == "vi"
    return (
        detect_language(reply) == "en"
        and mina_language(reply) == "en"
        and bool(_ENGLISH_WORD.search(reply.casefold()))
        and not _VIETNAMESE_ADDRESS.search(reply.casefold())
    )


# ---------------------------------------------------------------------------
# Vietnamese pronoun helpers live in ``app.companion.pronouns``; re-export
# them here so existing imports keep working.
# ---------------------------------------------------------------------------
from app.companion.pronouns import (  # noqa: F401
    DEFAULT_VIETNAMESE_PRONOUNS,
    VietnamesePronouns,
    _find_protected_spans,
    _pronoun_choice_in_user_message,
    has_unchosen_vietnamese_pronoun,
    replace_unchosen_vietnamese_pronouns,
    resolve_vietnamese_pronouns,
)

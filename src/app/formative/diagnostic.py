"""Grounded diagnostic assessment and goal-to-program blueprint engine (#330).

Lives under ``app.formative`` (ADR 004 Option B): every diagnostic question—whether
selected from the curated CS/THPT source passages or generated via LLM—must carry
a verifiable verbatim ``quote`` and ``source_page`` from source passages.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from app.formative.generator import (
    SourcePassage,
    verify_grounded_question,
)
from app.llm import (
    LLMClient,
    RetryableError,
    can_invoke_llm,
    classify_llm_error,
    is_live_client,
)

DIAGNOSTIC_SYSTEM_PROMPT = (
    "You prepare onboarding diagnostic multiple-choice items strictly grounded in the numbered "
    "source passages provided. Every item MUST cite exact source_page and copy a verbatim "
    "substring quote from that passage without inventing facts outside the text."
)

_DIAGNOSTIC_SCHEMA = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "course_code": {"type": "string"},
                    "topic": {"type": "string"},
                    "area": {"type": "string"},
                    "prompt": {"type": "string"},
                    "choices": {"type": "array", "items": {"type": "string"}},
                    "correct_index": {"type": "integer"},
                    "source_ref": {"type": "string"},
                    "source_page": {"type": "integer"},
                    "quote": {"type": "string"},
                    "explanation": {"type": "string"},
                },
                "required": [
                    "course_code",
                    "topic",
                    "prompt",
                    "choices",
                    "correct_index",
                    "source_ref",
                    "source_page",
                    "quote",
                ],
            },
        }
    },
    "required": ["questions"],
}


@dataclass(frozen=True)
class DiagnosticBankItem:
    id: str
    track: str  # "it_cs" | "k12_vn"
    level_hint: str  # "basic" | "intermediate" | "advanced"
    course_code: str
    topic: str
    area: str
    source_ref: str
    source_page: int
    passage_text: str
    prompt: str
    choices: tuple[str, ...]
    correct_index: int
    quote: str
    explanation: str


_IT_CS_DIAGNOSTIC_BANK: tuple[DiagnosticBankItem, ...] = (
    DiagnosticBankItem(
        id="dq_cs_1",
        track="it_cs",
        level_hint="basic",
        course_code="CS161",
        topic="Loops & Recursion",
        area="Programming Basics",
        source_ref="CLRS §2.3 · Introduction to Algorithms",
        source_page=27,
        passage_text=(
            "Binary search halves the remaining sorted subarray on each comparison, "
            "taking Theta(log n) worst-case comparisons for n elements."
        ),
        prompt="What is the worst-case time complexity of binary search on a sorted array of n elements?",
        choices=("O(1)", "Theta(log n)", "O(n)", "O(n log n)"),
        correct_index=1,
        quote="Binary search halves the remaining sorted subarray on each comparison, taking Theta(log n) worst-case comparisons",
        explanation="Each step discards half the search space, yielding logarithmic comparisons.",
    ),
    DiagnosticBankItem(
        id="dq_cs_2",
        track="it_cs",
        level_hint="basic",
        course_code="CS162",
        topic="Propositional Logic & Proofs",
        area="Discrete Logic",
        source_ref="Rosen · Discrete Mathematics §1.1",
        source_page=12,
        passage_text=(
            "The conditional statement p -> q is logically equivalent to its contrapositive "
            "not q -> not p, and is false only when p is true and q is false."
        ),
        prompt="Which statement is always logically equivalent to the implication p -> q?",
        choices=("q -> p", "not p -> not q", "not q -> not p", "p and not q"),
        correct_index=2,
        quote="The conditional statement p -> q is logically equivalent to its contrapositive not q -> not p",
        explanation="Contraposition preserves truth value for all truth assignments of p and q.",
    ),
    DiagnosticBankItem(
        id="dq_cs_3",
        track="it_cs",
        level_hint="intermediate",
        course_code="CS163",
        topic="Hash Tables & Chaining",
        area="Data Structures",
        source_ref="CLRS §11.2 · Hash Tables",
        source_page=259,
        passage_text=(
            "In a hash table in which collisions are resolved by chaining, an unsuccessful search "
            "takes expected time Theta(1 + alpha), where alpha = n / m is the load factor."
        ),
        prompt="Under chaining with load factor alpha = n / m, what is the expected unsuccessful search time?",
        choices=("O(1) regardless of alpha", "Theta(1 + alpha)", "Theta(log n)", "Theta(n)"),
        correct_index=1,
        quote="an unsuccessful search takes expected time Theta(1 + alpha)",
        explanation="Computing the bucket hash is O(1) and scanning one chain inspects alpha keys on average.",
    ),
    DiagnosticBankItem(
        id="dq_cs_4",
        track="it_cs",
        level_hint="intermediate",
        course_code="CS163",
        topic="Graph Search (BFS & DFS)",
        area="Data Structures",
        source_ref="CLRS §22.2 · Breadth-First Search",
        source_page=595,
        passage_text=(
            "Breadth-first search discovers vertices in nondecreasing order of unweighted shortest-path "
            "distance from the source vertex using a first-in, first-out queue in O(V + E) time."
        ),
        prompt="Why does BFS find shortest paths in an unweighted graph before deeper vertices?",
        choices=(
            "It always follows the maximum-weight outgoing edge first",
            "It visits vertices in nondecreasing order of distance using a FIFO queue",
            "It runs Floyd-Warshall inside each connected component",
            "It relies on recursion depth rather than edge count",
        ),
        correct_index=1,
        quote="Breadth-first search discovers vertices in nondecreasing order of unweighted shortest-path distance from the source vertex using a first-in, first-out queue",
        explanation="FIFO expansion explores all distance-k neighbors before distance-(k+1) vertices.",
    ),
    DiagnosticBankItem(
        id="dq_cs_5",
        track="it_cs",
        level_hint="advanced",
        course_code="CS163",
        topic="Dynamic Programming & Memoization",
        area="Algorithms",
        source_ref="CLRS §15.3 · Elements of Dynamic Programming",
        source_page=379,
        passage_text=(
            "Dynamic programming applies when a problem exhibits optimal substructure and overlapping "
            "subproblems that can be solved once and stored in a table."
        ),
        prompt="Which two properties signal that dynamic programming is applicable?",
        choices=(
            "Greedy choice only and disconnected subtrees",
            "Optimal substructure and overlapping subproblems",
            "Exponential branching without shared state",
            "Bipartite matching and randomized rounding",
        ),
        correct_index=1,
        quote="optimal substructure and overlapping subproblems that can be solved once and stored in a table",
        explanation="Storing answers to repeated subproblems avoids exponential recomputation.",
    ),
    DiagnosticBankItem(
        id="dq_cs_6",
        track="it_cs",
        level_hint="advanced",
        course_code="CS201",
        topic="Relational Indexing & B-Trees",
        area="Databases & Systems",
        source_ref="Silberschatz · Database System Concepts §14.3",
        source_page=632,
        passage_text=(
            "A database transaction must preserve Atomicity, Consistency, Isolation, and Durability "
            "(ACID) even when concurrent updates or crashes occur."
        ),
        prompt="In relational database transactions, what does the 'I' in ACID guarantee?",
        choices=(
            "Indexes automatically rebuild after every SELECT",
            "Concurrent transactions execute without exposing inconsistent intermediate state",
            "Integer keys never overflow on disk pages",
            "Inputs are cached in memory permanently without WAL",
        ),
        correct_index=1,
        quote="Atomicity, Consistency, Isolation, and Durability (ACID) even when concurrent updates or crashes occur",
        explanation="Isolation prevents concurrent transactions from corrupting each other's view of data.",
    ),
)

_K12_VN_DIAGNOSTIC_BANK: tuple[DiagnosticBankItem, ...] = (
    DiagnosticBankItem(
        id="dq_vn_1",
        track="k12_vn",
        level_hint="basic",
        course_code="TOAN10",
        topic="Hàm số bậc hai",
        area="Đại số & Hàm số",
        source_ref="SGK Toán 10 KNTT · Hàm số bậc hai",
        source_page=42,
        passage_text=(
            "Đồ thị hàm số bậc hai y = ax^2 + bx + c (a khác 0) là một đường parabol có đỉnh I "
            "với hoành độ x_I = -b / (2a) và trục đối xứng là đường thẳng x = -b / (2a)."
        ),
        prompt="Trục đối xứng của parabol y = ax^2 + bx + c (a != 0) là đường thẳng nào?",
        choices=("x = -b / a", "x = -b / (2a)", "x = b / (2a)", "y = -Delta / (4a)"),
        correct_index=1,
        quote="trục đối xứng là đường thẳng x = -b / (2a)",
        explanation="Parabol luôn nhận đường thẳng đứng đi qua hoành độ đỉnh x = -b/(2a) làm trục đối xứng.",
    ),
    DiagnosticBankItem(
        id="dq_vn_2",
        track="k12_vn",
        level_hint="basic",
        course_code="TOAN11",
        topic="Cấp số cộng & Cấp số nhân",
        area="Đại số & Hàm số",
        source_ref="SGK Toán 11 KNTT · Dãy số",
        source_page=51,
        passage_text=(
            "Trong một cấp số cộng có số hạng đầu u_1 và công sai d, số hạng tổng quát được xác định "
            "bởi công thức u_n = u_1 + (n - 1)d với mọi n >= 1."
        ),
        prompt="Công thức số hạng tổng quát của cấp số cộng (u_n) với số hạng đầu u_1 và công sai d là gì?",
        choices=("u_n = u_1 * d^(n-1)", "u_n = u_1 + n*d", "u_n = u_1 + (n - 1)d", "u_n = (u_1 + d)/2"),
        correct_index=2,
        quote="u_n = u_1 + (n - 1)d với mọi n >= 1",
        explanation="Mỗi số hạng kế tiếp cộng thêm một lần công sai d nên có (n - 1) bước từ u_1.",
    ),
    DiagnosticBankItem(
        id="dq_vn_3",
        track="k12_vn",
        level_hint="intermediate",
        course_code="TOAN12",
        topic="Ứng dụng đạo hàm khảo sát hàm số",
        area="Giải tích & Đạo hàm",
        source_ref="SGK Toán 12 KNTT · Tính đơn điệu của hàm số",
        source_page=8,
        passage_text=(
            "Nếu hàm số y = f(x) có đạo hàm trên khoảng K và f'(x) > 0 với mọi x thuộc K "
            "thì hàm số đồng biến trên khoảng K."
        ),
        prompt="Điều kiện đủ để hàm số y = f(x) đồng biến trên khoảng K là gì?",
        choices=("f'(x) < 0 trên K", "f'(x) > 0 với mọi x thuộc K", "f(x) > 0 trên K", "f''(x) = 0 tại một điểm"),
        correct_index=1,
        quote="f'(x) > 0 với mọi x thuộc K thì hàm số đồng biến trên khoảng K",
        explanation="Đạo hàm dương trên khoảng K cho thấy giá trị hàm số tăng khi x tăng.",
    ),
    DiagnosticBankItem(
        id="dq_vn_4",
        track="k12_vn",
        level_hint="intermediate",
        course_code="TOAN12",
        topic="Nguyên hàm & Tích phân",
        area="Giải tích & Đạo hàm",
        source_ref="SGK Toán 12 KNTT · Nguyên hàm & Tích phân",
        source_page=16,
        passage_text=(
            "Nếu F(x) là một nguyên hàm của f(x) liên tục trên đoạn [a; b] thì tích phân xác định "
            "từ a đến b của f(x)dx bằng F(b) - F(a)."
        ),
        prompt="Theo công thức Newton-Leibniz, tích phân của f(x)dx trên đoạn [a; b] bằng gì (với F'(x) = f(x))?",
        choices=("F(a) - F(b)", "F(b) - F(a)", "F'(b) - F'(a)", "(F(a) + F(b)) / 2"),
        correct_index=1,
        quote="tích phân xác định từ a đến b của f(x)dx bằng F(b) - F(a)",
        explanation="Công thức Newton-Leibniz lấy hiệu giá trị nguyên hàm tại cận trên trừ cận dưới.",
    ),
    DiagnosticBankItem(
        id="dq_vn_5",
        track="k12_vn",
        level_hint="advanced",
        course_code="TOAN12",
        topic="Hình học giải tích Oxyz",
        area="Hình học & Tọa độ",
        source_ref="SGK Toán 12 KNTT · Phương trình mặt phẳng Oxyz",
        source_page=64,
        passage_text=(
            "Mặt phẳng có phương trình tổng quát Ax + By + Cz + D = 0 (A^2 + B^2 + C^2 > 0) "
            "nhận vectơ n = (A; B; C) làm một vectơ pháp tuyến."
        ),
        prompt="Một vectơ pháp tuyến của mặt phẳng Ax + By + Cz + D = 0 là vectơ nào?",
        choices=("(D; B; C)", "(A; B; C)", "(-B; A; 0)", "(1; 1; 1)"),
        correct_index=1,
        quote="nhận vectơ n = (A; B; C) làm một vectơ pháp tuyến",
        explanation="Ba hệ số của x, y, z trong phương trình tổng quát chính là tọa độ vectơ pháp tuyến.",
    ),
    DiagnosticBankItem(
        id="dq_vn_6",
        track="k12_vn",
        level_hint="advanced",
        course_code="TIN11",
        topic="Tìm kiếm nhị phân & Độ phức tạp",
        area="Tư duy Thuật toán",
        source_ref="SGK Tin học 11 KNTT · Thuật toán tìm kiếm",
        source_page=78,
        passage_text=(
            "Thuật toán tìm kiếm nhị phân chỉ áp dụng được khi dãy đã được sắp xếp có thứ tự "
            "và mỗi bước thu hẹp khoảng tìm kiếm đi một nửa."
        ),
        prompt="Điều kiện tiên quyết để áp dụng tìm kiếm nhị phân trên một mảng phần tử là gì?",
        choices=(
            "Mảng phải có độ dài là số chẵn",
            "Dãy phần tử phải được sắp xếp theo thứ tự",
            "Mọi phần tử trong mảng phải dương",
            "Phải lưu mảng dưới dạng danh sách liên kết",
        ),
        correct_index=1,
        quote="Thuật toán tìm kiếm nhị phân chỉ áp dụng được khi dãy đã được sắp xếp có thứ tự",
        explanation="So sánh phần tử giữa để bỏ một nửa mảng chỉ đúng khi mảng đã sắp xếp.",
    ),
)


def _bank_for_track(track: str) -> tuple[DiagnosticBankItem, ...]:
    return _K12_VN_DIAGNOSTIC_BANK if track == "k12_vn" else _IT_CS_DIAGNOSTIC_BANK


def _item_to_dict(item: DiagnosticBankItem, *, idx_override: str | None = None) -> dict:
    return {
        "id": idx_override or item.id,
        "course_code": item.course_code,
        "topic": item.topic,
        "area": item.area,
        "prompt": item.prompt,
        "choices": list(item.choices),
        "correct_index": item.correct_index,
        "origin": "ai_formative",
        "source_id": f"catalog:{item.course_code.lower()}",
        "location": f"page {item.source_page}",
        "source_ref": item.source_ref,
        "source_page": item.source_page,
        "quote": item.quote,
        "explanation": item.explanation,
    }


def _select_bank_questions(
    track: str,
    goal_text: str,
    self_level: str,
    *,
    limit: int = 5,
) -> list[DiagnosticBankItem]:
    bank = list(_bank_for_track(track))
    goal_words = {
        tok
        for tok in (goal_text or "").casefold().split()
        if len(tok) >= 2
    }

    def _priority(item: DiagnosticBankItem) -> tuple[int, int, str]:
        level_score = 0 if item.level_hint == self_level else 1
        hay = f"{item.topic} {item.area} {item.course_code} {item.passage_text}".casefold()
        goal_hits = sum(1 for w in goal_words if w in hay)
        return (level_score, -goal_hits, item.id)

    ordered = sorted(bank, key=_priority)
    # Ensure breadth across areas first, then append remaining highest-priority items
    picked: list[DiagnosticBankItem] = []
    seen_areas: set[str] = set()
    for item in ordered:
        if item.area not in seen_areas:
            seen_areas.add(item.area)
            picked.append(item)
            if len(picked) >= limit:
                return picked
    for item in ordered:
        if item not in picked:
            picked.append(item)
            if len(picked) >= limit:
                break
    return picked


def generate_diagnostic_questions(
    track: str,
    goal_text: str,
    self_level: str,
    *,
    llm: LLMClient | None = None,
    count: int = 4,
) -> tuple[list[dict], str, str | None]:
    """Build grounded onboarding diagnostic questions (LLM-augmented + verified fallback)."""
    norm_track = "k12_vn" if track == "k12_vn" else "it_cs"
    selected_bank = _select_bank_questions(norm_track, goal_text, self_level, limit=max(count, 4))
    bank_by_page = {
        (item.course_code.upper(), item.source_page): item for item in selected_bank
    }

    if not can_invoke_llm(llm):
        return [_item_to_dict(item) for item in selected_bank[:count]], "offline", "not_configured"

    live = is_live_client(llm)
    passages_block = "\n".join(
        f"[course={item.course_code} | area={item.area} | ref={item.source_ref} | page={item.source_page}] "
        f"{item.passage_text}"
        for item in selected_bank
    )
    user_prompt = (
        f"Track: {norm_track}\nSelf-assessed level: {self_level}\nGoal: {goal_text}\n"
        f"Prepare {count} multiple-choice items citing source_page and verbatim quote from these passages:\n{passages_block}"
    )

    try:
        res = llm.complete(
            user_prompt,
            system=DIAGNOSTIC_SYSTEM_PROMPT,
            json_schema=_DIAGNOSTIC_SCHEMA,
            max_tokens=1536,
            temperature=0.0,
        )
        payload = json.loads(res.text)
        raw_items = payload.get("questions") if isinstance(payload, dict) else []
        verified: list[dict] = []
        if isinstance(raw_items, list):
            for idx, raw in enumerate(raw_items, start=1):
                if not isinstance(raw, dict):
                    continue
                code = str(raw.get("course_code") or "").strip().upper()
                page = raw.get("source_page")
                matched = bank_by_page.get((code, int(page))) if isinstance(page, int) else None
                if matched is None:
                    matched = next(
                        (
                            item
                            for item in selected_bank
                            if item.course_code.upper() == code or item.source_page == page
                        ),
                        selected_bank[0],
                    )
                passage = SourcePassage(
                    source_id=f"catalog:{matched.course_code.lower()}",
                    source_ref=matched.source_ref,
                    source_page=matched.source_page,
                    text=matched.passage_text,
                )
                verified_q = verify_grounded_question(raw, [passage])
                if verified_q is None:
                    continue
                verified.append(
                    {
                        "id": f"dq_llm_{idx}",
                        "course_code": matched.course_code,
                        "topic": str(raw.get("topic") or matched.topic).strip() or matched.topic,
                        "area": str(raw.get("area") or matched.area).strip() or matched.area,
                        "prompt": verified_q.prompt,
                        "choices": list(verified_q.choices),
                        "correct_index": verified_q.correct_index,
                        "origin": "ai_formative",
                        "source_id": passage.source_id,
                        "location": f"page {verified_q.source_page}",
                        "source_ref": verified_q.source_ref,
                        "source_page": verified_q.source_page,
                        "quote": verified_q.quote,
                        "explanation": verified_q.explanation,
                    }
                )
        # Supplement with grounded deterministic items so diagnostic breadth never breaks.
        seen_topics = {q["topic"].casefold() for q in verified}
        for item in selected_bank:
            if len(verified) >= count:
                break
            if item.topic.casefold() in seen_topics:
                continue
            seen_topics.add(item.topic.casefold())
            verified.append(_item_to_dict(item))
        provider = "llm" if live else "offline"
        reason = None if live else "not_configured"
        return verified[:count], provider, reason
    except RetryableError as exc:
        reason = exc.reason
    except Exception as exc:  # noqa: BLE001
        reason = classify_llm_error(exc)
    return [_item_to_dict(item) for item in selected_bank[:count]], "offline", reason


def evaluate_diagnostic(
    questions: Sequence[dict],
    answers: Sequence[dict],
    self_level: str,
) -> dict:
    """Grade diagnostic answers without leaking hidden items and build skill_bands."""
    ans_by_id: dict[str, dict] = {
        str(a.get("question_id")): a for a in answers if a.get("question_id")
    }
    area_totals: dict[str, list[int]] = defaultdict(list)
    weak_topics: list[str] = []
    mastered_topics: list[str] = []
    total_correct = 0

    for q in questions:
        qid = str(q.get("id"))
        area = str(q.get("area") or q.get("course_code") or "General")
        topic = str(q.get("topic") or area)
        ans = ans_by_id.get(qid)
        is_unsure = bool(ans.get("unsure")) if ans else False
        selected = ans.get("selected_index") if ans else None
        is_correct = (
            not is_unsure
            and selected is not None
            and selected == q.get("correct_index")
        )
        area_totals[area].append(1 if is_correct else 0)
        if is_correct:
            total_correct += 1
            if topic not in mastered_topics:
                mastered_topics.append(topic)
        else:
            if topic not in weak_topics:
                weak_topics.append(topic)

    total = len(questions)
    score_pct = round((100.0 * total_correct / total), 1) if total else 0.0

    def _band_level(pct: float) -> str:
        if pct >= 80.0:
            return "advanced"
        if pct >= 50.0:
            return "intermediate"
        return "basic"

    assessed_level = _band_level(score_pct) if total else self_level
    skill_bands = []
    for area, results in area_totals.items():
        pct = round(100.0 * sum(results) / len(results), 1)
        skill_bands.append({"area": area, "level": _band_level(pct), "score_pct": pct})

    return {
        "score_pct": score_pct,
        "assessed_level": assessed_level,
        "weak_topics": weak_topics,
        "mastered_topics": mastered_topics,
        "skill_bands": skill_bands,
    }


def _topic_minutes(weekly_hours: int, topic_count: int, is_weak: bool) -> int:
    weekly_budget = max(120, min(1800, weekly_hours * 60))
    base = max(40, min(90, int(weekly_budget / max(topic_count, 2))))
    return min(120, base + 15) if is_weak else base


def build_goal_program_blueprint(
    track: str,
    goal_text: str,
    assessed_level: str,
    weekly_hours: int,
    weak_topics: Sequence[str],
    mastered_topics: Sequence[str],
) -> tuple[list[dict], list[dict]]:
    """Generate a personalized tiered multi-course curriculum aligned to goal & level."""
    goal_low = (goal_text or "").casefold()
    weak_low = {t.casefold() for t in weak_topics}
    mastered_low = {t.casefold() for t in mastered_topics}

    if track == "k12_vn":
        blueprint_courses = [
            {
                "code": "TOAN10",
                "title": "Toán 10 · Nền tảng Đại số & Hàm số",
                "credits": 3.0,
                "language": "vi",
                "description": "Củng cố mệnh đề, hàm số bậc hai và vectơ phục vụ mục tiêu học tập THPT.",
                "topics": [
                    ("Mệnh đề & Tập hợp", 1),
                    ("Hàm số bậc hai", 2),
                    ("Vectơ & Tích vô hướng", 3),
                ],
            },
            {
                "code": "TOAN11",
                "title": "Toán 11 · Dãy số, Lượng giác & Đạo hàm",
                "credits": 3.0,
                "language": "vi",
                "description": "Nối tiếp Đại số 10 sang giải tích sơ cấp, cấp số và đạo hàm.",
                "topics": [
                    ("Hàm số lượng giác", 1),
                    ("Cấp số cộng & Cấp số nhân", 2),
                    ("Giới hạn & Đạo hàm", 3),
                ],
            },
            {
                "code": "TOAN12",
                "title": "Toán 12 · Khảo sát hàm số, Tích phân & Oxyz",
                "credits": 4.0,
                "language": "vi",
                "description": "Chuyên đề trọng tâm ôn thi THPT Quốc gia: hàm số, nguyên hàm và Oxyz.",
                "topics": [
                    ("Ứng dụng đạo hàm khảo sát hàm số", 1),
                    ("Nguyên hàm & Tích phân", 2),
                    ("Hình học giải tích Oxyz", 3),
                ],
            },
        ]
        blueprint_edges = [
            ("TOAN10", "TOAN11", "Kiến thức Hàm số và Vectơ lớp 10 là nền tảng cho Toán 11."),
            ("TOAN11", "TOAN12", "Kiến thức Giới hạn và Đạo hàm lớp 11 là tiên quyết cho Toán 12."),
        ]
        if any(kw in goal_low for kw in ("tin", "lập trình", "code", "thuật toán", "algorithm", "cs")):
            blueprint_courses.append(
                {
                    "code": "TIN11",
                    "title": "Tin học THPT · Thuật toán & Cấu trúc dữ liệu cơ bản",
                    "credits": 3.0,
                    "language": "vi",
                    "description": "Phát triển tư duy thuật toán sắp xếp, tìm kiếm nhị phân và đồ thị THPT.",
                    "topics": [
                        ("Tìm kiếm nhị phân & Độ phức tạp", 1),
                        ("Đệ quy & Quy hoạch động cơ bản", 2),
                        ("Duyệt đồ thị BFS & DFS", 3),
                    ],
                }
            )
            blueprint_edges.append(
                ("TOAN10", "TIN11", "Tư duy logic mệnh đề Toán 10 hỗ trợ thiết kế thuật toán Tin 11.")
            )
    else:
        is_ai_track = any(
            kw in goal_low for kw in ("ai", "ml", "machine learning", "data", "học máy", "trí tuệ")
        )
        blueprint_courses = [
            {
                "code": "CS161",
                "title": "Introduction to Programming & Problem Solving",
                "credits": 4.0,
                "language": "en",
                "description": "Structured programming, recursion, complexity analysis, and testing.",
                "topics": [
                    ("Variables & Control Flow", 1),
                    ("Loops & Recursion", 2),
                    ("Sorting & Algorithm Complexity", 3),
                ],
            },
            {
                "code": "CS162",
                "title": "Discrete Mathematics & Logic",
                "credits": 3.0,
                "language": "en",
                "description": "Formal logic, proof methods, counting, and discrete graph models.",
                "topics": [
                    ("Propositional Logic & Proofs", 1),
                    ("Sets, Functions & Recurrences", 2),
                    ("Combinatorics & Graph Foundations", 3),
                ],
            },
            {
                "code": "CS163",
                "title": "Data Structures & Algorithms",
                "credits": 4.0,
                "language": "en",
                "description": "Core abstract data types, trees, hash tables, graphs, and dynamic programming.",
                "topics": [
                    ("Hash Tables & Chaining", 1),
                    ("Trees & Binary Search Trees", 2),
                    ("Graph Search (BFS & DFS)", 3),
                    ("Dynamic Programming & Memoization", 4),
                ],
            },
            (
                {
                    "code": "CS240",
                    "title": "Probability & Machine Learning Foundations",
                    "credits": 4.0,
                    "language": "en",
                    "description": "Statistical learning, linear models, regularization, and generalization.",
                    "topics": [
                        ("Probability Distributions & Bayes Rule", 1),
                        ("Linear Regression & Gradient Descent", 2),
                        ("Model Evaluation & Regularization", 3),
                    ],
                }
                if is_ai_track
                else {
                    "code": "CS201",
                    "title": "Databases & Backend Systems Engineering",
                    "credits": 4.0,
                    "language": "en",
                    "description": "Relational modeling, SQL query optimization, transactions, and API services.",
                    "topics": [
                        ("Relational Modeling & SQL Queries", 1),
                        ("Relational Indexing & B-Trees", 2),
                        ("Transactions, ACID & Concurrency", 3),
                    ],
                }
            ),
        ]
        spec_code = "CS240" if is_ai_track else "CS201"
        blueprint_edges = [
            ("CS161", "CS163", "Programming fundamentals prepare core data structures implementation."),
            ("CS162", "CS163", "Discrete logic and recurrences underpin correctness and Big-O proofs."),
            ("CS163", spec_code, "Algorithmic efficiency and data structures prepare advanced systems and AI courses."),
        ]

    # When assessed basic and weekly hours are tight, keep all courses in Tiered Map
    # while annotating per-topic durations and diagnostic mastery cleanly.
    courses_out: list[dict] = []
    for raw_course in blueprint_courses:
        raw_topics = raw_course["topics"]
        topics_out: list[dict] = []
        for t_title, week in raw_topics:
            t_low = t_title.casefold()
            is_weak = any(w in t_low or t_low in w for w in weak_low)
            is_mastered = (not is_weak) and any(
                m in t_low or t_low in m for m in mastered_low
            )
            topics_out.append(
                {
                    "title": t_title,
                    "week": week,
                    "duration_minutes": _topic_minutes(weekly_hours, len(raw_topics), is_weak),
                    "known_tested": is_mastered and assessed_level != "basic",
                }
            )
        courses_out.append(
            {
                "code": raw_course["code"],
                "title": raw_course["title"],
                "credits": raw_course["credits"],
                "language": raw_course["language"],
                "description": raw_course["description"],
                "topics": topics_out,
            }
        )

    edges_out = [
        {
            "parent_course_code": parent_code,
            "child_course_code": child_code,
            "origin": "curriculum_seed",
            "reason": reason,
        }
        for parent_code, child_code, reason in blueprint_edges
    ]
    return courses_out, edges_out


__all__ = [
    "DIAGNOSTIC_SYSTEM_PROMPT",
    "build_goal_program_blueprint",
    "evaluate_diagnostic",
    "generate_diagnostic_questions",
]

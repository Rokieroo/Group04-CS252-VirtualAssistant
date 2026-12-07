"""Pure self-study onboarding engine: goal -> self-level -> diagnostic -> tiered map (#330).

ADR 003: no FastAPI, SQLAlchemy, or assistant.backend imports.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from app.llm import (
    LLMClient,
    RetryableError,
    can_invoke_llm,
    classify_llm_error,
    is_live_client,
    warn_live_fallback,
)

TrackKind = Literal["it_cs", "k12_vn"]
ProficiencyLevel = Literal["basic", "intermediate", "advanced"]

ROOT = Path(__file__).resolve().parents[3]
DOMAINS_DIR = ROOT / "data" / "domains"

TIER_LABELS = {
    "it_cs": {1: "Foundation", 2: "Core", 3: "Advanced"},
    "k12_vn": {1: "Nền tảng (Lớp 11)", 2: "Trọng tâm (Lớp 11)", 3: "Chuyên sâu (Lớp 12)"},
}

COURSE_CODE_MAP = {
    "nmlt": "CS101",
    "ktlt": "CS102",
    "dsa": "CS163",
    "oop": "CS162",
    "db": "CS201",
    "os": "CS202",
    "m11_luong_giac": "TOAN11-LG",
    "m11_day_so": "TOAN11-DS",
    "m11_gioi_han": "TOAN11-GH",
    "m11_dao_ham": "TOAN11-DH",
    "m11_hinh_khong_gian": "TOAN11-HKG",
    "m11_xac_suat": "TOAN11-XS",
    "m12_khao_sat_ham_so": "TOAN12-KS",
    "m12_nguyen_ham_tich_phan": "TOAN12-TP",
    "m12_oxyz": "TOAN12-OXYZ",
}

GOAL_COURSE_MAP_SCHEMA = {
    "type": "object",
    "properties": {
        "course_ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["course_ids"],
}


@dataclass(frozen=True)
class DiagnosticQuestion:
    id: str
    course_id: str
    course_code: str
    topic: str
    tier: int
    prompt: str
    choices: tuple[str, ...]
    correct_index: int
    origin: Literal["catalog", "user_material", "ai_formative"]
    source_ref: str
    source_page: int
    quote: str
    explanation: str
    public_quote: str | None = None

    def _safe_public_quote(self) -> str:
        """Return a verified non-spoiling citation excerpt for learner-facing payloads."""
        if self.public_quote and self.public_quote.strip():
            return self.public_quote.strip()
        quote = self.quote.strip()
        if 0 <= self.correct_index < len(self.choices):
            answer = self.choices[self.correct_index].strip()
            if answer and answer.casefold() in quote.casefold():
                lower_q = quote.casefold()
                lower_a = answer.casefold()
                parts: list[str] = []
                idx = 0
                while True:
                    hit = lower_q.find(lower_a, idx)
                    if hit == -1:
                        parts.append(quote[idx:])
                        break
                    parts.append(quote[idx:hit])
                    parts.append("[...]")
                    idx = hit + len(lower_a)
                redacted = "".join(parts).strip()
                if redacted and redacted != "[...]":
                    return redacted
                return f"{self.topic} ({self.source_ref}, p. {self.source_page})."
        return quote or f"{self.topic} ({self.source_ref}, p. {self.source_page})."

    def public_dict(self) -> dict[str, Any]:
        """Anti-cheat payload: never leak correct_index, explanation, or spoiling quotes."""
        return {
            "id": self.id,
            "course_code": self.course_code,
            "topic": self.topic,
            "prompt": self.prompt,
            "choices": list(self.choices),
            "origin": self.origin,
            "source_id": self.source_ref,
            "location": f"p. {self.source_page}",
            "source_ref": self.source_ref,
            "source_page": self.source_page,
            "quote": self._safe_public_quote(),
        }


@dataclass(frozen=True)
class DiagnosticSession:
    diagnostic_id: str
    track: TrackKind
    goal_text: str
    self_level: ProficiencyLevel
    weekly_hours: float
    provider: Literal["llm", "offline"]
    fallback_reason: str | None
    framework: dict[str, Any]
    mapped_course_ids: tuple[str, ...]
    questions: tuple[DiagnosticQuestion, ...]


# Curated, verifiable catalog-cited diagnostic bank covering both IT/CS & THPT Math frameworks.
_DIAGNOSTIC_BANK: dict[str, tuple[DiagnosticQuestion, ...]] = {
    "it_cs": (
        DiagnosticQuestion(
            id="dq_nmlt_1",
            course_id="nmlt",
            course_code="CS101",
            topic="Rẽ nhánh và vòng lặp",
            tier=1,
            prompt="Trong một vòng lặp for lồng nhau với i chạy 0..n-1 và j chạy 0..n-1, số lần thực thi thân vòng lặp là bao nhiêu?",
            choices=("n", "2n", "n^2", "log n"),
            correct_index=2,
            origin="catalog",
            source_ref="Allen B. Downey, Think Python §7.3",
            source_page=65,
            quote="A loop inside another loop multiplies the inner iteration count by the outer iteration count.",
            public_quote="A loop inside another loop repeats an inner iteration block for each outer iteration.",
            explanation="Vòng lặp ngoài chạy n lần và mỗi lần chạy vòng lặp trong n lần nên tổng cộng n*n = n^2 lần.",
        ),
        DiagnosticQuestion(
            id="dq_nmlt_2",
            course_id="nmlt",
            course_code="CS101",
            topic="Mảng một chiều",
            tier=1,
            prompt="Truy cập một phần tử theo chỉ số i trong mảng một chiều liên tiếp có độ phức tạp thời gian là gì?",
            choices=("O(1)", "O(log n)", "O(n)", "O(n log n)"),
            correct_index=0,
            origin="catalog",
            source_ref="Brian Kernighan & Dennis Ritchie, The C Programming Language §5.3",
            source_page=98,
            quote="Array indexing computes base address plus offset in constant time independent of array length.",
            public_quote="Array indexing locates an element in contiguous storage by its index.",
            explanation="Địa chỉ phần tử thứ i được tính trực tiếp bằng phép cộng địa chỉ cơ sở nên mất O(1).",
        ),
        DiagnosticQuestion(
            id="dq_ktlt_1",
            course_id="ktlt",
            course_code="CS102",
            topic="Con trỏ và cấp phát động",
            tier=1,
            prompt="Điều gì xảy ra nếu bộ nhớ được cấp phát động bằng malloc/new không được giải phóng khi không còn tham chiếu?",
            choices=("Stack overflow ngay lập tức", "Rò rỉ bộ nhớ (memory leak)", "Tự động nén heap", "Tăng tốc độ CPU"),
            correct_index=1,
            origin="catalog",
            source_ref="Kernighan & Ritchie, The C Programming Language §8.7",
            source_page=185,
            quote="Dynamically allocated blocks remain reserved until explicitly returned via free, otherwise leaking memory.",
            public_quote="Dynamically allocated blocks are managed on the heap until explicitly freed.",
            explanation="Bộ nhớ heap không tự thu hồi trong C/C++ nếu không gọi free/delete, dẫn đến rò rỉ bộ nhớ.",
        ),
        DiagnosticQuestion(
            id="dq_ktlt_2",
            course_id="ktlt",
            course_code="CS102",
            topic="Đệ quy",
            tier=1,
            prompt="Thành phần bắt buộc để một hàm đệ quy dừng lại và không gây tràn ngăn xếp (stack overflow) là gì?",
            choices=("Biến toàn cục", "Trường hợp cơ sở (base case)", "Vòng lặp while", "Ép kiểu con trỏ"),
            correct_index=1,
            origin="catalog",
            source_ref="Eric S. Roberts, Thinking Recursively §2.1",
            source_page=24,
            quote="Every valid recursive function must contain at least one simple base case that returns without recursing.",
            public_quote="Every valid recursive function requires a non-recursive terminating branch.",
            explanation="Trường hợp cơ sở giúp chuỗi gọi đệ quy dừng lại khi bài toán đủ nhỏ.",
        ),
        DiagnosticQuestion(
            id="dq_dsa_1",
            course_id="dsa",
            course_code="CS163",
            topic="Phân tích độ phức tạp",
            tier=2,
            prompt="Độ phức tạp thời gian xấu nhất của tìm kiếm nhị phân (binary search) trên mảng đã sắp xếp kích thước n là bao nhiêu?",
            choices=("O(1)", "O(log n)", "O(n)", "O(n log n)"),
            correct_index=1,
            origin="catalog",
            source_ref="Cormen et al., Introduction to Algorithms (CLRS) §2.3",
            source_page=27,
            quote="Binary search halves the remaining subarray on each comparison, taking Theta(lg n) worst-case time.",
            public_quote="Binary search operates on a sorted subarray by comparing against a middle element.",
            explanation="Mỗi bước so sánh loại bỏ một nửa số phần tử còn lại nên tối đa khoảng log2(n) bước.",
        ),
        DiagnosticQuestion(
            id="dq_dsa_2",
            course_id="dsa",
            course_code="CS163",
            topic="Đồ thị: BFS, DFS, đường đi ngắn nhất",
            tier=2,
            prompt="Thuật toán nào dùng hàng đợi (FIFO) để duyệt đồ thị theo từng mức từ đỉnh nguồn và tìm đường đi ngắn nhất trên đồ thị không trọng số?",
            choices=("DFS", "BFS", "Kruskal", "Topological Sort"),
            correct_index=1,
            origin="catalog",
            source_ref="Cormen et al., Introduction to Algorithms (CLRS) §22.2",
            source_page=594,
            quote="Breadth-first search uses a FIFO queue to discover vertices layer by layer and yields shortest paths in unweighted graphs.",
            public_quote="Graph traversal from a source vertex using a queue in unweighted graphs.",
            explanation="BFS mở rộng các đỉnh theo khoảng cách cạnh tăng dần nhờ hàng đợi FIFO.",
        ),
        DiagnosticQuestion(
            id="dq_oop_1",
            course_id="oop",
            course_code="CS162",
            topic="Đa hình và lớp trừu tượng",
            tier=2,
            prompt="Cơ chế nào cho phép lời gọi cùng một phương thức trên tham chiếu lớp cơ sở thực thi hành vi riêng của từng lớp dẫn xuất tại runtime?",
            choices=("Overloading tĩnh", "Đa hình động (dynamic polymorphism)", "Friend function", "Macro tiền xử lý"),
            correct_index=1,
            origin="catalog",
            source_ref="Grady Booch, Object-Oriented Analysis and Design §3.2",
            source_page=108,
            quote="Dynamic polymorphism dispatches a virtual operation to the concrete subclass implementation at run time.",
            public_quote="Virtual operations dispatch to the concrete subclass implementation at run time.",
            explanation="Đa hình động thông qua ghi đè phương thức ảo quyết định hàm được gọi theo đối tượng thực tế.",
        ),
        DiagnosticQuestion(
            id="dq_db_1",
            course_id="db",
            course_code="CS201",
            topic="Phụ thuộc hàm và chuẩn hoá",
            tier=3,
            prompt="Mục tiêu chính của việc chuẩn hoá lược đồ quan hệ lên 3NF / BCNF là gì?",
            choices=(
                "Tăng dư thừa dữ liệu để đọc nhanh hơn",
                "Giảm dư thừa dữ liệu và tránh bất thường cập nhật (update anomalies)",
                "Loại bỏ hoàn toàn khoá ngoại",
                "Thay thế hoàn toàn B+ tree",
            ),
            correct_index=1,
            origin="catalog",
            source_ref="Silberschatz, Korth & Sudarshan, Database System Concepts §8.3",
            source_page=334,
            quote="Normalization decomposes relation schemas using functional dependencies to eliminate redundancy and update anomalies.",
            public_quote="Normalization decomposes relation schemas using functional dependencies...",
            explanation="Chuẩn hoá loại bỏ phụ thuộc bắc cầu và dư thừa để tránh lỗi khi chèn, sửa, xoá.",
        ),
        DiagnosticQuestion(
            id="dq_os_1",
            course_id="os",
            course_code="CS202",
            topic="Tiến trình và luồng",
            tier=3,
            prompt="Hai luồng (threads) trong cùng một tiến trình dùng chung tài nguyên nào sau đây?",
            choices=(
                "Thanh ghi CPU riêng",
                "Không gian địa chỉ bộ nhớ (heap, mã lệnh) và file descriptors",
                "Con trỏ ngăn xếp (stack pointer) giống hệt nhau",
                "Trạng thái lỗi cục bộ trên stack",
            ),
            correct_index=1,
            origin="catalog",
            source_ref="Silberschatz, Galvin & Gagne, Operating System Concepts §4.1",
            source_page=161,
            quote="Threads belonging to the same process share code, data, heap memory, and open files while keeping separate registers and stacks.",
            public_quote="Threads belonging to the same process manage both shared and per-thread resources.",
            explanation="Các thread cùng process chia sẻ code, heap, biến toàn cục và file đang mở nhưng có stack/register riêng.",
        ),
    ),
    "k12_vn": (
        DiagnosticQuestion(
            id="dq_m11_lg",
            course_id="m11_luong_giac",
            course_code="TOAN11-LG",
            topic="Hàm số lượng giác",
            tier=1,
            prompt="Tập giá trị của hàm số y = sin(x) trên tập số thực R là gì?",
            choices=("(-1; 1)", "[-1; 1]", "[0; 1]", "R"),
            correct_index=1,
            origin="catalog",
            source_ref="SGK Toán 11 Kết nối tri thức (Tập 1) · Bài 3",
            source_page=24,
            quote="Hàm số y = sin x có tập xác định là R và tập giá trị là đoạn [-1; 1].",
            public_quote="Hàm số y = sin x có tập xác định là R...",
            explanation="Giá trị sin x luôn nằm trong đoạn đóng [-1; 1] với mọi x thực.",
        ),
        DiagnosticQuestion(
            id="dq_m11_ds",
            course_id="m11_day_so",
            course_code="TOAN11-DS",
            topic="Cấp số cộng",
            tier=1,
            prompt="Cho cấp số cộng (u_n) với u_1 = 3 và công sai d = 4. Số hạng u_5 bằng bao nhiêu?",
            choices=("15", "19", "23", "12"),
            correct_index=1,
            origin="catalog",
            source_ref="SGK Toán 11 Kết nối tri thức (Tập 1) · Bài 6",
            source_page=49,
            quote="Số hạng tổng quát của cấp số cộng là u_n = u_1 + (n - 1)d.",
            public_quote="Số hạng tổng quát của cấp số cộng được xác định từ u_1 và công sai d.",
            explanation="u_5 = 3 + (5 - 1) * 4 = 19.",
        ),
        DiagnosticQuestion(
            id="dq_m11_gh",
            course_id="m11_gioi_han",
            course_code="TOAN11-GH",
            topic="Giới hạn của hàm số",
            tier=2,
            prompt="Giới hạn lim(x -> 0) (sin x)/x bằng giá trị nào?",
            choices=("0", "1", "Không tồn tại", "+∞"),
            correct_index=1,
            origin="catalog",
            source_ref="SGK Toán 11 Kết nối tri thức (Tập 1) · Bài 16",
            source_page=114,
            quote="Giới hạn cơ bản lim_{x->0} (sin x)/x = 1.",
            public_quote="Giới hạn cơ bản của biểu thức (sin x)/x khi x tiến tới 0.",
            explanation="Đây là giới hạn cơ bản quan trọng dùng để chứng minh đạo hàm hàm sin.",
        ),
        DiagnosticQuestion(
            id="dq_m11_dh",
            course_id="m11_dao_ham",
            course_code="TOAN11-DH",
            topic="Quy tắc tính đạo hàm",
            tier=2,
            prompt="Đạo hàm của hàm số f(x) = x^3 - 2x + 5 tại điểm x bất kỳ là gì?",
            choices=("3x^2 - 2", "3x^2 + 2", "x^2 - 2", "3x - 2"),
            correct_index=0,
            origin="catalog",
            source_ref="SGK Toán 11 Kết nối tri thức (Tập 2) · Bài 32",
            source_page=88,
            quote="Đạo hàm của hàm luỹ thừa (x^n)' = n x^{n-1} và đạo hàm của hằng số bằng 0.",
            public_quote="Quy tắc tính đạo hàm của hàm luỹ thừa và đạo hàm của hằng số.",
            explanation="(x^3)' = 3x^2, (-2x)' = -2, (5)' = 0.",
        ),
        DiagnosticQuestion(
            id="dq_m11_hkg",
            course_id="m11_hinh_khong_gian",
            course_code="TOAN11-HKG",
            topic="Quan hệ vuông góc",
            tier=2,
            prompt="Đường thẳng d vuông góc với mặt phẳng (P) khi nào?",
            choices=(
                "d vuông góc với 1 đường thẳng nằm trong (P)",
                "d vuông góc với hai đường thẳng cắt nhau nằm trong (P)",
                "d song song với một đường trong (P)",
                "d cắt (P) tại 2 điểm",
            ),
            correct_index=1,
            origin="catalog",
            source_ref="SGK Toán 11 Kết nối tri thức (Tập 2) · Bài 23",
            source_page=31,
            quote="Nếu đường thẳng d vuông góc với hai đường thẳng cắt nhau cùng thuộc mặt phẳng (P) thì d vuông góc với (P).",
            public_quote="Điều kiện để đường thẳng d vuông góc với mặt phẳng (P)...",
            explanation="Điều kiện đủ là vuông góc với hai đường thẳng cắt nhau thuộc mặt phẳng (P).",
        ),
        DiagnosticQuestion(
            id="dq_m11_xs",
            course_id="m11_xac_suat",
            course_code="TOAN11-XS",
            topic="Quy tắc cộng, nhân xác suất",
            tier=2,
            prompt="Với hai biến cố độc lập A và B, công thức nhân xác suất P(A ∩ B) bằng gì?",
            choices=("P(A) + P(B)", "P(A) · P(B)", "P(A) - P(B)", "P(A) / P(B)"),
            correct_index=1,
            origin="catalog",
            source_ref="SGK Toán 11 Kết nối tri thức (Tập 2) · Bài 29",
            source_page=69,
            quote="Hai biến cố A và B độc lập khi và chỉ khi P(AB) = P(A) · P(B).",
            public_quote="Hai biến cố A và B độc lập và công thức nhân xác suất.",
            explanation="Tính độc lập cho phép nhân trực tiếp xác suất hai biến cố.",
        ),
        DiagnosticQuestion(
            id="dq_m12_ks",
            course_id="m12_khao_sat_ham_so",
            course_code="TOAN12-KS",
            topic="Tính đơn điệu và cực trị",
            tier=3,
            prompt="Nếu hàm số y = f(x) có đạo hàm f'(x) > 0 với mọi x thuộc khoảng (a; b) thì hàm số đó như thế nào trên (a; b)?",
            choices=("Nghịch biến", "Đồng biến", "Không đổi", "Đạt cực đại tại mọi điểm"),
            correct_index=1,
            origin="catalog",
            source_ref="SGK Toán 12 Kết nối tri thức (Tập 1) · Bài 1",
            source_page=8,
            quote="Nếu f'(x) > 0 với mọi x thuộc khoảng K thì hàm số đồng biến trên khoảng K.",
            public_quote="Nếu f'(x) > 0 với mọi x thuộc khoảng K...",
            explanation="Đạo hàm dương trên khoảng mở K suy ra hàm số đồng biến trên K.",
        ),
        DiagnosticQuestion(
            id="dq_m12_tp",
            course_id="m12_nguyen_ham_tich_phan",
            course_code="TOAN12-TP",
            topic="Nguyên hàm",
            tier=3,
            prompt="Một nguyên hàm của hàm số f(x) = e^x + 2x là hàm nào sau đây?",
            choices=("e^x + x^2", "e^x + 2", "x·e^x + x^2", "e^x + 2x^2"),
            correct_index=0,
            origin="catalog",
            source_ref="SGK Toán 12 Kết nối tri thức (Tập 2) · Bài 11",
            source_page=7,
            quote="Nguyên hàm của e^x là e^x + C và nguyên hàm của 2x là x^2 + C.",
            public_quote="Nguyên hàm của các hàm số cơ bản e^x và hàm luỹ thừa.",
            explanation="Đạo hàm của e^x + x^2 bằng e^x + 2x.",
        ),
        DiagnosticQuestion(
            id="dq_m12_oxyz",
            course_id="m12_oxyz",
            course_code="TOAN12-OXYZ",
            topic="Phương trình mặt phẳng",
            tier=3,
            prompt="Trong không gian Oxyz, vectơ pháp tuyến của mặt phẳng 2x - 3y + z - 5 = 0 là gì?",
            choices=("(2; -3; 1)", "(2; 3; -5)", "(-3; 1; -5)", "(2; -3; -5)"),
            correct_index=0,
            origin="catalog",
            source_ref="SGK Toán 12 Kết nối tri thức (Tập 2) · Bài 14",
            source_page=34,
            quote="Mặt phẳng Ax + By + Cz + D = 0 có một vectơ pháp tuyến là n = (A; B; C).",
            public_quote="Mặt phẳng Ax + By + Cz + D = 0 và vectơ pháp tuyến của mặt phẳng.",
            explanation="Các hệ số của x, y, z lần lượt là 2, -3, 1.",
        ),
    ),
}


def load_domain_framework(track: TrackKind) -> dict[str, Any]:
    """Load the curriculum framework JSON from data/domains/."""
    path = DOMAINS_DIR / f"{track}.json"
    if not path.is_file():
        raise ValueError(f"unknown_domain_track:{track}")
    return json.loads(path.read_text(encoding="utf-8"))


def _expand_with_prereqs(
    seed_ids: set[str], edges: list[dict[str, Any]], all_ids: list[str]
) -> list[str]:
    parents_by_child: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        parents_by_child[edge["to"]].append(edge["from"])
    selected = set(seed_ids)
    queue = list(seed_ids)
    while queue:
        cur = queue.pop()
        for parent in parents_by_child.get(cur, ()):
            if parent not in selected:
                selected.add(parent)
                queue.append(parent)
    return [cid for cid in all_ids if cid in selected]


def _map_goal_to_courses_with_explicit(
    track: TrackKind,
    goal_text: str,
    self_level: ProficiencyLevel,
    llm: LLMClient | None = None,
) -> tuple[list[str], list[str], Literal["llm", "offline"], str | None]:
    """Map learner's free-text goal onto domain courses, returning topological + explicit IDs."""
    framework = load_domain_framework(track)
    nodes = framework["nodes"]
    edges = framework["edges"]
    all_ids = [n["id"] for n in nodes]
    valid_ids = set(all_ids)

    if can_invoke_llm(llm):
        assert llm is not None
        catalog_summary = [
            {
                "id": n["id"],
                "name": n["name"],
                "tier": n["tier"],
                "topics": n.get("topics", []),
            }
            for n in nodes
        ]
        prompt = (
            f"Map this learner goal to relevant course IDs from the {track} framework.\n"
            f"Goal: {goal_text}\n"
            f"Self-reported level: {self_level}\n"
            f"Courses JSON:\n{json.dumps(catalog_summary, ensure_ascii=False)}\n"
            "Return JSON with `course_ids` containing 2 to 6 matching course IDs."
        )
        try:
            res = llm.complete(
                prompt,
                system="You map study goals onto curriculum course IDs. Return JSON matching the schema.",
                json_schema=GOAL_COURSE_MAP_SCHEMA,
                max_tokens=256,
                temperature=0.1,
            )
            parsed = json.loads(res.text)
            picked = list(
                dict.fromkeys(
                    cid
                    for cid in (parsed.get("course_ids") if isinstance(parsed, dict) else [])
                    if isinstance(cid, str) and cid in valid_ids
                )
            )
            if picked:
                return _expand_with_prereqs(set(picked), edges, all_ids), picked, "llm", None
            fallback_reason = "invalid_llm_output"
        except (RetryableError, RuntimeError, ValueError, TypeError, json.JSONDecodeError, OSError) as exc:
            fallback_reason = classify_llm_error(exc)
            if is_live_client(llm):
                warn_live_fallback("onboarding_goal_map", fallback_reason, error=str(exc))
    else:
        fallback_reason = "not_configured"

    # Deterministic keyword + tier fallback
    goal_lower = (goal_text or "").casefold()
    matched: set[str] = set()
    keyword_aliases = {
        "nmlt": ("program", "lập trình", "cơ bản", "nmlt", "beginner", "fundamental"),
        "ktlt": ("pointer", "con trỏ", "recursion", "đệ quy", "ktlt", "c++", "fundamental"),
        "dsa": ("algorithm", "data structure", "dsa", "cấu trúc dữ liệu", "thuật toán", "graph", "backend", "coding interview"),
        "oop": ("oop", "object", "hướng đối tượng", "class", "backend", "software"),
        "db": ("database", "sql", "db", "backend", "cơ sở dữ liệu", "system"),
        "os": ("operating", "os", "hệ điều hành", "thread", "concurrency", "backend", "system"),
        "m11_luong_giac": ("lượng giác", "sin", "cos", "toán 11", "thpt"),
        "m11_day_so": ("dãy số", "cấp số", "toán 11", "thpt"),
        "m11_gioi_han": ("giới hạn", "liên tục", "lim", "toán 11", "giải tích", "thpt"),
        "m11_dao_ham": ("đạo hàm", "vi phân", "khảo sát", "tích phân", "toán", "thpt"),
        "m11_hinh_khong_gian": ("hình không gian", "vuông góc", "song song", "oxyz", "hình học", "thpt"),
        "m11_xac_suat": ("xác suất", "tổ hợp", "toán 11", "thpt"),
        "m12_khao_sat_ham_so": ("khảo sát", "cực trị", "đơn điệu", "toán 12", "ôn thi", "thpt"),
        "m12_nguyen_ham_tich_phan": ("nguyên hàm", "tích phân", "toán 12", "ôn thi", "thpt"),
        "m12_oxyz": ("oxyz", "mặt phẳng", "toạ độ", "toán 12", "ôn thi", "thpt"),
    }
    alias_freq: dict[str, int] = defaultdict(int)
    for node in nodes:
        for kw in keyword_aliases.get(node["id"], ()):
            alias_freq[kw] += 1

    # Score direct matches by keyword specificity so explicit goal targets outrank broad track aliases.
    node_scores: dict[str, float] = {}
    for node in nodes:
        cid = node["id"]
        matched_aliases = [kw for kw in keyword_aliases.get(cid, ()) if kw in goal_lower]
        matched_name_tokens = [
            tok for tok in node["name"].casefold().split() if len(tok) > 3 and tok in goal_lower
        ]
        if matched_aliases or matched_name_tokens:
            matched.add(cid)
            score = sum(1.0 / alias_freq[kw] for kw in matched_aliases) + 0.5 * len(matched_name_tokens)
            if any(tok in goal_lower for tok in cid.casefold().split("_") if len(tok) > 2):
                score += 1.0
            node_scores[cid] = score

    if len(matched) < 2:
        if track == "it_cs":
            matched.update(
                all_ids[:4] if self_level == "basic" else all_ids
            )
        else:
            matched.update(
                all_ids[:6] if self_level == "basic" else all_ids
            )

    order_index = {cid: idx for idx, cid in enumerate(all_ids)}
    explicit_ids = sorted(
        matched,
        key=lambda cid: (-node_scores.get(cid, 0.0), order_index[cid]),
    )
    expanded = _expand_with_prereqs(matched, edges, all_ids)
    return expanded, explicit_ids, "offline", fallback_reason


def map_goal_to_courses(
    track: TrackKind,
    goal_text: str,
    self_level: ProficiencyLevel,
    llm: LLMClient | None = None,
) -> tuple[list[str], Literal["llm", "offline"], str | None]:
    """Map learner's free-text goal onto domain framework course IDs (+ prerequisites)."""
    expanded, _, provider, fallback_reason = _map_goal_to_courses_with_explicit(
        track, goal_text, self_level, llm=llm
    )
    return expanded, provider, fallback_reason


def start_diagnostic_session(
    *,
    track: TrackKind,
    goal_text: str,
    self_level: ProficiencyLevel,
    weekly_hours: float = 6.0,
    target_deadline: str | None = None,
    llm: LLMClient | None = None,
) -> DiagnosticSession:
    """Create a 5-8 question cited diagnostic test calibrated to goal and self_level."""
    framework = load_domain_framework(track)
    mapped_ids, explicit_ids, provider, fallback_reason = _map_goal_to_courses_with_explicit(
        track, goal_text, self_level, llm=llm
    )
    mapped_set = set(mapped_ids)
    bank = _DIAGNOSTIC_BANK[track]
    candidates = [q for q in bank if q.course_id in mapped_set]

    # Calibrate ordering by self_level while covering every mapped course first
    def _priority(q: DiagnosticQuestion) -> tuple[int, int, str]:
        if self_level == "basic":
            tier_rank = q.tier
        elif self_level == "advanced":
            tier_rank = -q.tier
        else:
            tier_rank = abs(q.tier - 2)
        return (tier_rank, q.tier, q.id)

    by_course: dict[str, list[DiagnosticQuestion]] = defaultdict(list)
    for q in sorted(candidates, key=_priority):
        by_course[q.course_id].append(q)

    selected: list[DiagnosticQuestion] = []
    # First pass: prioritize explicit goal courses first, then fill remaining slots (up to 8)
    # with prerequisites/other mapped courses in topological mapped_ids order.
    prioritized_course_ids = list(dict.fromkeys([*explicit_ids, *mapped_ids]))
    for cid in prioritized_course_ids:
        if by_course.get(cid):
            selected.append(by_course[cid].pop(0))
        if len(selected) >= 8:
            break

    # Second pass: fill up to 7 questions strictly from remaining mapped-course candidates.
    # If the mapped pool has fewer than 5 questions, keep the diagnostic scoped to mapped
    # subjects rather than pulling unmapped courses or silently changing mapped_course_ids.
    target_fill = 7
    if len(selected) < target_fill:
        selected_ids = {item.id for item in selected}
        remaining_mapped = sorted(
            (q for qs in by_course.values() for q in qs),
            key=_priority,
        )
        for q in remaining_mapped:
            if len(selected) >= target_fill:
                break
            if q.id not in selected_ids:
                selected.append(q)
                selected_ids.add(q.id)

    return DiagnosticSession(
        diagnostic_id=f"diag_{uuid4().hex[:12]}",
        track=track,
        goal_text=goal_text,
        self_level=self_level,
        weekly_hours=weekly_hours,
        provider=provider,
        fallback_reason=fallback_reason,
        framework=framework,
        mapped_course_ids=tuple(mapped_ids),
        questions=tuple(selected[:8]),
    )


def grade_diagnostic_session(
    session: DiagnosticSession,
    answers: list[dict[str, Any]],
) -> dict[str, Any]:
    """Grade answers and compute known vs to_learn ProgramMap courses & edges."""
    answer_by_qid = {str(a["question_id"]): a for a in answers if "question_id" in a}
    mapped_set = set(session.mapped_course_ids)
    course_correct: dict[str, int] = defaultdict(int)
    course_total: dict[str, int] = defaultdict(int)
    tested_topics_by_course: dict[str, list[str]] = defaultdict(list)
    total_correct = 0
    total_q = 0

    for q in session.questions:
        if q.course_id not in mapped_set:
            continue
        ans = answer_by_qid.get(q.id)
        is_right = False
        if ans and not ans.get("unsure", False):
            is_right = ans.get("selected_index") == q.correct_index
        total_q += 1
        course_total[q.course_id] += 1
        if is_right:
            course_correct[q.course_id] += 1
            if q.topic not in tested_topics_by_course[q.course_id]:
                tested_topics_by_course[q.course_id].append(q.topic)
            total_correct += 1

    score_pct = round(total_correct * 100 / total_q, 1) if total_q else 0.0

    # Determine known courses from diagnostic answers (+ self_level calibration)
    known_ids: set[str] = set()
    nodes_by_id = {n["id"]: n for n in session.framework["nodes"]}
    for cid in session.mapped_course_ids:
        total_c = course_total.get(cid, 0)
        correct_c = course_correct.get(cid, 0)
        if total_c > 0 and (correct_c * 100 / total_c) >= 70:
            known_ids.add(cid)

    # Advanced learners who pass a Tier 2+ course infer Tier 1 prerequisites as known
    if session.self_level == "advanced":
        parents_by_child: dict[str, list[str]] = defaultdict(list)
        for edge in session.framework["edges"]:
            parents_by_child[edge["to"]].append(edge["from"])
        for cid in list(known_ids):
            if nodes_by_id[cid]["tier"] >= 2:
                for p in parents_by_child.get(cid, ()):
                    if nodes_by_id[p]["tier"] == 1 and course_total.get(p, 0) == 0:
                        known_ids.add(p)

    # Build skill bands grouped by course
    skill_bands: list[dict[str, Any]] = []
    for cid in session.mapped_course_ids:
        total_c = course_total.get(cid, 0)
        if total_c == 0:
            continue
        pct = round(course_correct[cid] * 100 / total_c, 1)
        band_level: ProficiencyLevel = (
            "advanced" if pct >= 85 else ("intermediate" if pct >= 60 else "basic")
        )
        skill_bands.append(
            {
                "area": nodes_by_id[cid]["name"],
                "level": band_level,
                "score_pct": pct,
            }
        )

    # Build ProgramMap structure
    parents_by_child = defaultdict(list)
    for edge in session.framework["edges"]:
        if edge["from"] in session.mapped_course_ids and edge["to"] in session.mapped_course_ids:
            parents_by_child[edge["to"]].append(edge["from"])

    tiers = [
        {"tier": tier_num, "label": label}
        for tier_num, label in sorted(TIER_LABELS[session.track].items())
    ]

    courses: list[dict[str, Any]] = []
    for cid in session.mapped_course_ids:
        node = nodes_by_id[cid]
        is_known = cid in known_ids
        prereqs_unsatisfied = any(
            p not in known_ids for p in parents_by_child.get(cid, ())
        )
        status = (
            "verified_passed"
            if is_known
            else ("locked" if prereqs_unsatisfied else "available")
        )
        courses.append(
            {
                "id": f"crs_{cid}",
                "roadmap_id": f"rm_{cid}",
                "framework_course_id": cid,
                "code": COURSE_CODE_MAP.get(cid, cid.upper()),
                "title": node["name"],
                "tier": node["tier"],
                "status": status,
                "progress_pct": 100 if is_known else 0,
                "origin": "curriculum_seed",
                "known": is_known,
                "tested_topics": tuple(tested_topics_by_course.get(cid, ())) if is_known else (),
            }
        )

    edges = [
        {
            "parent_course_id": f"crs_{e['from']}",
            "child_course_id": f"crs_{e['to']}",
            "origin": "curriculum_seed",
            "reason": e["reason"],
        }
        for e in session.framework["edges"]
        if e["from"] in session.mapped_course_ids and e["to"] in session.mapped_course_ids
    ]

    term_progress_pct = (
        round(sum(c["progress_pct"] for c in courses) / len(courses))
        if courses
        else 0
    )

    next_course = next(
        (c for c in courses if c["status"] == "available"),
        next((c for c in courses if not c["known"]), None),
    )
    up_next = (
        {
            "course_id": next_course["id"],
            "roadmap_id": next_course["roadmap_id"],
            "course_title": next_course["title"],
            "node_id": f"nd_{next_course['framework_course_id']}_1",
            "week": 1,
            "title": nodes_by_id[next_course["framework_course_id"]]["topics"][0],
            "reason": "Next unlocked course matching your diagnostic result.",
        }
        if next_course is not None
        else None
    )

    return {
        "diagnostic_summary": {
            "score_pct": score_pct,
            "skill_bands": skill_bands,
        },
        "known_course_ids": sorted(known_ids),
        "program_map": {
            "track": session.track,
            "up_next": up_next,
            "term_progress_pct": term_progress_pct,
            "tiers": tiers,
            "courses": courses,
            "edges": edges,
        },
    }

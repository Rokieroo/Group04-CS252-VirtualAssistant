"""Lightweight EN<->VI concept expansion for matching stages to course materials (#531)."""

from __future__ import annotations

import logging
import re
import unicodedata
from functools import lru_cache

log = logging.getLogger(__name__)

# Tight, non-overlapping concept groups (do not merge distinct chapters like derivatives + integrals).
_CONCEPT_GROUPS: tuple[tuple[str, ...], ...] = (
    # Calculus & Analysis
    ("limit", "limits", "continuity", "continuous", "giới hạn", "liên tục", "hàm số liên tục"),
    ("derivative", "derivatives", "differentiation", "differentiable", "differential", "đạo hàm", "vi phân", "khả vi"),
    ("chain rule", "quy tắc dây chuyền", "đạo hàm hàm hợp"),
    (
        "extrema",
        "maximum",
        "minimum",
        "optimization",
        "cực trị",
        "cực đại",
        "cực tiểu",
        "giá trị lớn nhất",
        "giá trị nhỏ nhất",
        "tối ưu",
    ),
    ("integral", "integrals", "integration", "antiderivative", "antiderivatives", "tích phân", "nguyên hàm"),
    ("series", "sequence", "sequences", "convergence", "divergence", "chuỗi số", "dãy số", "hội tụ", "phân kỳ"),
    ("differential equation", "differential equations", "ode", "phương trình vi phân"),
    ("multivariable", "partial derivative", "partial derivatives", "gradient", "hàm nhiều biến", "đạo hàm riêng"),
    ("trigonometry", "trigonometric", "lượng giác", "hàm số lượng giác", "phương trình lượng giác"),
    ("exponential", "logarithm", "logarithms", "logarithmic", "hàm số mũ", "lôgarit", "logarit"),
    # Linear Algebra, Discrete Math, Probability & Statistics
    ("matrix", "matrices", "determinant", "determinants", "ma trận", "định thức"),
    (
        "vector space",
        "subspace",
        "linear independence",
        "linearly independent",
        "basis",
        "không gian véctơ",
        "không gian vectơ",
        "không gian con",
        "độc lập tuyến tính",
        "cơ sở",
    ),
    ("eigenvalue", "eigenvalues", "eigenvector", "eigenvectors", "trị riêng", "véctơ riêng", "vectơ riêng"),
    ("gaussian elimination", "linear system", "linear systems", "khử gauss", "hệ phương trình tuyến tính"),
    ("linear transformation", "linear map", "ánh xạ tuyến tính", "biến đổi tuyến tính"),
    ("propositional logic", "predicate logic", "logic mệnh đề", "logic vị từ"),
    ("mathematical induction", "strong induction", "quy nạp toán học"),
    ("combinatorics", "permutation", "permutations", "combination", "combinations", "tổ hợp", "hoán vị", "chỉnh hợp"),
    ("probability", "bayes rule", "conditional probability", "random variable", "xác suất", "xác suất có điều kiện", "biến ngẫu nhiên"),
    (
        "statistics",
        "hypothesis testing",
        "distribution",
        "distributions",
        "thống kê",
        "kiểm định giả thuyết",
        "phân phối xác suất",
    ),
    # Computer Science, DSA, DB, OS, Networks, ML & SE
    ("recursion", "recursive", "đệ quy"),
    ("pointer", "pointers", "con trỏ"),
    ("array", "arrays", "linked list", "linked lists", "mảng", "danh sách liên kết"),
    ("stack", "stacks", "queue", "queues", "ngăn xếp", "hàng đợi"),
    ("tree", "trees", "binary tree", "binary search tree", "bst", "avl", "cây nhị phân", "cây tìm kiếm nhị phân"),
    ("heap", "heaps", "priority queue", "priority queues", "đống", "hàng đợi ưu tiên"),
    ("hash table", "hash tables", "hashing", "bảng băm", "hàm băm"),
    ("graph", "graphs", "bfs", "dfs", "shortest path", "đồ thị", "tìm kiếm theo chiều rộng", "tìm kiếm theo chiều sâu", "đường đi ngắn nhất"),
    ("sorting", "quicksort", "mergesort", "sắp xếp"),
    ("binary search", "tìm kiếm nhị phân"),
    ("dynamic programming", "quy hoạch động"),
    ("greedy", "tham lam"),
    ("backtracking", "quay lui"),
    ("complexity", "asymptotic", "big-o", "độ phức tạp", "tiệm cận"),
    ("object-oriented", "inheritance", "polymorphism", "encapsulation", "hướng đối tượng", "kế thừa", "đa hình", "đóng gói"),
    ("sql", "relational algebra", "query", "queries", "truy vấn sql", "đại số quan hệ"),
    ("normalization", "er model", "entity relationship", "chuẩn hóa", "thực thể kết hợp"),
    ("transaction", "transactions", "concurrency", "deadlock", "giao dịch", "đồng thời", "bế tắc"),
    ("process", "processes", "thread", "threads", "scheduling", "tiến trình", "luồng", "định thời"),
    ("memory management", "paging", "virtual memory", "quản lý bộ nhớ", "phân trang", "bộ nhớ ảo"),
    ("file system", "file systems", "hệ thống tệp"),
    ("machine learning", "regression", "classification", "học máy", "máy học", "hồi quy", "phân loại"),
    ("neural network", "neural networks", "deep learning", "backpropagation", "mạng nơ-ron", "học sâu", "lan truyền ngược"),
    ("problem framing", "xác định vấn đề"),
    ("requirements engineering", "kỹ nghệ yêu cầu"),
    ("software testing", "kiểm thử phần mềm"),
)

_SKIP_TAXONOMY = frozenset({"calculus", "vi tích phân"})


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


def _compile_phrase(phrase: str) -> re.Pattern[str]:
    norm = " ".join(_normalize(phrase).split())
    parts = [re.escape(part) for part in norm.split(" ")]
    body = r"\s+".join(parts)
    if len(parts) == 1 and norm.isascii() and len(norm) >= 4 and not norm.endswith("s"):
        body = f"{body}(?:e?s)?"
    return re.compile(rf"(?<!\w){body}(?!\w)")


@lru_cache(maxsize=1)
def _compiled_groups() -> tuple[tuple[tuple[str, re.Pattern[str]], ...], ...]:
    groups: list[tuple[str, ...]] = list(_CONCEPT_GROUPS)
    seen_pairs: set[frozenset[str]] = {frozenset(g) for g in groups}

    try:
        from app.catalog.taxonomy import subjects

        for row in subjects():
            if row.get("depth") != 3:
                continue
            name_en = _normalize(str(row.get("name") or "")).strip()
            name_vi = re.sub(r"\s+thpt$", "", _normalize(str(row.get("name_vi") or ""))).strip()
            if (
                not name_en
                or not name_vi
                or name_en == name_vi
                or name_en in _SKIP_TAXONOMY
                or name_vi in _SKIP_TAXONOMY
                or len(name_en) < 4
                or len(name_vi) < 4
            ):
                continue
            pair_key = frozenset((name_en, name_vi))
            if pair_key not in seen_pairs:
                seen_pairs.add(pair_key)
                groups.append((name_en, name_vi))
    except Exception:
        log.debug("bilingual_taxonomy_unavailable", exc_info=True)

    return tuple(
        tuple((phrase, _compile_phrase(phrase)) for phrase in group)
        for group in groups
    )


def bilingual_terms(title: str) -> tuple[str, ...]:
    """Return deduplicated cross-language concept phrases matching ``title``."""
    norm_title = _normalize(title)
    if not norm_title.strip():
        return ()
    out: list[str] = []
    seen: set[str] = set()
    for group in _compiled_groups():
        if not any(pattern.search(norm_title) for _, pattern in group):
            continue
        for phrase, pattern in group:
            if pattern.search(norm_title):
                continue
            if phrase not in seen:
                seen.add(phrase)
                out.append(phrase)
    return tuple(out)


def count_bilingual_hits(title: str, page_text: str) -> int:
    """Count matched EN<->VI concept groups that also appear on ``page_text``."""
    norm_title = _normalize(title)
    norm_page = _normalize(page_text)
    if not norm_title.strip() or not norm_page.strip():
        return 0
    hits = 0
    for group in _compiled_groups():
        if not any(pattern.search(norm_title) for _, pattern in group):
            continue
        if any(
            not pattern.search(norm_title) and pattern.search(norm_page)
            for _, pattern in group
        ):
            hits += 1
    return hits

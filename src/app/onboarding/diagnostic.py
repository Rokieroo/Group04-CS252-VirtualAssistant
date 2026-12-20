"""Pure self-study onboarding engine: goal -> self-level -> diagnostic -> tiered map (#330).

ADR 003: no FastAPI, SQLAlchemy, or assistant.backend imports.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from itertools import pairwise
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from rank_bm25 import BM25Okapi

from app.language import detect_language
from app.llm import (
    LLMClient,
    RetryableError,
    can_invoke_llm,
    classify_llm_error,
    is_live_client,
    warn_live_fallback,
)
from app.onboarding.diagnostic_bank import (
    _DIAGNOSTIC_BANK,
    _DIAGNOSTIC_BANK_EN,
    DiagnosticQuestion,
)
from app.roadmap.personalize import (
    ProgramCoursePlanInput,
    pace_program_courses,
)

TrackKind = Literal["it_cs", "k12_vn"]
ProficiencyLevel = Literal["basic", "intermediate", "advanced"]

ROOT = Path(__file__).resolve().parents[3]
DOMAINS_DIR = ROOT / "data" / "domains"

TIER_LABELS = {
    "it_cs": {1: "Foundation", 2: "Core", 3: "Advanced"},
    "it_cs_vi": {1: "Nền tảng", 2: "Cốt lõi", 3: "Chuyên sâu"},
    "k12_vn": {1: "Nền tảng (Lớp 11)", 2: "Trọng tâm (Lớp 11)", 3: "Chuyên sâu (Lớp 12)"},
}

COURSE_CODE_MAP = {
    "nmlt": "CS101",
    "ktlt": "CS102",
    "calculus": "MTH251",
    "linear_algebra": "MTH261",
    "dsa": "CS163",
    "oop": "CS162",
    "prob_stats": "STAT451",
    "db": "CS201",
    "os": "CS202",
    "ml": "CS414",
    "ai": "CS420",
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
        "course_reasons": {
            "type": "object",
            "additionalProperties": {"type": "string"},
        },
    },
    "required": ["course_ids"],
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
    language: Literal["en", "vi"] | None = None
    target_deadline: str | None = None
    selection_reasons: dict[str, str] = field(default_factory=dict)



_VI_ASCII_CUES = (
    "hoc ",
    "lap trinh",
    "co so du lieu",
    "giai thuat",
    "cau truc du lieu",
    "may hoc",
    "he dieu hanh",
    "xac suat",
    "toan ",
    "on thi",
)


def resolve_goal_language(track: TrackKind, goal_text: str) -> Literal["en", "vi"]:
    """Resolve the learner's onboarding language from track and goal text."""
    if track == "k12_vn":
        return "vi"
    text = goal_text or ""
    if detect_language(text) == "vi":
        return "vi"
    lowered = f" {' '.join(text.casefold().split())} "
    if any(cue in lowered for cue in _VI_ASCII_CUES):
        return "vi"
    return "en"


_resolve_goal_language = resolve_goal_language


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


def _alias_matches(kw: str, goal_lower: str) -> bool:
    if len(kw) <= 3:
        return re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", goal_lower) is not None
    return kw in goal_lower


_STOP_WORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "into",
        "about",
        "that",
        "this",
        "your",
        "using",
        "learn",
        "study",
        "course",
        "courses",
        "build",
        "strong",
        "want",
        "goal",
        "prepare",
        "prep",
        "exam",
        "va",
        "cua",
        "cho",
        "voi",
        "ve",
        "trong",
        "cac",
        "nhung",
        "mot",
        "hoc",
        "mon",
        "toi",
        "muon",
        "on",
        "thi",
        "dac",
        "biet",
        "la",
        "co",
        "de",
        "tu",
        "quoc",
        "gia",
        "lop",
    }
)

_COURSE_ALIASES: dict[str, tuple[str, ...]] = {
    "nmlt": ("program", "lập trình", "cơ bản", "nmlt", "beginner", "fundamental"),
    "ktlt": ("pointer", "con trỏ", "recursion", "đệ quy", "ktlt", "c++", "fundamental"),
    "calculus": ("calculus", "derivative", "gradient", "integral", "vi tích phân", "giải tích", "đạo hàm"),
    "linear_algebra": (
        "linear algebra",
        "matrix",
        "matrices",
        "vector",
        "eigenvalue",
        "svd",
        "pca",
        "đại số tuyến tính",
        "ma trận",
    ),
    "dsa": (
        "algorithm",
        "data structure",
        "dsa",
        "cấu trúc dữ liệu",
        "thuật toán",
        "graph",
        "backend",
        "coding interview",
    ),
    "oop": ("oop", "object", "hướng đối tượng", "class", "backend", "software"),
    "prob_stats": ("probability", "statistics", "bayes", "distribution", "xác suất", "thống kê"),
    "db": ("database", "sql", "db", "backend", "cơ sở dữ liệu", "system"),
    "os": ("operating", "os", "hệ điều hành", "thread", "concurrency", "backend", "system"),
    "ml": (
        "machine learning",
        "ml",
        "deep learning",
        "neural",
        "regression",
        "classification",
        "data science",
        "học máy",
        "máy học",
        "học sâu",
    ),
    "ai": ("artificial intelligence", "ai", "heuristic", "reinforcement", "trí tuệ nhân tạo"),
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

_DYNAMIC_SUBJECT_SYNONYMS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (
        ("web", "frontend", "front-end", "html", "css", "javascript", "react", "fullstack"),
        ("web", "frontend", "html", "css", "javascript", "typescript", "react", "rest api", "lập trình web"),
    ),
    (
        ("mobile", "android", "ios", "flutter", "react native", "di động", "di dong"),
        ("mobile", "android", "ios", "flutter", "react native", "swift", "kotlin", "mobile app", "di động", "lập trình di động"),
    ),
    (
        ("network", "mạng máy tính", "mang may tinh", "tcp", "networking"),
        ("network", "networking", "tcp", "udp", "ip", "http", "dns", "mạng máy tính"),
    ),
    (
        ("security", "cyber", "cryptography", "bảo mật", "an toàn thông tin"),
        ("security", "cybersecurity", "cryptography", "owasp", "bảo mật", "an toàn thông tin"),
    ),
    (
        ("software engineering", "công nghệ phần mềm", "devops"),
        ("software engineering", "agile", "testing", "git", "architecture", "công nghệ phần mềm"),
    ),
    (
        ("physics", "vật lý", "vật lí", "vat ly", "vat li"),
        ("physics", "vật lý", "vật lí", "cơ học", "điện từ", "dao động", "sóng", "quang học", "nhiệt học"),
    ),
    (
        ("chemistry", "hóa học", "hoá học", "hoa hoc"),
        ("chemistry", "hóa học", "hoá học", "hữu cơ", "vô cơ", "phản ứng", "nguyên tử", "este", "polime", "điện phân"),
    ),
    (
        ("english", "tiếng anh", "tieng anh", "ielts", "ngoại ngữ"),
        ("english", "tiếng anh", "grammar", "vocabulary", "reading", "writing", "ielts", "ngữ pháp", "từ vựng", "đọc hiểu"),
    ),
    (
        ("biology", "sinh học", "sinh hoc"),
        ("biology", "sinh học", "di truyền", "tế bào", "tiến hóa", "sinh thái"),
    ),
    (
        ("literature", "ngữ văn", "ngu van"),
        ("literature", "ngữ văn", "nghị luận", "văn học", "đọc hiểu văn bản"),
    ),
)

_NON_MATH_K12_CUES = (
    "vật lý",
    "vật lí",
    "vat ly",
    "vat li",
    "physics",
    "hóa học",
    "hoá học",
    "hoa hoc",
    "chemistry",
    "tiếng anh",
    "tieng anh",
    "english",
    "ielts",
    "sinh học",
    "sinh hoc",
    "biology",
    "ngữ văn",
    "ngu van",
    "literature",
)

_MATH_K12_CUES = (
    "toán",
    "toan",
    "math",
    "đạo hàm",
    "dao ham",
    "tích phân",
    "tich phan",
    "nguyên hàm",
    "nguyen ham",
    "lượng giác",
    "luong giac",
    "oxyz",
    "hàm số",
    "ham so",
    "dãy số",
    "day so",
    "giới hạn",
    "gioi han",
    "hình không gian",
    "hinh khong gian",
    "xác suất",
    "xac suat",
)


_AMBIGUOUS_VI_SYLLABLES: frozenset[str] = frozenset(
    {
        "trinh",
        "phap",
        "nguyen",
        "phuong",
        "dien",
        "dong",
        "ham",
        "so",
        "ly",
        "li",
        "hoa",
        "sinh",
        "van",
        "anh",
        "toan",
        "ban",
        "cao",
        "cap",
        "tinh",
        "phan",
        "dang",
        "chuong",
        "bai",
        "he",
        "thong",
        "ung",
        "dung",
        "thiet",
        "ke",
        "dieu",
        "khien",
        "quan",
        "bien",
        "nhap",
        "cong",
        "nghe",
        "trien",
        "phat",
        "khai",
        "niem",
        "dai",
        "cuong",
    }
)


def _strip_diacritics(value: str) -> str:
    replaced = value.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", replaced)
    return "".join(ch for ch in nfkd if unicodedata.category(ch) != "Mn")


def _stem_token(tok: str) -> str:
    if len(tok) > 5 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) > 4 and tok.endswith("es") and not tok.endswith(("ses", "xes", "zes")):
        return tok[:-1]
    if len(tok) > 3 and tok.endswith("s") and not tok.endswith(("ss", "us", "is", "cs")):
        return tok[:-1]
    return tok


# Courses scoring below this share of the best BM25 score are dropped (precision vs recall, eval/run_goal_selection.py).
_GOAL_MATCH_RATIO = 0.6


def _bm25_tokens(text: str) -> list[str]:
    """Tokenize EN/VI text with punctuation stripping and phrase-weighted bigrams for BM25.

    Vietnamese single syllables that collide across subjects (e.g. 'điện', 'trình',
    'pháp', 'nguyên', 'dòng'/'động') are kept inside compound bigrams so phrases like
    'ngữ_pháp' vs 'phương_pháp' or 'điện_phân' vs 'điện_xoay' never cross-match.
    """
    raw = unicodedata.normalize("NFC", text or "").casefold()
    folded = _strip_diacritics(raw)
    words = [
        _stem_token(w)
        for w in re.findall(r"[a-z0-9][a-z0-9\+\#\*]*", folded)
        if len(w) >= 2 and w not in _STOP_WORDS
    ]
    bigrams = [f"{left}_{right}" for left, right in pairwise(words)]
    # Keep unambiguous unigrams; if a short query produces no bigrams, keep all words.
    unigrams = (
        [w for w in words if w not in _AMBIGUOUS_VI_SYLLABLES]
        if bigrams
        else list(words)
    )
    tokens: list[str] = [*unigrams, *bigrams, *bigrams]
    # Also add diacritic-preserving Vietnamese bigrams so 'dòng_điện' never collides with 'dao_động'.
    accented_words = [
        w
        for w in re.findall(r"[^\W_]{2,}", raw, flags=re.UNICODE)
        if _strip_diacritics(w) not in _STOP_WORDS
    ]
    for left, right in pairwise(accented_words):
        if _strip_diacritics(left) != left or _strip_diacritics(right) != right:
            tokens.append(f"{left}_{right}")
    for accented in accented_words:
        folded_acc = _strip_diacritics(accented)
        if folded_acc != accented and folded_acc not in _AMBIGUOUS_VI_SYLLABLES:
            tokens.append(accented)
    return tokens


def _topic_graph_metadata(
    node: dict[str, Any], lang: Literal["en", "vi"]
) -> tuple[dict[str, int], list[tuple[str, str, str]]]:
    """Extract optional per-topic est_minutes and intra-course DAG edges from topic_graph."""
    tg = node.get("topic_graph")
    if not isinstance(tg, dict):
        return {}, []
    raw_nodes = tg.get("nodes")
    if not isinstance(raw_nodes, list):
        return {}, []
    title_by_tid: dict[str, str] = {}
    est_by_title: dict[str, int] = {}
    for item in raw_nodes:
        if not isinstance(item, dict):
            continue
        tid = str(item.get("id") or "").strip()
        title = str(
            (item.get("title_vi") or item.get("title") or "")
            if lang == "vi"
            else (item.get("title") or item.get("title_vi") or "")
        ).strip()
        if tid and title:
            title_by_tid[tid] = title
        est = item.get("est_minutes")
        if title and isinstance(est, (int, float)) and not isinstance(est, bool) and est > 0:
            est_by_title[title] = round(est)

    edges: list[tuple[str, str, str]] = []
    raw_edges = tg.get("edges")
    if isinstance(raw_edges, list):
        for edge in raw_edges:
            if not isinstance(edge, dict):
                continue
            parent_key = str(edge.get("parent") or edge.get("from") or "").strip()
            child_key = str(edge.get("child") or edge.get("to") or "").strip()
            parent_title = title_by_tid.get(parent_key)
            child_title = title_by_tid.get(child_key)
            if parent_title and child_title and parent_title != child_title:
                reason = str(
                    (edge.get("reason_vi") or edge.get("reason") or "")
                    if lang == "vi"
                    else (edge.get("reason") or edge.get("reason_vi") or "")
                ).strip()
                edges.append((parent_title, child_title, reason[:300]))
    return est_by_title, edges


def _node_aliases_for_goal(
    node: dict[str, Any],
    *,
    track: TrackKind,
    goal_lower: str,
    goal_folded: str,
) -> list[str]:
    cid = node["id"]
    aliases: list[str] = list(_COURSE_ALIASES.get(cid, ()))
    # In k12_vn, avoid pulling Math nodes via broad "thpt"/"ôn thi" when the learner
    # explicitly asked for another subject (e.g. Physics, Chemistry, English) and not Math.
    if track == "k12_vn" and cid.startswith(("m10_", "m11_", "m12_")):
        names_non_math = any(cue in goal_lower or cue in goal_folded for cue in _NON_MATH_K12_CUES)
        names_math = any(cue in goal_lower or cue in goal_folded for cue in _MATH_K12_CUES)
        if names_non_math and not names_math:
            aliases = [a for a in aliases if a not in ("thpt", "ôn thi")]

    for field_name in ("aliases", "keywords", "tags"):
        extra = node.get(field_name)
        if isinstance(extra, list):
            aliases.extend(str(item).strip().casefold() for item in extra if str(item).strip())

    descriptor = " ".join(
        str(node.get(k) or "")
        for k in ("id", "name", "name_vi", "subject", "subject_vi")
    ).casefold()
    descriptor_folded = _strip_diacritics(descriptor)
    for triggers, synonyms in _DYNAMIC_SUBJECT_SYNONYMS:
        if any(
            _alias_matches(t, descriptor) or _alias_matches(_strip_diacritics(t), descriptor_folded)
            for t in triggers
        ):
            aliases.extend(synonyms)

    return list(dict.fromkeys(aliases))


def _level_label_vi(self_level: ProficiencyLevel) -> str:
    return {"basic": "cơ bản", "intermediate": "trung bình", "advanced": "nâng cao"}.get(
        self_level, self_level
    )


def _build_selection_reasons(
    *,
    nodes_by_id: dict[str, dict[str, Any]],
    edges: list[dict[str, Any]],
    expanded_ids: list[str],
    explicit_ids: list[str],
    matched_highlights: dict[str, list[str]],
    llm_reasons: dict[str, str],
    used_fallback: bool,
    goal_text: str,
    self_level: ProficiencyLevel,
    lang: Literal["en", "vi"],
) -> dict[str, str]:
    explicit_set = set(explicit_ids)
    expanded_set = set(expanded_ids)
    children_by_parent: dict[str, list[str]] = defaultdict(list)
    for edge in edges:
        if edge["from"] in expanded_set and edge["to"] in expanded_set:
            children_by_parent[edge["from"]].append(edge["to"])

    def _downstream_targets(start_cid: str) -> list[str]:
        found: list[str] = []
        queue = list(children_by_parent.get(start_cid, ()))
        seen: set[str] = set()
        while queue:
            cur = queue.pop(0)
            if cur in seen:
                continue
            seen.add(cur)
            if cur in explicit_set:
                found.append(cur)
            queue.extend(children_by_parent.get(cur, ()))
        return found

    goal_snippet = " ".join((goal_text or "").split())[:90]
    reasons: dict[str, str] = {}
    for cid in expanded_ids:
        if cid in llm_reasons and llm_reasons[cid].strip():
            reasons[cid] = llm_reasons[cid].strip()[:260]
            continue
        if used_fallback:
            reasons[cid] = (
                f"Môn cốt lõi được gợi ý cho trình độ {_level_label_vi(self_level)} của bạn."
                if lang == "vi"
                else f"Core foundational course recommended for your {self_level} level."
            )
            continue
        if cid in explicit_set:
            highlights = matched_highlights.get(cid) or []
            if highlights:
                joined = ", ".join(highlights[:3])
                reasons[cid] = (
                    f"Khớp trực tiếp với mục tiêu của bạn qua: {joined}."
                    if lang == "vi"
                    else f"Matches your goal directly via: {joined}."
                )
            else:
                reasons[cid] = (
                    f"Được chọn vì phù hợp với mục tiêu: {goal_snippet}."
                    if lang == "vi"
                    else f"Selected to match your goal: {goal_snippet}."
                )
            continue
        targets = _downstream_targets(cid)
        target_titles = [_node_title(nodes_by_id[t], lang) for t in targets[:2] if t in nodes_by_id]
        if target_titles:
            joined_targets = ", ".join(target_titles)
            reasons[cid] = (
                f"Môn nền tảng tiên quyết cho {joined_targets}."
                if lang == "vi"
                else f"Required foundation prerequisite for {joined_targets}."
            )
        else:
            reasons[cid] = (
                "Môn nền tảng hỗ trợ lộ trình mục tiêu của bạn."
                if lang == "vi"
                else "Foundation course supporting your target learning path."
            )
    return reasons


def _map_goal_to_courses_with_details(
    track: TrackKind,
    goal_text: str,
    self_level: ProficiencyLevel,
    llm: LLMClient | None = None,
    *,
    framework: dict[str, Any] | None = None,
) -> tuple[list[str], list[str], dict[str, str], Literal["llm", "offline"], str | None]:
    """Map learner's goal onto domain courses with BM25 fallback and per-course rationales."""
    fw = framework if framework is not None else load_domain_framework(track)
    lang = resolve_goal_language(track, goal_text)
    nodes = fw["nodes"]
    edges = fw["edges"]
    all_ids = [n["id"] for n in nodes]
    valid_ids = set(all_ids)
    nodes_by_id = {n["id"]: n for n in nodes}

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
            "Return JSON with `course_ids` (2 to 6 matching course IDs) and optional `course_reasons` "
            "(mapping each chosen course_id to a short reason)."
        )
        try:
            res = llm.complete(
                prompt,
                system="You map study goals onto curriculum course IDs. Return JSON matching the schema.",
                json_schema=GOAL_COURSE_MAP_SCHEMA,
                max_tokens=384,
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
            raw_reasons = parsed.get("course_reasons") if isinstance(parsed, dict) else None
            llm_reasons = (
                {
                    str(k): str(v).strip()
                    for k, v in raw_reasons.items()
                    if isinstance(k, str) and k in valid_ids and isinstance(v, str) and v.strip()
                }
                if isinstance(raw_reasons, dict)
                else {}
            )
            if picked:
                expanded = _expand_with_prereqs(set(picked), edges, all_ids)
                reasons = _build_selection_reasons(
                    nodes_by_id=nodes_by_id,
                    edges=edges,
                    expanded_ids=expanded,
                    explicit_ids=picked,
                    matched_highlights={},
                    llm_reasons=llm_reasons,
                    used_fallback=False,
                    goal_text=goal_text,
                    self_level=self_level,
                    lang=lang,
                )
                return expanded, picked, reasons, "llm", None
            fallback_reason = "invalid_llm_output"
        except (RetryableError, RuntimeError, ValueError, TypeError, json.JSONDecodeError, OSError) as exc:
            fallback_reason = classify_llm_error(exc)
            if is_live_client(llm):
                warn_live_fallback("onboarding_goal_map", fallback_reason, error=str(exc))
    else:
        fallback_reason = "not_configured"

    # Offline BM25 (rank_bm25) retrieval over course titles, topics, CLOs, codes, and aliases.
    goal_lower = unicodedata.normalize("NFC", (goal_text or "")).casefold()
    goal_folded = _strip_diacritics(goal_lower)
    query_tokens = _bm25_tokens(goal_text or "")
    query_token_set = set(query_tokens)

    node_aliases_list: list[list[str]] = []
    alias_freq: dict[str, int] = defaultdict(int)
    corpus_tokens: list[list[str]] = []
    for node in nodes:
        cid = node["id"]
        aliases = _node_aliases_for_goal(
            node, track=track, goal_lower=goal_lower, goal_folded=goal_folded
        )
        node_aliases_list.append(aliases)
        for kw in aliases:
            alias_freq[kw] += 1

        code = str(node.get("code") or COURSE_CODE_MAP.get(cid, ""))
        head_text = " ".join(
            [
                cid.replace("_", " "),
                code,
                str(node.get("name") or ""),
                str(node.get("name_vi") or ""),
                str(node.get("subject") or ""),
                str(node.get("subject_vi") or ""),
                " ".join(aliases),
            ]
        )
        tg = node.get("topic_graph")
        tg_titles = (
            [
                f"{item.get('title') or ''} {item.get('title_vi') or ''}"
                for item in (tg.get("nodes") or ())
                if isinstance(item, dict)
            ]
            if isinstance(tg, dict)
            else []
        )
        body_text = " ".join(
            [
                " ".join(str(t) for t in (node.get("topics") or ())),
                " ".join(str(t) for t in (node.get("topics_vi") or ())),
                " ".join(tg_titles),
                " ".join(str(c) for c in (node.get("clos") or ())),
                " ".join(str(c) for c in (node.get("clos_vi") or ())),
            ]
        )
        head_tokens = _bm25_tokens(head_text)
        doc_tokens = [*head_tokens, *head_tokens, *_bm25_tokens(body_text)]
        corpus_tokens.append(doc_tokens or ["__empty__"])

    bm25_scores: list[float]
    if corpus_tokens and query_tokens:
        bm25 = BM25Okapi(corpus_tokens)
        bm25_scores = [float(s) for s in bm25.get_scores(query_tokens)]
    else:
        bm25_scores = [0.0] * len(nodes)

    candidate_scores: dict[str, float] = {}
    alias_matched_ids: set[str] = set()
    matched_highlights: dict[str, list[str]] = {}

    for idx, node in enumerate(nodes):
        cid = node["id"]
        bm25_score = bm25_scores[idx]
        aliases = node_aliases_list[idx]
        matched_aliases = [
            kw
            for kw in aliases
            if _alias_matches(kw, goal_lower)
            or _alias_matches(_strip_diacritics(kw), goal_folded)
        ]
        if bm25_score <= 0.0 and not matched_aliases:
            continue

        alias_bonus = sum(1.5 / max(1, alias_freq[kw]) for kw in matched_aliases)
        id_bonus = (
            1.0
            if any(
                len(tok) > 2 and _alias_matches(tok, goal_folded)
                for tok in cid.casefold().split("_")
            )
            else 0.0
        )
        total_score = bm25_score + alias_bonus + id_bonus
        candidate_scores[cid] = total_score
        if matched_aliases:
            alias_matched_ids.add(cid)

        # Build human-readable match highlights from localized topics & matched aliases/terms.
        highlights: list[str] = []
        for topic in node_topics(node, lang):
            topic_toks = set(_bm25_tokens(topic))
            if topic_toks & query_token_set:
                highlights.append(topic)
                if len(highlights) >= 2:
                    break
        for kw in sorted(matched_aliases, key=lambda k: (alias_freq[k], -len(k))):
            if kw not in ("thpt", "ôn thi") and kw.casefold() not in {
                h.casefold() for h in highlights
            }:
                highlights.append(kw)
                if len(highlights) >= 3:
                    break
        if not highlights:
            overlap = [tok.replace("_", " ") for tok in query_tokens if tok in set(corpus_tokens[idx])]
            highlights.extend(dict.fromkeys(overlap[:3]))
        matched_highlights[cid] = highlights

    top_score = max(candidate_scores.values(), default=0.0)
    matched: set[str] = set()
    for cid, score in candidate_scores.items():
        if cid in alias_matched_ids or top_score <= 0.0 or score >= top_score * _GOAL_MATCH_RATIO:
            matched.add(cid)

    expanded = _expand_with_prereqs(matched, edges, all_ids)
    used_fallback = False
    if len(expanded) < 2:
        used_fallback = True
        if track == "it_cs":
            core_basic = ("nmlt", "ktlt", "dsa", "oop")
            matched.update(
                [cid for cid in core_basic if cid in valid_ids]
                if self_level == "basic"
                else all_ids
            )
        else:
            matched.update(all_ids[:6] if self_level == "basic" else all_ids)
        expanded = _expand_with_prereqs(matched, edges, all_ids)

    order_index = {cid: idx for idx, cid in enumerate(all_ids)}
    explicit_ids = sorted(
        matched,
        key=lambda cid: (-candidate_scores.get(cid, 0.0), order_index[cid]),
    )
    reasons = _build_selection_reasons(
        nodes_by_id=nodes_by_id,
        edges=edges,
        expanded_ids=expanded,
        explicit_ids=explicit_ids,
        matched_highlights=matched_highlights,
        llm_reasons={},
        used_fallback=used_fallback,
        goal_text=goal_text,
        self_level=self_level,
        lang=lang,
    )
    return expanded, explicit_ids, reasons, "offline", fallback_reason


def _map_goal_to_courses_with_explicit(
    track: TrackKind,
    goal_text: str,
    self_level: ProficiencyLevel,
    llm: LLMClient | None = None,
) -> tuple[list[str], list[str], Literal["llm", "offline"], str | None]:
    """Map learner's free-text goal onto domain courses, returning topological + explicit IDs."""
    expanded, explicit_ids, _, provider, fallback_reason = _map_goal_to_courses_with_details(
        track, goal_text, self_level, llm=llm
    )
    return expanded, explicit_ids, provider, fallback_reason


def map_goal_to_courses(
    track: TrackKind,
    goal_text: str,
    self_level: ProficiencyLevel,
    llm: LLMClient | None = None,
) -> tuple[list[str], Literal["llm", "offline"], str | None]:
    """Map learner's free-text goal onto domain framework course IDs (+ prerequisites)."""
    expanded, _, _, provider, fallback_reason = _map_goal_to_courses_with_details(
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
    language = resolve_goal_language(track, goal_text)
    mapped_ids, explicit_ids, selection_reasons, provider, fallback_reason = (
        _map_goal_to_courses_with_details(
            track, goal_text, self_level, llm=llm, framework=framework
        )
    )
    mapped_set = set(mapped_ids)
    bank = _DIAGNOSTIC_BANK_EN[track] if track == "it_cs" and language == "en" else _DIAGNOSTIC_BANK[track]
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
        language=language,
        target_deadline=target_deadline,
        selection_reasons=selection_reasons,
    )


def _node_title(node: dict[str, Any], lang: Literal["en", "vi"]) -> str:
    return node.get("name_vi") or node["name"] if lang == "vi" else node["name"]


def node_topics(node: dict[str, Any], lang: Literal["en", "vi"]) -> list[str]:
    """Return localized topic titles for a domain framework course node."""
    topics = node.get("topics_vi") if lang == "vi" else node.get("topics")
    if topics:
        return list(topics)
    if node.get("topics"):
        return list(node["topics"])
    tg = node.get("topic_graph")
    if isinstance(tg, dict) and isinstance(tg.get("nodes"), list):
        titles = [
            str(
                (item.get("title_vi") or item.get("title") or "")
                if lang == "vi"
                else (item.get("title") or item.get("title_vi") or "")
            ).strip()
            for item in tg["nodes"]
            if isinstance(item, dict)
        ]
        titles = [t for t in titles if t]
        if titles:
            return titles
    return [node["name"]]


_node_topics = node_topics


def _edge_reason(edge: dict[str, Any], lang: Literal["en", "vi"]) -> str:
    return edge.get("reason_vi") or edge["reason"] if lang == "vi" else edge["reason"]


def grade_diagnostic_session(
    session: DiagnosticSession,
    answers: list[dict[str, Any]],
    *,
    today: date | None = None,
) -> dict[str, Any]:
    """Grade answers, apply pacing/deadline schedule, and build ProgramMap courses & edges."""
    lang = session.language or resolve_goal_language(session.track, session.goal_text)
    answer_by_qid = {str(a["question_id"]): a for a in answers if "question_id" in a}
    mapped_set = set(session.mapped_course_ids)
    course_correct: dict[str, int] = defaultdict(int)
    course_total: dict[str, int] = defaultdict(int)
    tested_topics_by_course: dict[str, list[str]] = defaultdict(list)
    weak_topics_by_course: dict[str, list[str]] = defaultdict(list)
    wrong_choice_topics_by_course: dict[str, list[str]] = defaultdict(list)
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
        elif ans is not None:
            if q.topic not in weak_topics_by_course[q.course_id]:
                weak_topics_by_course[q.course_id].append(q.topic)
            if (
                not ans.get("unsure", False)
                and ans.get("selected_index") is not None
                and q.topic not in wrong_choice_topics_by_course[q.course_id]
            ):
                wrong_choice_topics_by_course[q.course_id].append(q.topic)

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
                "area": _node_title(nodes_by_id[cid], lang),
                "level": band_level,
                "score_pct": pct,
            }
        )

    # Build ProgramMap structure
    parents_by_child = defaultdict(list)
    for edge in session.framework["edges"]:
        if edge["from"] in session.mapped_course_ids and edge["to"] in session.mapped_course_ids:
            parents_by_child[edge["to"]].append(edge["from"])

    # Compute paced topic durations, weekly packing, and deadline schedule across courses.
    tg_meta_by_cid = {
        cid: _topic_graph_metadata(nodes_by_id[cid], lang)
        for cid in session.mapped_course_ids
    }
    pacing = pace_program_courses(
        [
            ProgramCoursePlanInput(
                course_id=cid,
                title=_node_title(nodes_by_id[cid], lang),
                tier=int(nodes_by_id[cid]["tier"]),
                topics=tuple(node_topics(nodes_by_id[cid], lang)),
                known=cid in known_ids,
                tested_topics=tuple(tested_topics_by_course.get(cid, ())),
                weak_topics=tuple(weak_topics_by_course.get(cid, ())),
                prereq_ids=tuple(parents_by_child.get(cid, ())),
                topic_base_minutes=tg_meta_by_cid[cid][0],
            )
            for cid in session.mapped_course_ids
        ],
        weekly_hours=session.weekly_hours,
        self_level=session.self_level,
        target_deadline=session.target_deadline,
        today=today,
        language=lang,
    )

    tier_key = "k12_vn" if session.track == "k12_vn" else ("it_cs_vi" if lang == "vi" else "it_cs")
    tiers = [
        {"tier": tier_num, "label": label}
        for tier_num, label in sorted(TIER_LABELS[tier_key].items())
    ]

    default_reason = (
        "Được chọn theo mục tiêu học tập của bạn."
        if lang == "vi"
        else "Selected to support your study goal."
    )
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
        paced_course = pacing.courses[cid]
        courses.append(
            {
                "id": f"crs_{cid}",
                "roadmap_id": f"rm_{cid}",
                "framework_course_id": cid,
                "code": node.get("code") or COURSE_CODE_MAP.get(cid, cid.upper()),
                "title": _node_title(node, lang),
                "tier": node["tier"],
                "status": status,
                "progress_pct": 100 if is_known else 0,
                "origin": "curriculum_seed",
                "known": is_known,
                "selection_reason": (session.selection_reasons or {}).get(cid) or default_reason,
                "estimated_hours": paced_course.estimated_hours,
                "scheduled_start_date": paced_course.scheduled_start_date,
                "scheduled_end_date": paced_course.scheduled_end_date,
                "tested_topics": tuple(tested_topics_by_course.get(cid, ())),
                "weak_topics": tuple(weak_topics_by_course.get(cid, ())),
                "wrong_choice_topics": tuple(wrong_choice_topics_by_course.get(cid, ())),
                "paced_topics": paced_course.topics,
                "topic_graph_edges": tuple(tg_meta_by_cid[cid][1]),
            }
        )

    edges = [
        {
            "parent_course_id": f"crs_{e['from']}",
            "child_course_id": f"crs_{e['to']}",
            "origin": "curriculum_seed",
            "reason": _edge_reason(e, lang),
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
    up_next = None
    if next_course is not None:
        first_topic = next(
            (t for t in next_course["paced_topics"] if t.known is None),
            next_course["paced_topics"][0] if next_course["paced_topics"] else None,
        )
        up_next = {
            "course_id": next_course["id"],
            "roadmap_id": next_course["roadmap_id"],
            "course_title": next_course["title"],
            "node_id": f"nd_{next_course['framework_course_id']}_1",
            "week": first_topic.week if first_topic is not None else 1,
            "title": (
                first_topic.title
                if first_topic is not None
                else node_topics(nodes_by_id[next_course["framework_course_id"]], lang)[0]
            ),
            "reason": (
                "Next unlocked course matching your diagnostic result."
                if lang == "en"
                else "Môn học tiếp theo đã mở khóa phù hợp với kết quả kiểm tra đầu vào."
            ),
        }

    return {
        "diagnostic_summary": {
            "score_pct": score_pct,
            "skill_bands": skill_bands,
            "weekly_hours": pacing.weekly_hours,
            "target_deadline": pacing.target_deadline,
            "estimated_total_hours": pacing.estimated_total_hours,
            "estimated_weeks": pacing.estimated_weeks,
            "required_weekly_hours": pacing.required_weekly_hours,
            "pacing_warning": pacing.pacing_warning,
        },
        "pacing_warning": pacing.pacing_warning,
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

"""Pure self-study onboarding engine: goal -> self-level -> diagnostic -> tiered map (#330).

ADR 003: no FastAPI, SQLAlchemy, or assistant.backend imports.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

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
        "calculus": ("calculus", "derivative", "gradient", "integral", "vi tích phân", "giải tích", "đạo hàm"),
        "linear_algebra": ("linear algebra", "matrix", "matrices", "vector", "eigenvalue", "svd", "pca", "đại số tuyến tính", "ma trận"),
        "dsa": ("algorithm", "data structure", "dsa", "cấu trúc dữ liệu", "thuật toán", "graph", "backend", "coding interview"),
        "oop": ("oop", "object", "hướng đối tượng", "class", "backend", "software"),
        "prob_stats": ("probability", "statistics", "bayes", "distribution", "xác suất", "thống kê"),
        "db": ("database", "sql", "db", "backend", "cơ sở dữ liệu", "system"),
        "os": ("operating", "os", "hệ điều hành", "thread", "concurrency", "backend", "system"),
        "ml": ("machine learning", "ml", "deep learning", "neural", "regression", "classification", "data science", "học máy", "máy học", "học sâu"),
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
    alias_freq: dict[str, int] = defaultdict(int)
    for node in nodes:
        for kw in keyword_aliases.get(node["id"], ()):
            alias_freq[kw] += 1

    # Score direct matches by keyword specificity so explicit goal targets outrank broad track aliases.
    node_scores: dict[str, float] = {}
    for node in nodes:
        cid = node["id"]
        matched_aliases = [
            kw for kw in keyword_aliases.get(cid, ()) if _alias_matches(kw, goal_lower)
        ]
        matched_name_tokens = [
            tok for tok in node["name"].casefold().split() if len(tok) > 3 and tok in goal_lower
        ]
        if matched_aliases or matched_name_tokens:
            matched.add(cid)
            score = sum(1.0 / alias_freq[kw] for kw in matched_aliases) + 0.5 * len(matched_name_tokens)
            if any(tok in goal_lower for tok in cid.casefold().split("_") if len(tok) > 2):
                score += 1.0
            node_scores[cid] = score

    expanded = _expand_with_prereqs(matched, edges, all_ids)
    if len(expanded) < 2:
        if track == "it_cs":
            core_basic = ("nmlt", "ktlt", "dsa", "oop")
            matched.update(
                [cid for cid in core_basic if cid in valid_ids]
                if self_level == "basic"
                else all_ids
            )
        else:
            matched.update(
                all_ids[:6] if self_level == "basic" else all_ids
            )
        expanded = _expand_with_prereqs(matched, edges, all_ids)

    order_index = {cid: idx for idx, cid in enumerate(all_ids)}
    explicit_ids = sorted(
        matched,
        key=lambda cid: (-node_scores.get(cid, 0.0), order_index[cid]),
    )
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
    language = resolve_goal_language(track, goal_text)
    mapped_ids, explicit_ids, provider, fallback_reason = _map_goal_to_courses_with_explicit(
        track, goal_text, self_level, llm=llm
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
    )


def _node_title(node: dict[str, Any], lang: Literal["en", "vi"]) -> str:
    return node.get("name_vi") or node["name"] if lang == "vi" else node["name"]


def node_topics(node: dict[str, Any], lang: Literal["en", "vi"]) -> list[str]:
    """Return localized topic titles for a domain framework course node."""
    topics = node.get("topics_vi") if lang == "vi" else node.get("topics")
    return list(topics or node.get("topics") or [node["name"]])


_node_topics = node_topics


def _edge_reason(edge: dict[str, Any], lang: Literal["en", "vi"]) -> str:
    return edge.get("reason_vi") or edge["reason"] if lang == "vi" else edge["reason"]


def grade_diagnostic_session(
    session: DiagnosticSession,
    answers: list[dict[str, Any]],
) -> dict[str, Any]:
    """Grade answers and compute known vs to_learn ProgramMap courses & edges."""
    lang = session.language or resolve_goal_language(session.track, session.goal_text)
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

    tier_key = "k12_vn" if session.track == "k12_vn" else ("it_cs_vi" if lang == "vi" else "it_cs")
    tiers = [
        {"tier": tier_num, "label": label}
        for tier_num, label in sorted(TIER_LABELS[tier_key].items())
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
                "title": _node_title(node, lang),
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
    up_next = (
        {
            "course_id": next_course["id"],
            "roadmap_id": next_course["roadmap_id"],
            "course_title": next_course["title"],
            "node_id": f"nd_{next_course['framework_course_id']}_1",
            "week": 1,
            "title": node_topics(nodes_by_id[next_course["framework_course_id"]], lang)[0],
            "reason": (
                "Next unlocked course matching your diagnostic result."
                if lang == "en"
                else "Môn học tiếp theo đã mở khóa phù hợp với kết quả kiểm tra đầu vào."
            ),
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

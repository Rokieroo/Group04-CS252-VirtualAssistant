"""Domain curriculum framework loading and localization helpers (#330, #557).

ADR 003: no FastAPI, SQLAlchemy, or assistant.backend imports.
"""
from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Any, Literal

from app.language import detect_language
from app.roadmap.program import tier_labels

TrackKind = Literal["it_cs", "k12_vn"]
ProficiencyLevel = Literal["basic", "intermediate", "advanced"]

ROOT = Path(__file__).resolve().parents[3]
DOMAINS_DIR = ROOT / "data" / "domains"

COURSE_CODE_MAP: dict[str, str] = {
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


@functools.lru_cache(maxsize=4)
def load_domain_framework(track: TrackKind) -> dict[str, Any]:
    """Load and cache the curriculum framework JSON from data/domains/.

    Callers MUST treat the returned dict as read-only (never mutate in place).
    """
    path = DOMAINS_DIR / f"{track}.json"
    if not path.is_file():
        raise ValueError(f"unknown_domain_track:{track}")
    return json.loads(path.read_text(encoding="utf-8"))


def node_title(node: dict[str, Any], lang: Literal["en", "vi"]) -> str:
    """Return the localized title for a domain framework course node."""
    return node.get("name_vi") or node["name"] if lang == "vi" else node["name"]


_node_title = node_title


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
        if (
            title
            and isinstance(est, (int, float))
            and not isinstance(est, bool)
            and est > 0
        ):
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


__all__ = [
    "COURSE_CODE_MAP",
    "DOMAINS_DIR",
    "ROOT",
    "ProficiencyLevel",
    "TrackKind",
    "_edge_reason",
    "_node_title",
    "_node_topics",
    "_resolve_goal_language",
    "_topic_graph_metadata",
    "load_domain_framework",
    "node_title",
    "node_topics",
    "resolve_goal_language",
    "tier_labels",
]

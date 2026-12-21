"""Pure domain logic for Mina's daily wellbeing cap, study triggers, and unlocks."""

from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from typing import Literal

DAILY_CHAT_LIMIT_MINUTES = 15
SESSION_GAP_MINUTES = 5

DAILY_LIMIT_REPLY = {
    "en": (
        "We’ve chatted for 15 minutes today. Take a breather, stretch a bit, "
        "and let’s pick up again tomorrow."
    ),
    "vi": (
        "Hôm nay tụi mình đã trò chuyện đủ 15 phút rồi nhé. Nghỉ ngơi một chút, "
        "vận động nhẹ nhàng rồi mai mình nói chuyện tiếp nha."
    ),
}


@dataclass(frozen=True)
class SceneDefinition:
    id: str
    buddy_title: str
    buddy_description: str
    girlfriend_title: str
    girlfriend_description: str
    buddy_title_vi: str
    buddy_description_vi: str
    girlfriend_title_vi: str
    girlfriend_description_vi: str


SCENES: tuple[SceneDefinition, ...] = (
    SceneDefinition(
        id="desk",
        buddy_title="Study Desk",
        buddy_description="Starting spot alongside your weekly roadmap.",
        girlfriend_title="Cozy Desk",
        girlfriend_description="Quiet desk check-ins while you start the week.",
        buddy_title_vi="Bàn học",
        buddy_description_vi="Điểm khởi đầu bên lộ trình hằng tuần của bạn.",
        girlfriend_title_vi="Góc bàn ấm áp",
        girlfriend_description_vi="Hỏi thăm nhẹ nhàng bên bàn học đầu tuần.",
    ),
    SceneDefinition(
        id="cafe",
        buddy_title="Campus Café Hangout",
        buddy_description="Unlocked after 5 completed topics or 1 milestone.",
        girlfriend_title="Coffee Date",
        girlfriend_description="Unlocked after 5 completed topics or 1 milestone.",
        buddy_title_vi="Quán cà phê trong trường",
        buddy_description_vi="Mở khi xong 5 chủ đề hoặc 1 cột mốc.",
        girlfriend_title_vi="Hẹn cà phê",
        girlfriend_description_vi="Mở khi xong 5 chủ đề hoặc 1 cột mốc.",
    ),
    SceneDefinition(
        id="picnic",
        buddy_title="Park Picnic",
        buddy_description="Unlocked with steady roadmap progress.",
        girlfriend_title="Movie Night",
        girlfriend_description="Unlocked with steady roadmap progress.",
        buddy_title_vi="Dã ngoại công viên",
        buddy_description_vi="Mở khi bạn tiến đều trên lộ trình.",
        girlfriend_title_vi="Tối xem phim",
        girlfriend_description_vi="Mở khi bạn tiến đều trên lộ trình.",
    ),
    SceneDefinition(
        id="exam_cheer",
        buddy_title="Exam Day Cheer",
        buddy_description="Unlocked as you clear major study checkpoints.",
        girlfriend_title="Festival Walk",
        girlfriend_description="Unlocked as you clear major study checkpoints.",
        buddy_title_vi="Cổ vũ ngày thi",
        buddy_description_vi="Mở khi bạn vượt qua các mốc học lớn.",
        girlfriend_title_vi="Dạo phố lễ hội",
        girlfriend_description_vi="Mở khi bạn vượt qua các mốc học lớn.",
    ),
    SceneDefinition(
        id="rooftop",
        buddy_title="Library Rooftop",
        buddy_description="Unlocked after completing most of your journey.",
        girlfriend_title="Stargazing",
        girlfriend_description="Unlocked after completing most of your journey.",
        buddy_title_vi="Sân thượng thư viện",
        buddy_description_vi="Mở khi bạn đi gần hết chặng đường.",
        girlfriend_title_vi="Ngắm sao",
        girlfriend_description_vi="Mở khi bạn đi gần hết chặng đường.",
    ),
)


def compute_daily_chat_minutes(timestamps: list[datetime]) -> float:
    """Estimate active daily chat minutes from sorted user message timestamps.

    Each isolated message or new burst after >5 minutes counts as 1.0 minute;
    messages within <=5 minutes of the previous message add the elapsed gap.
    """
    if not timestamps:
        return 0.0
    total = 1.0
    for prev, curr in pairwise(timestamps):
        gap_minutes = max(0.0, (curr - prev).total_seconds() / 60.0)
        if gap_minutes <= SESSION_GAP_MINUTES:
            total += gap_minutes
        else:
            total += 1.0
    return round(total, 1)


def daily_limit_reply(language: Literal["en", "vi"]) -> str:
    return DAILY_LIMIT_REPLY[language]


def compute_unlocks(
    done_nodes: int, done_milestones: int, mode: str, language: Literal["en", "vi"] = "en"
) -> dict:
    """Compute study-earned scene unlocks (Spec 12.6: 1 milestone or 5 done topics per unlock).

    ``done_nodes`` counts topics only; a milestone already earns a scene of its own."""
    safe_nodes = max(0, done_nodes)
    safe_milestones = max(0, done_milestones)
    unlocked_count = min(len(SCENES), 1 + safe_milestones + (safe_nodes // 5))
    next_unlock_nodes_remaining = (
        0 if unlocked_count >= len(SCENES) else 5 - (safe_nodes % 5)
    )
    tone = "girlfriend" if mode == "girlfriend" else "buddy"
    suffix = "_vi" if language == "vi" else ""
    scenes = [
        {
            "id": scene.id,
            "title": getattr(scene, f"{tone}_title{suffix}"),
            "description": getattr(scene, f"{tone}_description{suffix}"),
            "unlocked": idx < unlocked_count,
        }
        for idx, scene in enumerate(SCENES)
    ]
    return {
        "unlocked_count": unlocked_count,
        "total_scenes": len(SCENES),
        "done_nodes": safe_nodes,
        "done_milestones": safe_milestones,
        "next_unlock_nodes_remaining": next_unlock_nodes_remaining,
        "scenes": scenes,
    }


def compute_triggers(
    *,
    done_nodes_recent: int,
    recent_milestone_title: str | None,
    streak_days: int,
    missed_sessions_7d: int,
    daily_goal_met: bool,
    language: Literal["en", "vi"] = "en",
) -> list[dict]:
    """Build prioritized, grounded proactive study triggers for Mina."""
    vi = language == "vi"
    triggers: list[dict] = []
    if recent_milestone_title:
        triggers.append(
            {
                "kind": "milestone",
                "title": "Đã qua một cột mốc" if vi else "Milestone cleared",
                "message": (
                    f"Bạn đã hoàn thành “{recent_milestone_title}”, giỏi lắm! "
                    "Lộ trình của bạn đang tiến đều."
                    if vi
                    else f"Nice work completing “{recent_milestone_title}”! "
                    "You unlocked steady progress on your roadmap."
                ),
                "cta_page": "Roadmap",
            }
        )
    if streak_days >= 3:
        triggers.append(
            {
                "kind": "streak",
                "title": (
                    f"Chuỗi học {streak_days} ngày" if vi else f"{streak_days}-day study streak"
                ),
                "message": (
                    f"Bạn đã học đúng lịch {streak_days} ngày liên tiếp. Giữ nhịp này nhé!"
                    if vi
                    else f"You’ve stayed on schedule for {streak_days} days in a row. "
                    "Keep up the steady pace!"
                ),
                "cta_page": None,
            }
        )
    if done_nodes_recent > 0:
        unit = "topic" if done_nodes_recent == 1 else "topics"
        triggers.append(
            {
                "kind": "node_done",
                "title": "Đã ghi nhận tiến độ" if vi else "Progress recorded",
                "message": (
                    f"Bạn đã xong {done_nodes_recent} chủ đề trên lộ trình. "
                    "Nghỉ một chút hay trò chuyện nhé?"
                    if vi
                    else f"You wrapped up {done_nodes_recent} {unit} on your roadmap. "
                    "Ready for a quick breather or a chat?"
                ),
                "cta_page": "Roadmap",
            }
        )
    if missed_sessions_7d >= 2:
        triggers.append(
            {
                "kind": "checkin",
                "title": "Hỏi thăm nhẹ" if vi else "Gentle check-in",
                "message": (
                    "Tuần này có vài buổi học bị lỡ, không sao đâu. "
                    "Bạn muốn xem thử lịch điều chỉnh không?"
                    if vi
                    else "Looks like a couple of sessions slipped this week—no pressure at all. "
                    "Want to preview an adjusted plan in Schedule?"
                ),
                "cta_page": "Schedule",
            }
        )
    if daily_goal_met:
        triggers.append(
            {
                "kind": "daily_goal",
                "title": "Đạt mục tiêu hôm nay" if vi else "Daily goal reached",
                "message": (
                    "Bạn đã đạt mục tiêu học hôm nay. Nghỉ ngơi và cho mắt thư giãn nhé."
                    if vi
                    else "You hit today’s study goal. Take a well-deserved break and rest your eyes."
                ),
                "cta_page": None,
            }
        )
    return triggers

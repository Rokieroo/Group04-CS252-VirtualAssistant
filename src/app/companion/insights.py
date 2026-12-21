"""Deterministic learning-to-test behavioral insights for Schedule & Mina."""

from typing import Literal

from app.roadmap.gating import PASS_THRESHOLD_PCT

InsightTone = Literal["encourage", "nudge", "celebrate"]


def build_course_insight(
    *,
    course_id: str,
    current_week: int,
    total_stages: int,
    verified_passed_count: int,
    self_marked_count: int,
    remaining_to_pass_stage: int,
    avg_study_to_test_hours: float | None,
    last_test_score_pct: int | None,
    active_stage_title: str | None = None,
    last_test_stage_title: str | None = None,
) -> dict:
    """Compute grounded behavioral insight, in Vietnamese and English (#432), from live stage & attempt stats."""
    if last_test_score_pct is not None and last_test_score_pct >= PASS_THRESHOLD_PCT:
        tone: InsightTone = "celebrate"
    elif total_stages > 0 and verified_passed_count >= total_stages:
        tone = "celebrate"
    elif (
        (last_test_score_pct is not None and last_test_score_pct < PASS_THRESHOLD_PCT)
        or (avg_study_to_test_hours is not None and avg_study_to_test_hours >= 24)
        or (remaining_to_pass_stage > 0 and self_marked_count > verified_passed_count)
    ):
        tone = "nudge"
    else:
        tone = "encourage"

    clean_last = (last_test_stage_title or "").strip().rstrip(".")
    clean_active = (active_stage_title or "").strip().rstrip(".")
    tested_suffix = f" về {clean_last}" if clean_last else ""
    next_step_label = f"về {clean_active}" if clean_active else f"Tuần {current_week}"
    tested_en = f" on {clean_last}" if clean_last else ""
    next_step_en = clean_active if clean_active else f"Week {current_week}"
    if tone == "celebrate":
        if last_test_score_pct is not None:
            message_vi = (
                f"Tuyệt vời! Bạn đạt {last_test_score_pct}% ở bài test gần nhất{tested_suffix} "
                f"và đã vượt qua {verified_passed_count}/{total_stages} chặng. "
                f"Tiếp tục giữ nhịp độ này cho phần {next_step_label} nhé!"
            )
            message_en = (
                f"Great work! You scored {last_test_score_pct}% on your latest test{tested_en} "
                f"and have passed {verified_passed_count}/{total_stages} stages. "
                f"Keep this pace for {next_step_en}!"
            )
        else:
            message_vi = (
                f"Chúc mừng! Bạn đã hoàn thành {verified_passed_count}/{total_stages} chặng "
                f"của môn học (đang ở Tuần {current_week})."
            )
            message_en = (
                f"Congratulations! You have completed {verified_passed_count}/{total_stages} "
                f"stages of this course (now in Week {current_week})."
            )
    elif tone == "nudge":
        if last_test_score_pct is not None and last_test_score_pct < PASS_THRESHOLD_PCT:
            gap_note = (
                f" (trung bình {round(avg_study_to_test_hours)} giờ từ lúc mở tài liệu đến lần làm bài đầu tiên)"
                if avg_study_to_test_hours is not None
                else ""
            )
            gap_en = (
                f" (on average {round(avg_study_to_test_hours)} hours from opening the material to your first attempt)"
                if avg_study_to_test_hours is not None
                else ""
            )
            message_vi = (
                f"Bạn đạt {last_test_score_pct}% ở bài test gần nhất{tested_suffix}{gap_note}. "
                f"Ôn nhanh 25 phút phần trọng tâm {next_step_label} rồi làm lại "
                f"để đạt {PASS_THRESHOLD_PCT}% mở khóa chặng tiếp theo nhé!"
            )
            message_en = (
                f"You scored {last_test_score_pct}% on your latest test{tested_en}{gap_en}. "
                f"Spend 25 minutes reviewing the key points of {next_step_en}, then try again "
                f"to reach {PASS_THRESHOLD_PCT}% and unlock the next stage!"
            )
        elif self_marked_count > verified_passed_count and remaining_to_pass_stage > 0:
            message_vi = (
                f"Bạn đã tự đánh dấu {self_marked_count} chặng nhưng mới xác nhận qua test "
                f"{verified_passed_count}/{total_stages} chặng (còn {remaining_to_pass_stage} chặng cần vượt qua). "
                f"Làm nhanh bài test Tuần {current_week} để mở khóa tiếp nhé!"
            )
            message_en = (
                f"You marked {self_marked_count} stages as done but have passed the test for "
                f"{verified_passed_count}/{total_stages} ({remaining_to_pass_stage} still to pass). "
                f"Take the quick Week {current_week} test to keep unlocking!"
            )
        else:
            hours_text = (
                f"trung bình {avg_study_to_test_hours:.1f} giờ từ lúc mở tài liệu đến lần làm bài đầu tiên"
                if avg_study_to_test_hours is not None
                else "một thời gian sau khi mở tài liệu"
            )
            hours_en = (
                f"an average of {avg_study_to_test_hours:.1f} hours from opening the material to your first attempt"
                if avg_study_to_test_hours is not None
                else "a while after opening the material"
            )
            message_vi = (
                f"Khoảng cách {hours_text} ở Tuần {current_week} đang khá dài. "
                "Thử làm bài test ngắn của chặng để kiểm tra mức độ nắm bài nhé!"
            )
            message_en = (
                f"The gap of {hours_en} in Week {current_week} is getting long. "
                "Try the stage's short test to check how well you know it!"
            )
    else:
        message_vi = (
            f"Bạn đang ở Tuần {current_week} ({verified_passed_count}/{total_stages} chặng đã qua test). "
            "Học từng phần nhỏ và làm bài kiểm tra chặng để mở khóa lộ trình tiếp theo nhé!"
        )
        message_en = (
            f"You are in Week {current_week} ({verified_passed_count}/{total_stages} stages passed). "
            "Study in small steps and take each stage test to unlock the rest of your roadmap!"
        )

    return {
        "course_id": course_id,
        "current_week": current_week,
        "total_stages": total_stages,
        "verified_passed_count": verified_passed_count,
        "self_marked_count": self_marked_count,
        "remaining_to_pass_stage": remaining_to_pass_stage,
        "avg_study_to_test_hours": avg_study_to_test_hours,
        "last_test_score_pct": last_test_score_pct,
        "tone": tone,
        "provider": "offline",
        "fallback_reason": None,
        "message_vi": message_vi,
        "message_en": message_en,
    }

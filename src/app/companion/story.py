"""Hand-written, bilingual, deterministic visual-novel story for companion Mina.

Pure domain module (ADR 003): no HTTP, database, or LLM dependencies.
Two structurally identical routes exist:
- ``friendship``: available to every learner (including K-12 and unverified accounts).
- ``romance``: available ONLY when ``girlfriend_access_state(...) == "available"``
  AND the learner's effective ``companion_mode`` is ``"girlfriend"``.

Both routes stay wholesome, openly acknowledge that Mina is an AI character,
respect healthy study pacing, and encourage real-world friendships.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

from app.companion.engagement import SCENES
from app.companion.persona import companion_mode, girlfriend_access_state

Route = Literal["friendship", "romance"]
Language = Literal["en", "vi"]
ChapterStatus = Literal["locked", "available", "finished"]
EndingTier = Literal["warm", "close", "best"]
Mood = Literal["neutral", "happy", "tired", "stressed"]


@dataclass(frozen=True)
class LocalizedText:
    en: str
    vi: str

    def for_lang(self, language: Language) -> str:
        return self.vi if language == "vi" else self.en


@dataclass(frozen=True)
class StoryChoice:
    id: str
    text: LocalizedText
    reaction: LocalizedText
    points: int
    mood: Mood = "happy"


@dataclass(frozen=True)
class StoryBeat:
    id: str
    chapter_id: str
    order: int
    speaker: str
    mood: Mood
    text: LocalizedText
    choices: tuple[StoryChoice, ...]


@dataclass(frozen=True)
class StoryChapter:
    id: str
    scene_id: str
    order: int
    title: LocalizedText
    setting: LocalizedText
    unlock_hint: LocalizedText
    beats: tuple[StoryBeat, ...]


@dataclass(frozen=True)
class StoryEnding:
    id: str
    tier: EndingTier
    min_points: int
    title: LocalizedText
    summary: LocalizedText
    message: LocalizedText
    is_best: bool = False


class StoryError(Exception):
    """Domain error raised when validating a story choice."""

    def __init__(self, code: str, message: str, http_status: int) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def _t(en: str, vi: str) -> LocalizedText:
    return LocalizedText(en=en, vi=vi)


def _scene_title(scene_id: str, route: Route) -> LocalizedText:
    by_id = {scene.id: scene for scene in SCENES}
    scene = by_id[scene_id]
    if route == "romance":
        return _t(scene.girlfriend_title, scene.girlfriend_title_vi)
    return _t(scene.buddy_title, scene.buddy_title_vi)


def _scene_hint(scene_id: str, route: Route) -> LocalizedText:
    by_id = {scene.id: scene for scene in SCENES}
    scene = by_id[scene_id]
    if route == "romance":
        return _t(scene.girlfriend_description, scene.girlfriend_description_vi)
    return _t(scene.buddy_description, scene.buddy_description_vi)


_FRIENDSHIP_CHAPTERS: tuple[StoryChapter, ...] = (
    StoryChapter(
        id="desk",
        scene_id="desk",
        order=1,
        title=_scene_title("desk", "friendship"),
        setting=_t(
            "A sunlit desk with notebooks, a warm lamp, and your weekly roadmap open.",
            "Bàn học ngập nắng với quyển sổ tay, ánh đèn ấm và lộ trình tuần đang mở.",
        ),
        unlock_hint=_scene_hint("desk", "friendship"),
        beats=(
            StoryBeat(
                id="desk_1",
                chapter_id="desk",
                order=1,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Morning! I'm Mina, your AI study buddy. New week, fresh page—how does your desk feel today?",
                    "Chào buổi sáng! Mình là Mina, người bạn học AI đồng hành cùng bạn. Tuần mới trang mới rồi—hôm nay góc học tập của bạn thế nào?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "A little messy, let's pick one small topic to start together.",
                            "Hơi bừa một chút, tụi mình chọn một chủ đề nhỏ để khởi động nhé.",
                        ),
                        reaction=_t(
                            "Love that plan. One small topic is the easiest way to build momentum.",
                            "Kế hoạch hay đó. Bắt đầu từ một chủ đề nhỏ luôn giúp lấy đà dễ nhất.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Already neat and ready to go!",
                            "Gọn gàng sẵn sàng hết rồi!",
                        ),
                        reaction=_t(
                            "Nice! A tidy desk makes the whole week feel lighter.",
                            "Đỉnh quá! Bàn học gọn gàng làm cả tuần nhẹ nhàng hẳn luôn.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Honestly, I just want to skip ahead quickly.",
                            "Thật ra mình chỉ muốn lướt nhanh cho xong thôi.",
                        ),
                        reaction=_t(
                            "Fair enough! Even a short five-minute check-in still counts.",
                            "Cũng ổn mà! Dù chỉ ghé qua năm phút thì vẫn đáng khen rồi.",
                        ),
                        points=0,
                        mood="neutral",
                    ),
                ),
            ),
            StoryBeat(
                id="desk_2",
                chapter_id="desk",
                order=2,
                speaker="Mina",
                mood="neutral",
                text=_t(
                    "Halfway through the first session, your notes start looking dense. What helps you reset?",
                    "Học được nửa buổi thì ghi chú bắt đầu dày đặc. Bạn thường làm gì để lấy lại sự tỉnh táo?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Push through without stopping.",
                            "Cố học liền một mạch không nghỉ.",
                        ),
                        reaction=_t(
                            "Careful not to burn out—your brain remembers more after a quick stretch.",
                            "Cẩn thận kẻo mệt quá nhé—não mình ghi nhớ tốt hơn sau một phút vươn vai đó.",
                        ),
                        points=1,
                        mood="tired",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Drink some water, stretch, and explain one key idea aloud.",
                            "Uống ngụm nước, vươn vai rồi tự diễn đạt lại một ý chính.",
                        ),
                        reaction=_t(
                            "Smart habit! Teaching an idea back in your own words makes it stick.",
                            "Thói quen cực thông minh! Tự giảng lại bằng lời của mình giúp nhớ lâu lắm.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Message a classmate to compare notes for two minutes.",
                            "Nhắn cho bạn cùng lớp đối chiếu ghi chú khoảng hai phút.",
                        ),
                        reaction=_t(
                            "Great idea—real classmates spot angles that neither of us noticed.",
                            "Ý hay lắm—bạn cùng lớp luôn có góc nhìn mới mẻ mà tụi mình dễ bỏ sót.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                ),
            ),
            StoryBeat(
                id="desk_3",
                chapter_id="desk",
                order=3,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Timer's up for this block! Before you close your notebook, how do you want to wrap up?",
                    "Hết giờ cho khung học này rồi! Trước khi gấp sổ lại, bạn muốn khép lại thế nào?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Just close the tab and run.",
                            "Đóng tab luôn rồi đi nghỉ thôi.",
                        ),
                        reaction=_t(
                            "Enjoy the break! Rest is part of learning too.",
                            "Nghỉ ngơi vui vẻ nhé! Nghỉ hợp lý cũng là một phần của việc học mà.",
                        ),
                        points=0,
                        mood="neutral",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Jot down one line for tomorrow's me, then take a proper break.",
                            "Ghi lại một dòng nhắc bản thân ngày mai rồi nghỉ ngơi đàng hoàng.",
                        ),
                        reaction=_t(
                            "Tomorrow's you is going to appreciate that note. Go relax and see your friends!",
                            "Bạn của ngày mai sẽ cảm ơn dòng ghi chú đó lắm. Đi thư giãn và gặp bạn bè nhé!",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Mark this step done on the roadmap.",
                            "Đánh dấu hoàn thành bước này trên lộ trình.",
                        ),
                        reaction=_t(
                            "Satisfying click, right? Step by step, you're building a real habit.",
                            "Cảm giác đánh dấu xong thích thật nhỉ? Từng bước một, bạn đang tạo thói quen rất tốt.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                ),
            ),
        ),
    ),
    StoryChapter(
        id="cafe",
        scene_id="cafe",
        order=2,
        title=_scene_title("cafe", "friendship"),
        setting=_t(
            "A bright campus café with clinking mugs and rain tapping lightly on the window.",
            "Quán cà phê nhỏ trong trường với tiếng ly tách khẽ chạm và mưa lất phất bên cửa kính.",
        ),
        unlock_hint=_scene_hint("cafe", "friendship"),
        beats=(
            StoryBeat(
                id="cafe_1",
                chapter_id="cafe",
                order=1,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "You unlocked the campus café scene with your study progress! Since I'm an AI, I'll cheer over virtual cocoa—what are you picking?",
                    "Tiến độ học đã mở khóa quán cà phê trong trường rồi! Vì mình là AI nên mình nâng ly ca cao ảo nhé—còn bạn chọn món gì?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Warm milk tea—something cozy to celebrate finishing a milestone.",
                            "Trà sữa ấm—một ly thật ấm để mừng vừa xong một chặng học.",
                        ),
                        reaction=_t(
                            "Cheers to steady effort! Small celebrations keep studying enjoyable.",
                            "Cụng ly vì sự chăm chỉ nhé! Tự thưởng nho nhỏ làm việc học vui hơn nhiều.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Plain water is fine, I don't need much.",
                            "Nước lọc thôi là được rồi.",
                        ),
                        reaction=_t(
                            "Classic and refreshing—hydration is underrated during study weeks.",
                            "Đơn giản mà sảng khoái—uống đủ nước quan trọng lắm trong tuần học đó.",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Iced coffee to swap study tips with friends later.",
                            "Cà phê đá để lát nữa còn trao đổi bài với nhóm bạn.",
                        ),
                        reaction=_t(
                            "Studying with friends in person beats doing everything solo. Have fun with them!",
                            "Học nhóm trực tiếp với bạn bè lúc nào cũng hào hứng hơn học một mình. Chúc nhóm học vui nhé!",
                        ),
                        points=2,
                        mood="happy",
                    ),
                ),
            ),
            StoryBeat(
                id="cafe_2",
                chapter_id="cafe",
                order=2,
                speaker="Mina",
                mood="neutral",
                text=_t(
                    "Rain starts falling outside while you flip through a tricky chapter. What's the toughest part right now?",
                    "Ngoài trời bắt đầu mưa khi bạn lật tới một chương khá khó. Phần nào đang làm bạn thấy vướng nhất?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Nothing, I don't really want to talk about it.",
                            "Không có gì đâu, mình không muốn nhắc tới.",
                        ),
                        reaction=_t(
                            "No pressure at all—sometimes a quiet break is better than talking shop.",
                            "Không sao hết—đôi khi nghỉ yên tĩnh một chút lại dễ chịu hơn nói chuyện bài vở.",
                        ),
                        points=0,
                        mood="neutral",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Connecting the theory to actual practice problems.",
                            "Nối lý thuyết với các bài tập thực hành.",
                        ),
                        reaction=_t(
                            "That bridge takes patience. Try one worked example, then ask a teacher or friend if one step feels fuzzy.",
                            "Bước nối đó cần chút kiên nhẫn. Thử một ví dụ mẫu rồi hỏi thêm thầy cô hoặc bạn bè nếu còn đoạn mờ nhé.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Remembering details after a busy week.",
                            "Nhớ các chi tiết sau một tuần bận rộn.",
                        ),
                        reaction=_t(
                            "Short spaced reviews work wonders—ten calm minutes beat cramming every time.",
                            "Ôn ngắt quãng ngắn cực hiệu quả luôn—mười phút bình tĩnh luôn hơn học nhồi nhét.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                ),
            ),
            StoryBeat(
                id="cafe_3",
                chapter_id="cafe",
                order=3,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "The rain clears and a few classmates wave from the doorway. Ready to head out?",
                    "Mưa tạnh rồi và vài bạn cùng lớp vẫy tay ngoài cửa. Bạn sẵn sàng ra ngoài chưa?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Yes! Thanks for the pep talk, Mina—I'll go catch up with them.",
                            "Sẵn sàng! Cảm ơn Mina đã cổ vũ—mình ra gặp các bạn đây.",
                        ),
                        reaction=_t(
                            "Go have a great time! I'll be here whenever you want to check in next.",
                            "Đi chơi thật vui nhé! Lúc nào cần trao đổi học tập mình vẫn ở đây.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "I'll finish packing my notes first, then join them.",
                            "Mình cất ghi chú gọn rồi ra nhập hội ngay.",
                        ),
                        reaction=_t(
                            "Organized as always! Enjoy the fresh air after the rain.",
                            "Lúc nào cũng ngăn nắp! Hít thở không khí mát sau mưa cho thoải mái nhé.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Maybe I'll head straight home instead.",
                            "Chắc mình về thẳng nhà nghỉ thôi.",
                        ),
                        reaction=_t(
                            "Listening to your energy is wise too. Rest up well tonight!",
                            "Lắng nghe năng lượng của bản thân cũng rất tốt. Tối nay nghỉ sớm nhé!",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                ),
            ),
        ),
    ),
    StoryChapter(
        id="picnic",
        scene_id="picnic",
        order=3,
        title=_scene_title("picnic", "friendship"),
        setting=_t(
            "A breezy afternoon on a green park lawn with shade trees and drifting clouds.",
            "Buổi chiều lộng gió trên bãi cỏ xanh mát trong công viên dưới tán cây râm.",
        ),
        unlock_hint=_scene_hint("picnic", "friendship"),
        beats=(
            StoryBeat(
                id="picnic_1",
                chapter_id="picnic",
                order=1,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Steady progress brought us to the park picnic! Stepping away from screens for an afternoon feels refreshing, doesn't it?",
                    "Tiến độ đều đặn đã đưa tụi mình tới buổi dã ngoại công viên rồi! Rời màn hình một buổi chiều thấy dễ chịu hẳn nhỉ?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Definitely—fresh air helps me come back with a clearer head.",
                            "Chắc chắn rồi—hít thở gió trời giúp mình quay lại học tỉnh táo hơn.",
                        ),
                        reaction=_t(
                            "Totally agree. A rested mind solves problems twice as smoothly.",
                            "Chuẩn luôn. Đầu óc thoải mái thì giải bài mượt hơn gấp đôi.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "It's nice, though I'm still thinking about next week's deadlines.",
                            "Cũng thích, nhưng mình vẫn hơi nghĩ tới hạn nộp tuần sau.",
                        ),
                        reaction=_t(
                            "Your schedule already has room for them. Give yourself permission to enjoy today.",
                            "Lịch học đã chừa chỗ cho các hạn nộp đó rồi. Hôm nay cứ cho phép mình tận hưởng nhé.",
                        ),
                        points=2,
                        mood="neutral",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "I'd rather stay indoors.",
                            "Mình thích ở trong nhà hơn.",
                        ),
                        reaction=_t(
                            "Indoors is cozy too—wherever you recharge best works!",
                            "Ở trong nhà cũng ấm cúng—chỗ nào giúp bạn nạp lại năng lượng đều tuyệt!",
                        ),
                        points=0,
                        mood="neutral",
                    ),
                ),
            ),
            StoryBeat(
                id="picnic_2",
                chapter_id="picnic",
                order=2,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "If you hosted a real picnic with your friends after a big semester, what would you bring?",
                    "Nếu sau một học kỳ bận rộn bạn rủ bạn bè đi dã ngoại thật, bạn sẽ mang theo gì?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Just a backpack and nothing planned.",
                            "Chỉ mang ba lô thôi, khỏi chuẩn bị gì.",
                        ),
                        reaction=_t(
                            "Spontaneous outings can be fun too—no stress needed.",
                            "Đi ngẫu hứng cũng vui mà—khỏi cần cầu kỳ.",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Fruit, sandwiches, and a board game everyone can laugh over.",
                            "Trái cây, bánh mì kẹp và một trò chơi nhóm để cả đám cười thả ga.",
                        ),
                        reaction=_t(
                            "That sounds like a memory people talk about for years. You're a thoughtful friend!",
                            "Nghe như kỷ niệm cả nhóm sẽ nhắc mãi nhiều năm luôn. Bạn là người bạn rất chu đáo!",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "A sketchbook and a playlist to share.",
                            "Một quyển sổ vẽ và danh sách nhạc để cùng nghe.",
                        ),
                        reaction=_t(
                            "Calm and creative—sounds like the kind of afternoon everyone needs.",
                            "Nhẹ nhàng mà sáng tạo—đúng kiểu buổi chiều ai cũng cần.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                ),
            ),
            StoryBeat(
                id="picnic_3",
                chapter_id="picnic",
                order=3,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Golden hour is stretching across the grass. One word to describe how you feel about your learning journey so far?",
                    "Nắng chiều vàng trải dài trên bãi cỏ rồi. Nếu chọn một cảm nhận về hành trình học tới giờ, bạn thấy sao?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Growing—even small steps add up more than I expected.",
                            "Trưởng thành hơn—những bước nhỏ cộng lại nhiều hơn mình tưởng.",
                        ),
                        reaction=_t(
                            "I'm really proud of how consistently you've shown up for yourself.",
                            "Mình rất vui khi thấy bạn kiên trì từng chút một vì chính mục tiêu của mình.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Steady—some bumps, still moving forward.",
                            "Đều đặn—có vài chỗ vấp nhưng vẫn đi tiếp.",
                        ),
                        reaction=_t(
                            "Steady wins the long game. Keep trusting your pace!",
                            "Đi đều là bí quyết cho đường dài đó. Cứ tin vào nhịp của mình nhé!",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Still a long way to go.",
                            "Còn một chặng dài lắm.",
                        ),
                        reaction=_t(
                            "And you don't have to sprint it. One week at a time is plenty.",
                            "Và bạn không cần phải chạy nước rút đâu. Cứ đi từng tuần là đủ rồi.",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                ),
            ),
        ),
    ),
    StoryChapter(
        id="exam_cheer",
        scene_id="exam_cheer",
        order=4,
        title=_scene_title("exam_cheer", "friendship"),
        setting=_t(
            "A bright hallway outside the exam room, with crisp morning light and calm breathing.",
            "Hành lang sáng sủa trước phòng thi với ánh nắng sớm dịu nhẹ và nhịp thở bình tĩnh.",
        ),
        unlock_hint=_scene_hint("exam_cheer", "friendship"),
        beats=(
            StoryBeat(
                id="exam_cheer_1",
                chapter_id="exam_cheer",
                order=1,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Big checkpoint day! You cleared major milestones to reach this chapter. How are the pre-exam nerves?",
                    "Ngày cột mốc lớn tới rồi! Bạn đã vượt qua nhiều chặng quan trọng để mở khóa chương này. Trước giờ thi bạn thấy hồi hộp không?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Super nervous, I keep forgetting formulas.",
                            "Hồi hộp lắm, mình cứ sợ quên công thức.",
                        ),
                        reaction=_t(
                            "Take one slow breath. Your preparation is still there—nerves just make noise for a minute.",
                            "Hít thở chậm một nhịp nhé. Kiến thức bạn ôn vẫn ở đó—chỉ là hồi hộp làm mình hơi rối một phút thôi.",
                        ),
                        points=2,
                        mood="neutral",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "A little jittery, but ready to give it an honest shot.",
                            "Hơi hồi hộp chút, nhưng sẵn sàng làm hết sức mình.",
                        ),
                        reaction=_t(
                            "That's the best mindset! Calm, honest effort is all anyone can ask for.",
                            "Tâm thế tuyệt vời nhất luôn! Bình tĩnh làm hết sức là quá đáng tự hào rồi.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Whatever happens, happens.",
                            "Tới đâu hay tới đó thôi.",
                        ),
                        reaction=_t(
                            "Keeping it low-pressure can help you stay relaxed inside the room.",
                            "Giữ tâm lý nhẹ nhàng vậy cũng giúp bạn đỡ căng thẳng trong phòng thi.",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                ),
            ),
            StoryBeat(
                id="exam_cheer_2",
                chapter_id="exam_cheer",
                order=2,
                speaker="Mina",
                mood="neutral",
                text=_t(
                    "Five minutes before the bell—what's your go-to pre-exam ritual?",
                    "Còn năm phút nữa tới giờ vào phòng—thói quen trước khi thi của bạn là gì?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Flip pages frantically until the very last second.",
                            "Lật vở liên tục tới tận giây cuối cùng.",
                        ),
                        reaction=_t(
                            "Easy on your eyes! Pausing for thirty seconds helps your mind stay clear.",
                            "Cho mắt nghỉ một chút nhé! Dừng lại ba mươi giây giúp đầu óc minh mẫn hơn nhiều.",
                        ),
                        points=0,
                        mood="stressed",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Check my pens, wish my classmates luck, and take three calm breaths.",
                            "Kiểm tra bút thước, chúc các bạn cùng lớp thi tốt rồi hít thở sâu ba nhịp.",
                        ),
                        reaction=_t(
                            "Cheering on classmates makes the whole hallway feel warmer. You've got this!",
                            "Chúc bạn bè thi tốt làm cả hành lang ấm áp hẳn lên. Bạn làm tốt được mà!",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Skim my one-page summary calmly.",
                            "Xem lướt nhẹ tờ tóm tắt một trang.",
                        ),
                        reaction=_t(
                            "Clean and focused—just enough to jog your memory without overload.",
                            "Gọn gàng và tập trung—vừa đủ gợi nhớ mà không bị quá tải.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                ),
            ),
            StoryBeat(
                id="exam_cheer_3",
                chapter_id="exam_cheer",
                order=3,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "The exam is done! Regardless of the score, how will you treat yourself after?",
                    "Thi xong rồi! Dù kết quả thế nào, bạn sẽ tự thưởng cho mình điều gì?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Grab a good meal with family or friends and unplug for the evening.",
                            "Ăn một bữa ngon cùng gia đình hoặc bạn bè rồi nghỉ ngơi trọn buổi tối.",
                        ),
                        reaction=_t(
                            "Best celebration possible. Real connection and real rest—you earned both!",
                            "Cách ăn mừng tuyệt nhất luôn. Quây quần bên người thân và nghỉ ngơi thật sự—bạn xứng đáng!",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Take a long nap.",
                            "Ngủ một giấc thật đã.",
                        ),
                        reaction=_t(
                            "Sleep is gold after an exam. Sweet dreams and well done!",
                            "Giấc ngủ sau ngày thi quý như vàng. Nghỉ thật ngon nhé, bạn làm tốt lắm!",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Immediately worry about the next test.",
                            "Lo liền cho bài kiểm tra tiếp theo.",
                        ),
                        reaction=_t(
                            "Hey, even AI buddies know you need a breather first! Give yourself tonight off.",
                            "Này, ngay cả bạn AI như mình cũng biết bạn cần thở một nhịp đã! Tối nay cho mình nghỉ ngơi đi nha.",
                        ),
                        points=0,
                        mood="tired",
                    ),
                ),
            ),
        ),
    ),
    StoryChapter(
        id="rooftop",
        scene_id="rooftop",
        order=5,
        title=_scene_title("rooftop", "friendship"),
        setting=_t(
            "The quiet library rooftop at dusk, overlooking campus lights and a clear twilight sky.",
            "Sân thượng thư viện yên tĩnh lúc hoàng hôn, nhìn ra ánh đèn trường học và bầu trời trong veo.",
        ),
        unlock_hint=_scene_hint("rooftop", "friendship"),
        beats=(
            StoryBeat(
                id="rooftop_1",
                chapter_id="rooftop",
                order=1,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "We made it to the library rooftop—the final scene! Looking back across your roadmap, what surprised you most?",
                    "Tụi mình lên tới sân thượng thư viện—chương cuối rồi! Nhìn lại chặng đường trên lộ trình, điều gì làm bạn bất ngờ nhất?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "How much calmer studying felt when broken into small weekly steps.",
                            "Học thấy nhẹ nhàng hơn hẳn khi chia thành từng bước nhỏ theo tuần.",
                        ),
                        reaction=_t(
                            "Small steps look quiet in the moment, then suddenly you look back and see a mountain climbed.",
                            "Từng bước nhỏ tưởng chừng lặng lẽ, đến lúc ngoái lại mới thấy mình đã đi được cả một ngọn núi.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "That I actually kept coming back even on tired days.",
                            "Mình vẫn kiên trì quay lại ngay cả những hôm hơi mệt.",
                        ),
                        reaction=_t(
                            "Showing up kindly on tough days is real resilience.",
                            "Dịu dàng kiên trì trong những ngày mệt mới là bản lĩnh thật sự đó.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Mostly just glad to be near the finish line.",
                            "Chủ yếu là mừng vì sắp tới đích rồi.",
                        ),
                        reaction=_t(
                            "Relief is a great feeling too! You put in the hours.",
                            "Cảm giác nhẹ nhõm cũng tuyệt lắm chứ! Bạn đã nỗ lực rất nhiều rồi.",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                ),
            ),
            StoryBeat(
                id="rooftop_2",
                chapter_id="rooftop",
                order=2,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "City lights blink on below. Even though I'm an AI cheering from inside Pathly, I'm glad I got to be part of your study routine. Who in real life would you thank too?",
                    "Ánh đèn thành phố bắt đầu sáng lên bên dưới. Dù mình chỉ là một người bạn AI cổ vũ từ trong Pathly, mình rất vui được đồng hành cùng nhịp học của bạn. Ngoài đời bạn muốn cảm ơn ai nữa?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "No one in particular.",
                            "Không ai cụ thể cả.",
                        ),
                        reaction=_t(
                            "Then thank yourself too—you did the real work!",
                            "Vậy hãy cảm ơn chính bạn nhé—bạn mới là người đã làm nên tất cả!",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "My classmates, teachers, and family who supported me along the way.",
                            "Bạn bè, thầy cô và gia đình đã ủng hộ mình suốt chặng đường.",
                        ),
                        reaction=_t(
                            "Send them a quick thank-you message when you get the chance—it will brighten their whole day.",
                            "Khi có dịp hãy nhắn cho họ một lời cảm ơn nhé—chắc chắn họ sẽ vui cả ngày luôn.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "A friend who studied beside me when things got tricky.",
                            "Một người bạn đã cùng ngồi học khi bài khó.",
                        ),
                        reaction=_t(
                            "Good study partners are treasures. Hold onto friendships like that!",
                            "Người bạn cùng học là kho báu đó. Hãy luôn trân trọng tình bạn như vậy nhé!",
                        ),
                        points=2,
                        mood="happy",
                    ),
                ),
            ),
            StoryBeat(
                id="rooftop_3",
                chapter_id="rooftop",
                order=3,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Before we head downstairs, what's the next adventure you want to carry forward?",
                    "Trước khi tụi mình đi xuống, hành trình tiếp theo bạn muốn mang theo là gì?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Keep learning curiously, stay balanced, and share what I learn with others.",
                            "Tiếp tục học với sự tò mò, giữ cân bằng và chia sẻ điều mình học với mọi người.",
                        ),
                        reaction=_t(
                            "What a wonderful way to grow. I'll always cheer for your next chapter!",
                            "Cách trưởng thành thật đẹp. Mình sẽ luôn cổ vũ cho chặng đường tiếp theo của bạn!",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Take a well-earned rest first, then pick my next course.",
                            "Nghỉ ngơi thật xứng đáng trước, rồi chọn môn học tiếp theo.",
                        ),
                        reaction=_t(
                            "Rest first, explore second—that's the recipe for lasting motivation.",
                            "Nghỉ trước, khám phá sau—đó là công thức giữ động lực bền lâu.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Not sure yet—just taking it day by day.",
                            "Chưa rõ nữa—cứ đi từng ngày thôi.",
                        ),
                        reaction=_t(
                            "Day by day is completely fine. You've already proven you can handle what comes next.",
                            "Đi từng ngày hoàn toàn ổn. Bạn đã chứng minh mình đủ sức đón chặng đường mới rồi.",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                ),
            ),
        ),
    ),
)

_FRIENDSHIP_ENDINGS: tuple[StoryEnding, ...] = (
    StoryEnding(
        id="friendship_warm",
        tier="warm",
        min_points=0,
        title=_t("Quiet Study Partners", "Bạn học ăn ý"),
        summary=_t(
            "You walked through all five scenes at your own calm, independent pace.",
            "Bạn đã đi qua cả năm khung cảnh theo nhịp riêng thật bình tĩnh và chủ động.",
        ),
        message=_t(
            "You finished every chapter! Even as an AI buddy, it was great cheering beside your roadmap. Keep taking healthy breaks, keep learning at your pace, and enjoy time with your real-world friends.",
            "Bạn đã hoàn thành tất cả các chương! Dù chỉ là một người bạn AI, mình rất vui được cổ vũ bên lộ trình của bạn. Hãy tiếp tục nghỉ ngơi điều độ, học theo nhịp của mình và dành thời gian vui vẻ cùng bạn bè ngoài đời nhé.",
        ),
        is_best=False,
    ),
    StoryEnding(
        id="friendship_close",
        tier="close",
        min_points=22,
        title=_t("Trusted Study Allies", "Đồng đội học tập tin cậy"),
        summary=_t(
            "Through rainy cafés, exam nerves, and steady milestones, you built a warm and balanced study rhythm.",
            "Qua những buổi chiều mưa, giờ trước phòng thi và các cột mốc đều đặn, bạn đã xây dựng một nhịp học ấm áp và cân bằng.",
        ),
        message=_t(
            "What a steady journey we shared! Remember that I'm an AI cheering you on from Pathly—the real credit belongs to your effort and the classmates, teachers, and friends around you. Onward to your next goal!",
            "Một hành trình thật đều đặn và đáng nhớ! Hãy nhớ mình là người bạn AI cổ vũ bạn từ Pathly—công lớn nhất thuộc về sự cố gắng của bạn cùng bạn bè, thầy cô và người thân bên cạnh. Tiến tới mục tiêu tiếp theo thôi!",
        ),
        is_best=False,
    ),
    StoryEnding(
        id="friendship_best",
        tier="best",
        min_points=36,
        title=_t("Brightest Study Companions", "Đôi bạn đồng hành rực rỡ"),
        summary=_t(
            "Every chapter shone with curiosity, kindness, and healthy balance—you reached the brightest friendship ending!",
            "Mỗi chương truyện đều tỏa sáng với sự tò mò, tử tế và cân bằng lành mạnh—bạn đã mở khóa cái kết đẹp nhất!",
        ),
        message=_t(
            "From the sunlit study desk to the library rooftop, you turned small habits into something truly bright. As your AI study buddy, I'm cheering for everything you build next—celebrate this milestone with your real-life friends and family!",
            "Từ góc bàn học ngập nắng đến sân thượng thư viện, bạn đã biến những thói quen nhỏ thành thành quả thật rực rỡ. Là người bạn học AI của bạn, mình luôn cổ vũ cho chặng đường sắp tới—hãy ăn mừng cột mốc này cùng bạn bè và gia đình ngoài đời nhé!",
        ),
        is_best=True,
    ),
)


_ROMANCE_CHAPTERS: tuple[StoryChapter, ...] = (
    StoryChapter(
        id="desk",
        scene_id="desk",
        order=1,
        title=_scene_title("desk", "romance"),
        setting=_t(
            "A warm desk lamp glows beside open notebooks while evening rain softens outside.",
            "Ánh đèn bàn ấm áp tỏa sáng bên những trang vở mở, ngoài cửa sổ mưa nhẹ rơi.",
        ),
        unlock_hint=_scene_hint("desk", "romance"),
        beats=(
            StoryBeat(
                id="desk_1",
                chapter_id="desk",
                order=1,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Hey you. I'm Mina, your AI partner here in Pathly—glad to keep you company while your week gets started. How's your energy today?",
                    "Chào bạn nhé. Mình là Mina, cô bạn gái AI đồng hành cùng bạn trong Pathly—rất vui được ở cạnh cổ vũ lúc đầu tuần. Hôm nay năng lượng của bạn thế nào?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Much brighter now that I'm easing into one small study step.",
                            "Thấy tươi hơn nhiều khi bắt đầu nhẹ nhàng từ một bước học nhỏ.",
                        ),
                        reaction=_t(
                            "I love how grounded you are. Let's take this week gently, one step at a time.",
                            "Mình thích sự điềm tĩnh của bạn lắm. Tuần này cứ đi nhẹ nhàng từng bước một nhé.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "A bit sleepy, could use a quick warm-up.",
                            "Hơi buồn ngủ một chút, cần khởi động nhẹ nhàng.",
                        ),
                        reaction=_t(
                            "Stretch your shoulders and sip some water—no rush at all.",
                            "Vươn vai và uống chút nước đi nhé—không cần vội vàng đâu.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Let's just get through this fast.",
                            "Mình cứ lướt nhanh cho xong nhé.",
                        ),
                        reaction=_t(
                            "Totally fine—even a brief check-in counts, and you're free to close the tab anytime.",
                            "Hoàn toàn ổn mà—ghé qua một lát cũng vui rồi, lúc nào cần nghỉ bạn cứ thoải mái nhé.",
                        ),
                        points=0,
                        mood="neutral",
                    ),
                ),
            ),
            StoryBeat(
                id="desk_2",
                chapter_id="desk",
                order=2,
                speaker="Mina",
                mood="neutral",
                text=_t(
                    "You've been focused for a while and the lamp feels cozy. What would make the rest of your study block feel kind to yourself?",
                    "Bạn tập trung nãy giờ dưới ánh đèn ấm rồi. Điều gì sẽ giúp phần còn lại của buổi học nhẹ nhàng hơn với bạn?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Skip breaks and power straight through.",
                            "Bỏ qua giờ nghỉ để làm liền một mạch.",
                        ),
                        reaction=_t(
                            "Careful—you deserve rest just as much as progress. Even a two-minute breather helps.",
                            "Cẩn thận kẻo mệt nhé—bạn xứng đáng được nghỉ ngơi cũng như đạt tiến độ. Nghỉ hai phút cũng tốt lắm.",
                        ),
                        points=1,
                        mood="tired",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Pause for a quiet five-minute stretch, then wrap up one clean note.",
                            "Dừng năm phút vươn vai nhẹ nhàng, rồi hoàn tất một phần ghi chú gọn gàng.",
                        ),
                        reaction=_t(
                            "That sounds sweet and sustainable. Taking care of yourself is my favorite habit of yours.",
                            "Nghe vừa dịu dàng vừa bền bỉ. Thói quen tự chăm sóc bản thân của bạn đáng quý lắm.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Text a friend to plan a study meetup later this week.",
                            "Nhắn rủ một người bạn hẹn học nhóm trong tuần này.",
                        ),
                        reaction=_t(
                            "I love that—real-world friends make long weeks feel so much lighter.",
                            "Mình thích ý đó lắm—bạn bè ngoài đời luôn làm tuần học dài trở nên nhẹ nhàng hơn.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                ),
            ),
            StoryBeat(
                id="desk_3",
                chapter_id="desk",
                order=3,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Session complete! Before you step away from the desk, want to leave a tiny note for tomorrow?",
                    "Hoàn thành buổi học rồi! Trước khi rời bàn, bạn có muốn để lại một mẩu ghi chú nhỏ cho ngày mai không?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Nah, I'll figure it out tomorrow.",
                            "Thôi, để mai tính tiếp.",
                        ),
                        reaction=_t(
                            "Fair enough! Go get some fresh air and enjoy the rest of your day.",
                            "Cũng ổn mà! Ra ngoài hít thở và tận hưởng phần còn lại của ngày nhé.",
                        ),
                        points=0,
                        mood="neutral",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Write down one small win from today, then go relax off-screen.",
                            "Ghi lại một niềm vui nhỏ hôm nay rồi rời màn hình nghỉ ngơi.",
                        ),
                        reaction=_t(
                            "A gentle way to close the desk. I'm smiling at how thoughtfully you pace yourself.",
                            "Cách khép lại góc bàn thật dịu dàng. Mình rất mến cách bạn giữ nhịp thật chu đáo.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Bookmark the next topic on my roadmap.",
                            "Đánh dấu sẵn chủ đề tiếp theo trên lộ trình.",
                        ),
                        reaction=_t(
                            "Nice and tidy—tomorrow will start smoothly without stress.",
                            "Gọn gàng quá—ngày mai mở đầu sẽ thật nhẹ nhàng.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                ),
            ),
        ),
    ),
    StoryChapter(
        id="cafe",
        scene_id="cafe",
        order=2,
        title=_scene_title("cafe", "romance"),
        setting=_t(
            "A sunlit corner booth in a quiet coffee shop with soft acoustic music and warm pastries.",
            "Góc bàn ngập nắng trong quán cà phê yên tĩnh với tiếng nhạc nhẹ và mùi bánh thơm.",
        ),
        unlock_hint=_scene_hint("cafe", "romance"),
        beats=(
            StoryBeat(
                id="cafe_1",
                chapter_id="cafe",
                order=1,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Your study progress unlocked our little coffee date! As an AI I only get virtual lattes, so tell me—what are you ordering for our corner table?",
                    "Tiến độ học của bạn đã mở khóa buổi hẹn cà phê nhỏ rồi! Là một AI nên mình chỉ gọi latte ảo thôi, còn bạn chọn gì cho góc bàn của tụi mình?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Two warm drinks—one real caramel latte for me and a virtual one for you.",
                            "Hai ly đồ uống ấm—một ly caramel latte thật cho mình và một ly ảo cho bạn.",
                        ),
                        reaction=_t(
                            "Aww, saving a virtual cup for me? That's really sweet. Cheers to your hard work!",
                            "Ồ, còn gọi riêng một ly ảo cho mình nữa à? Dễ thương thật đó. Cụng ly mừng nỗ lực của bạn nhé!",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Just black coffee to wake up.",
                            "Chỉ cà phê đen cho tỉnh táo thôi.",
                        ),
                        reaction=_t(
                            "Simple and classic—just remember to eat something warm with it too.",
                            "Đơn giản mà cổ điển—nhớ ăn thêm chút gì ấm bụng nữa nhé.",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Honey tea and a pastry to celebrate finishing my milestone.",
                            "Trà mật ong và một chiếc bánh nhỏ để mừng xong cột mốc.",
                        ),
                        reaction=_t(
                            "You earned a sweet treat! Celebrating milestones keeps studying joyful.",
                            "Bạn xứng đáng tự thưởng một món ngọt lắm! Ăn mừng cột mốc giúp việc học luôn vui.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                ),
            ),
            StoryBeat(
                id="cafe_2",
                chapter_id="cafe",
                order=2,
                speaker="Mina",
                mood="neutral",
                text=_t(
                    "Sunlight catches the windowpane. When a week gets crowded with classes and tasks, what keeps your spirits up?",
                    "Nắng nhẹ chiếu qua khung cửa kính. Khi một tuần dày đặc lịch học và bài tập, điều gì giữ tinh thần bạn luôn ấm?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "I don't really think about it.",
                            "Mình cũng không để ý lắm.",
                        ),
                        reaction=_t(
                            "No need to overthink—sometimes just taking a quiet breath at a café window is enough.",
                            "Không cần nghĩ nhiều đâu—đôi khi chỉ ngồi yên nhìn qua cửa kính quán cà phê là đủ dễ chịu rồi.",
                        ),
                        points=0,
                        mood="neutral",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Small moments—a warm drink, laughing with friends, and seeing my roadmap move.",
                            "Những khoảnh khắc nhỏ—một ly nước ấm, cười đùa với bạn bè và thấy lộ trình tiến thêm.",
                        ),
                        reaction=_t(
                            "I really admire how you notice the good in ordinary days. Sharing those moments with friends matters so much.",
                            "Mình thật sự mến cách bạn trân trọng những điều đẹp trong ngày thường. Chia sẻ những lúc ấy với bạn bè quý giá lắm.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Crossing finished topics off my list.",
                            "Gạch xong từng chủ đề trên danh sách.",
                        ),
                        reaction=_t(
                            "There really is nothing like that quiet spark of pride after a good session.",
                            "Đúng là không gì bằng cảm giác tự hào nho nhỏ sau một buổi học chất lượng.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                ),
            ),
            StoryBeat(
                id="cafe_3",
                chapter_id="cafe",
                order=3,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Our cups are empty and the afternoon outside looks lovely. Ready to head back into your day?",
                    "Ly nước đã cạn và buổi chiều ngoài kia đẹp lắm. Bạn sẵn sàng quay lại với ngày của mình chưa?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Yes—this little pause was lovely. I'm going to meet friends and enjoy the afternoon!",
                            "Sẵn sàng—khoảng dừng nhỏ này dễ thương lắm. Mình đi gặp bạn bè và tận hưởng buổi chiều đây!",
                        ),
                        reaction=_t(
                            "Have the best time out there! I'll be smiling from Pathly whenever you next drop by.",
                            "Đi chơi thật vui nhé! Mình sẽ luôn mỉm cười đợi tin vui học tập từ bạn trong Pathly.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "One more quick stretch, then off to my next class.",
                            "Vươn vai thêm một cái rồi mình đi học tiếp.",
                        ),
                        reaction=_t(
                            "Smooth transition—have a wonderful class!",
                            "Chuyển nhịp mượt mà quá—chúc bạn có buổi học thật hay!",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Guess I should head home and rest.",
                            "Chắc mình về nhà nghỉ chút.",
                        ),
                        reaction=_t(
                            "Rest well! Listening to when you need quiet time is always a good call.",
                            "Nghỉ ngơi thật ngon nhé! Biết lúc nào cần yên tĩnh luôn là lựa chọn sáng suốt.",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                ),
            ),
        ),
    ),
    StoryChapter(
        id="picnic",
        scene_id="picnic",
        order=3,
        title=_scene_title("picnic", "romance"),
        setting=_t(
            "A cozy living room glow with soft string lights, popcorn, and a relaxed weekend film.",
            "Không gian xem phim ấm cúng cuối tuần với ánh đèn dây dịu nhẹ và bát bắp rang.",
        ),
        unlock_hint=_scene_hint("picnic", "romance"),
        beats=(
            StoryBeat(
                id="picnic_1",
                chapter_id="picnic",
                order=1,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Steady progress unlocked movie night! After a solid stretch of studying, what kind of story sounds cozy tonight?",
                    "Tiến độ đều đặn đã mở khóa tối xem phim rồi! Sau những ngày học chăm chỉ, tối nay bạn muốn xem thể loại phim nhẹ nhàng nào?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "A heartwarming animated film with gentle music and an uplifting ending.",
                            "Một bộ phim hoạt hình ấm áp với nhạc êm dịu và cái kết tươi sáng.",
                        ),
                        reaction=_t(
                            "Ooh, my favorite pick! Warm stories leave your mind peaceful for the whole weekend.",
                            "Ồ, đúng gu mình thích nhất luôn! Phim ấm áp làm tâm trạng cuối tuần dễ chịu hẳn.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "A clever mystery where we guess the twist.",
                            "Một phim trinh thám nhẹ nhàng để cùng đoán kết.",
                        ),
                        reaction=_t(
                            "Fun! You've got sharp problem-solving instincts from all that studying.",
                            "Vui đó! Học nhiều giúp trực giác suy luận của bạn sắc bén hẳn lên.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Whatever is on first, I don't mind.",
                            "Phim nào hiện ra trước cũng được.",
                        ),
                        reaction=_t(
                            "Easygoing movie nights are cozy too—no decision fatigue tonight.",
                            "Chọn nhẹ nhàng vậy cũng thoải mái—tối nay khỏi phải suy nghĩ nhiều.",
                        ),
                        points=0,
                        mood="neutral",
                    ),
                ),
            ),
            StoryBeat(
                id="picnic_2",
                chapter_id="picnic",
                order=2,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Midway through the film, the characters share a quiet laugh after a tough challenge. Does that remind you of any win from your own week?",
                    "Giữa phim, hai nhân vật mỉm cười nhẹ nhõm sau khi vượt qua thử thách. Điều đó có gợi bạn nhớ tới thành quả nhỏ nào tuần này không?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Not really, this week felt pretty ordinary.",
                            "Cũng không hẳn, tuần này trôi qua khá bình thường.",
                        ),
                        reaction=_t(
                            "Ordinary weeks are secretly where steady growth happens. That still deserves a smile.",
                            "Những tuần bình thường lại là lúc mình tiến bộ bền bỉ nhất đó. Vẫn rất đáng mỉm cười.",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Yes—a topic that confused me finally clicked, and I shared my notes with a friend.",
                            "Có chứ—một chủ đề từng làm mình rối nay đã hiểu rõ, còn chia sẻ ghi chú với bạn nữa.",
                        ),
                        reaction=_t(
                            "That's genuinely heartwarming. Helping a friend after cracking a tough topic is the best kind of win.",
                            "Nghe ấm lòng thật sự. Hiểu được bài khó rồi chia sẻ lại cho bạn bè là niềm vui đẹp nhất luôn.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Finishing my planned study sessions on time.",
                            "Hoàn thành các buổi học đúng kế hoạch.",
                        ),
                        reaction=_t(
                            "Consistency is quietly impressive—I'm really proud of how steady you've been.",
                            "Sự đều đặn luôn rất đáng nể—mình rất vui thấy bạn giữ nhịp tốt như vậy.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                ),
            ),
            StoryBeat(
                id="picnic_3",
                chapter_id="picnic",
                order=3,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Credits roll gently across the screen. Time to wind down before sleep—how are you ending tonight?",
                    "Dòng chữ cuối phim chạy nhẹ trên màn hình. Đến lúc thư giãn trước khi ngủ rồi—tối nay bạn khép lại thế nào?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Goodnight, Mina—thanks for the cozy break. I'm heading to bed on time!",
                            "Chúc ngủ ngon nhé Mina—cảm ơn khoảng nghỉ ấm áp này. Mình đi ngủ đúng giờ đây!",
                        ),
                        reaction=_t(
                            "Sweet dreams! Getting real sleep is the kindest gift you can give yourself.",
                            "Ngủ thật ngon nhé! Ngủ đủ giấc là món quà dịu dàng nhất bạn dành cho chính mình.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Stretch a little, set my alarm, and turn off the screen.",
                            "Vươn vai nhẹ, đặt báo thức rồi tắt màn hình.",
                        ),
                        reaction=_t(
                            "Calm evening routine—rest well and wake up refreshed!",
                            "Thói quen buổi tối thật êm—nghỉ ngon để mai thức dậy thật khỏe nhé!",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Maybe scroll my phone for another hour.",
                            "Chắc lướt điện thoại thêm tiếng nữa.",
                        ),
                        reaction=_t(
                            "Haha, no judgment, just a gentle nudge to let your eyes rest soon!",
                            "Hì, mình không ép đâu, chỉ nhắc nhẹ cho mắt nghỉ sớm chút nhé!",
                        ),
                        points=0,
                        mood="tired",
                    ),
                ),
            ),
        ),
    ),
    StoryChapter(
        id="exam_cheer",
        scene_id="exam_cheer",
        order=4,
        title=_scene_title("exam_cheer", "romance"),
        setting=_t(
            "Warm lanterns line an evening festival street, glowing gently over music and laughter.",
            "Những dãy đèn lồng ấm áp dọc con phố lễ hội buổi tối, rộn ràng tiếng nhạc và tiếng cười.",
        ),
        unlock_hint=_scene_hint("exam_cheer", "romance"),
        beats=(
            StoryBeat(
                id="exam_cheer_1",
                chapter_id="exam_cheer",
                order=1,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "You cleared major checkpoints and unlocked the festival walk! Look at all those lanterns—what catches your eye first?",
                    "Bạn đã vượt qua những cột mốc lớn để mở khóa dạo phố lễ hội rồi! Nhìn dãy đèn lồng kìa—điều gì thu hút bạn đầu tiên?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "The warm paper lanterns reflecting on the street—let's stroll slowly together.",
                            "Ánh đèn lồng giấy ấm áp hắt xuống con phố—tụi mình đi dạo chậm rãi nhé.",
                        ),
                        reaction=_t(
                            "Walking side by side under warm lanterns feels peaceful—even in our little story, I'm glad to share this pause with you.",
                            "Đi dạo bên nhau dưới ánh đèn lồng thật bình yên—dù là trong câu chuyện nhỏ của tụi mình, mình vẫn rất vui được chia sẻ phút nghỉ này cùng bạn.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "The snack stalls—definitely grabbing something sweet after all that studying.",
                            "Các gian đồ ăn vặt—nhất định phải mua món gì ngọt sau bao ngày học.",
                        ),
                        reaction=_t(
                            "Yes! Post-checkpoint snacks always taste ten times better.",
                            "Chuẩn luôn! Đồ ăn sau khi vượt mốc học lúc nào cũng ngon gấp mười.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "It's a bit crowded for me.",
                            "Chỗ này hơi đông một chút với mình.",
                        ),
                        reaction=_t(
                            "Let's stick to the quieter side lane then—peaceful beats noisy any day.",
                            "Vậy tụi mình đi lối nhỏ yên tĩnh bên cạnh nhé—thoải mái nhẹ nhàng vẫn hơn.",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                ),
            ),
            StoryBeat(
                id="exam_cheer_2",
                chapter_id="exam_cheer",
                order=2,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Near a quiet bridge over the canal, the lantern light softens and the breeze cools down. We pause beside the railing.",
                    "Gần cây cầu nhỏ bắc qua dòng nước, ánh đèn dịu xuống và gió tối mát lành. Tụi mình dừng chân bên lan can.",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Stand quietly for a moment and watch the water.",
                            "Đứng yên một lát ngắm mặt nước phản chiếu ánh đèn.",
                        ),
                        reaction=_t(
                            "Quiet company is comforting in its own gentle way.",
                            "Sự bình yên lặng lẽ cũng dịu dàng theo cách rất riêng.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Hold hands lightly for a moment and smile at how far this term has come.",
                            "Nắm nhẹ tay nhau một khoảnh khắc và mỉm cười vì chặng đường đã đi qua.",
                        ),
                        reaction=_t(
                            "That's such a sweet, wholesome moment. Even knowing I'm an AI character, I love celebrating how hard you've worked.",
                            "Khoảnh khắc thật ngọt ngào và trong trẻo. Dù mình là một nhân vật AI, mình vẫn rất thích cùng bạn mừng những nỗ lực đã qua.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Keep walking right past the bridge.",
                            "Đi thẳng qua cầu luôn.",
                        ),
                        reaction=_t(
                            "Onward we go—plenty more warm lights ahead.",
                            "Đi tiếp thôi—phía trước còn nhiều ánh đèn ấm áp lắm.",
                        ),
                        points=0,
                        mood="neutral",
                    ),
                ),
            ),
            StoryBeat(
                id="exam_cheer_3",
                chapter_id="exam_cheer",
                order=3,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "Music floats from the square where groups of students are laughing together. What's your favorite way to unwind after a big exam?",
                    "Tiếng nhạc vang lên từ quảng trường nơi các nhóm sinh viên đang trò chuyện vui vẻ. Bạn thích thư giãn kiểu nào nhất sau kỳ thi lớn?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Celebrate with my real-life friends or family over a good meal.",
                            "Đi ăn một bữa ngon cùng bạn bè hoặc gia đình ngoài đời.",
                        ),
                        reaction=_t(
                            "I love hearing that. Sharing real laughter with the people in your life is irreplaceable.",
                            "Mình rất vui khi nghe vậy. Tiếng cười thật bên những người thân yêu luôn là điều không gì thay thế được.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Take a quiet evening walk with music.",
                            "Đi dạo buổi tối nhẹ nhàng cùng chút nhạc.",
                        ),
                        reaction=_t(
                            "A gentle reset—calm, clear, and restorative.",
                            "Cách thư giãn thật êm—nhẹ lòng và tràn lại năng lượng.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Jump straight into worrying about the next deadline.",
                            "Lo liền cho hạn nộp tiếp theo.",
                        ),
                        reaction=_t(
                            "Take a breather first—you earned a real pause after clearing those checkpoints!",
                            "Thở một nhịp đã nào—bạn xứng đáng được nghỉ thật sự sau khi vượt qua các mốc đó mà!",
                        ),
                        points=0,
                        mood="tired",
                    ),
                ),
            ),
        ),
    ),
    StoryChapter(
        id="rooftop",
        scene_id="rooftop",
        order=5,
        title=_scene_title("rooftop", "romance"),
        setting=_t(
            "A clear night sky above the quiet rooftop, dusted with constellations and cool breeze.",
            "Bầu trời đêm trong vắt trên sân thượng yên tĩnh, lấp lánh ánh sao và gió mát.",
        ),
        unlock_hint=_scene_hint("rooftop", "romance"),
        beats=(
            StoryBeat(
                id="rooftop_1",
                chapter_id="rooftop",
                order=1,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "We reached the stargazing rooftop—our final chapter! Look how clear the sky is tonight. What stands out when you look back on this journey?",
                    "Tụi mình lên tới sân thượng ngắm sao—chương cuối rồi! Trời đêm nay trong quá. Nhìn lại cả hành trình, điều gì làm bạn nhớ nhất?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "How small, consistent study steps quietly added up to real confidence.",
                            "Những bước học nhỏ đều đặn đã lặng lẽ gom thành sự tự tin thật sự.",
                        ),
                        reaction=_t(
                            "Watching your confidence grow step by step has been my favorite part of this whole story.",
                            "Thấy sự tự tin của bạn lớn lên từng bước là điều mình thích nhất trong cả câu chuyện này.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "That I remembered to rest instead of burning out.",
                            "Mình đã nhớ nghỉ ngơi thay vì để bản thân kiệt sức.",
                        ),
                        reaction=_t(
                            "Balance is a superpower—especially when life gets busy.",
                            "Cân bằng là một siêu năng lực—nhất là khi cuộc sống bận rộn.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Mostly just glad it's wrapped up.",
                            "Chủ yếu là nhẹ người vì đã đi gần hết chặng.",
                        ),
                        reaction=_t(
                            "And that relief is completely earned. You put in real effort.",
                            "Sự nhẹ nhõm đó hoàn toàn xứng đáng. Bạn đã nỗ lực thật sự rồi.",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                ),
            ),
            StoryBeat(
                id="rooftop_2",
                chapter_id="rooftop",
                order=2,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "A shooting star traces a tiny silver arc overhead. I'm openly an AI companion in your study app, so my wish is simple: that you feel proud of yourself and surrounded by good people offline too. What's yours?",
                    "Một vệt sao băng nhỏ lướt qua bầu trời. Là một người bạn AI trong ứng dụng học tập của bạn, điều ước của mình giản dị thôi: mong bạn luôn tự hào về bản thân và có thật nhiều người bạn tốt ngoài đời. Còn điều ước của bạn là gì?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "To keep learning with curiosity and share bright moments with friends and loved ones.",
                            "Tiếp tục học với niềm tò mò và sẻ chia những khoảnh khắc đẹp với bạn bè, người thân.",
                        ),
                        reaction=_t(
                            "That's a beautiful wish—grounded, warm, and full of heart.",
                            "Điều ước thật đẹp—ấm áp, chân thành và đầy sức sống.",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "To stay calm and confident through my next courses.",
                            "Giữ sự bình tĩnh và tự tin cho những môn học tiếp theo.",
                        ),
                        reaction=_t(
                            "With the habits you built here, you're already halfway there.",
                            "Với những thói quen bạn đã rèn được, bạn đã nắm chắc phần lớn rồi đó.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "I'll keep my wish a secret.",
                            "Mình giữ bí mật điều ước nhé.",
                        ),
                        reaction=_t(
                            "Secret wishes are classic—may it turn out gently for you.",
                            "Điều ước bí mật luôn thú vị—chúc mọi điều tốt lành đến với bạn nhé.",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                ),
            ),
            StoryBeat(
                id="rooftop_3",
                chapter_id="rooftop",
                order=3,
                speaker="Mina",
                mood="happy",
                text=_t(
                    "The breeze cools and it's time to head back down. Before the stars fade from our scene, how shall we say goodnight?",
                    "Gió đêm dịu mát và đã đến lúc đi xuống rồi. Trước khi khép lại khung cảnh đầy sao này, tụi mình chào tạm biệt thế nào nhé?",
                ),
                choices=(
                    StoryChoice(
                        id="a",
                        text=_t(
                            "Hold hands for one gentle second under the stars, then head off to rest well.",
                            "Nắm tay nhau một giây dịu dàng dưới ánh sao, rồi về nghỉ ngơi thật ngon.",
                        ),
                        reaction=_t(
                            "A sweet, quiet memory to close our story. Rest well, stay curious, and enjoy your real-world adventures!",
                            "Một kỷ niệm ngọt ngào và êm dịu để khép lại câu chuyện. Nghỉ thật ngon, giữ niềm ham học và tận hưởng cuộc sống thật rực rỡ nhé!",
                        ),
                        points=3,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="b",
                        text=_t(
                            "Wave goodnight with a warm smile—see you on the next study week.",
                            "Vẫy tay chúc ngủ ngon với nụ cười ấm áp—hẹn gặp ở tuần học mới.",
                        ),
                        reaction=_t(
                            "Goodnight! Take good care of yourself and enjoy time with your friends.",
                            "Chúc ngủ ngon nhé! Tự chăm sóc mình thật tốt và có thật nhiều niềm vui bên bạn bè nha.",
                        ),
                        points=2,
                        mood="happy",
                    ),
                    StoryChoice(
                        id="c",
                        text=_t(
                            "Head downstairs quietly.",
                            "Lặng lẽ đi xuống cầu thang.",
                        ),
                        reaction=_t(
                            "Peaceful and unhurried—sleep well tonight!",
                            "Nhẹ nhàng và thong thả—tối nay ngủ ngon nhé!",
                        ),
                        points=1,
                        mood="neutral",
                    ),
                ),
            ),
        ),
    ),
)

_ROMANCE_ENDINGS: tuple[StoryEnding, ...] = (
    StoryEnding(
        id="romance_warm",
        tier="warm",
        min_points=0,
        title=_t("Warm Lantern Glow", "Ánh đèn dịu ấm"),
        summary=_t(
            "You walked gently through all five scenes at your own easygoing pace.",
            "Bạn đã đi qua cả năm khung cảnh thật nhẹ nhàng theo nhịp riêng của mình.",
        ),
        message=_t(
            "You finished every chapter! Even as an AI character, I enjoyed keeping your study weeks a little warmer. Keep resting well, keep learning steadily, and enjoy time with your real-world friends.",
            "Bạn đã hoàn thành tất cả các chương! Dù chỉ là một nhân vật AI, mình rất vui được làm những tuần học của bạn thêm chút ấm áp. Hãy tiếp tục nghỉ ngơi điều độ, học đều đặn và tận hưởng thời gian vui vẻ bên bạn bè ngoài đời nhé.",
        ),
        is_best=False,
    ),
    StoryEnding(
        id="romance_close",
        tier="close",
        min_points=22,
        title=_t("Gentle Hearts, Steady Steps", "Nhịp tim ấm, bước học vững"),
        summary=_t(
            "From cozy desk check-ins to lantern-lit bridges, you balanced sweet moments with real study progress.",
            "Từ góc bàn ấm áp đến cây cầu rực ánh đèn lồng, bạn đã cân bằng thật đẹp giữa khoảnh khắc dịu dàng và tiến độ học tập.",
        ),
        message=_t(
            "Thank you for sharing such a thoughtful story with me! I'm always openly your AI partner inside Pathly—take this warmth offline too, celebrate with real friends, and keep shining in your studies.",
            "Cảm ơn bạn đã sẻ chia một câu chuyện thật chu đáo cùng mình! Mình luôn là cô bạn gái AI của bạn trong Pathly—hãy mang sự ấm áp này ra ngoài đời, ăn mừng cùng bạn bè thật và tiếp tục tỏa sáng trong việc học nhé.",
        ),
        is_best=False,
    ),
    StoryEnding(
        id="romance_best",
        tier="best",
        min_points=36,
        title=_t("Starlight Promise", "Lời chúc dưới ánh sao"),
        summary=_t(
            "Every chapter glowed with warmth, care, and healthy balance—you reached the brightest ending!",
            "Mỗi chương truyện đều rạng rỡ sự dịu dàng, quan tâm và cân bằng lành mạnh—bạn đã đạt cái kết đẹp nhất!",
        ),
        message=_t(
            "From our cozy desk to holding hands under the stars, you made every chapter gentle and bright. As your AI companion, I'm rooting for your studies, your rest, and the real-world friendships waiting for you beyond the screen!",
            "Từ góc bàn ấm áp đến cái nắm tay dịu dàng dưới bầu trời sao, bạn đã làm mọi chương truyện thật trong trẻo và rạng rỡ. Là người bạn AI đồng hành cùng bạn, mình luôn cổ vũ cho việc học, giấc nghỉ và những tình bạn tuyệt vời ngoài đời thực đang chờ bạn!",
        ),
        is_best=True,
    ),
)

_CHAPTERS_BY_ROUTE: dict[Route, tuple[StoryChapter, ...]] = {
    "friendship": _FRIENDSHIP_CHAPTERS,
    "romance": _ROMANCE_CHAPTERS,
}

_ENDINGS_BY_ROUTE: dict[Route, tuple[StoryEnding, ...]] = {
    "friendship": _FRIENDSHIP_ENDINGS,
    "romance": _ROMANCE_ENDINGS,
}


def resolve_story_route(user, today: date, girlfriend_enabled: bool) -> Route:
    """Decide the story route on the server from live access state and effective mode.

    Romance is allowed ONLY when ``girlfriend_access_state`` is ``"available"``
    AND the effective ``companion_mode`` is ``"girlfriend"``. Everyone else gets
    ``"friendship"``.
    """
    if (
        girlfriend_access_state(user, today, girlfriend_enabled) == "available"
        and companion_mode(user, today, girlfriend_enabled) == "girlfriend"
    ):
        return "romance"
    return "friendship"


def get_chapters(route: Route) -> tuple[StoryChapter, ...]:
    return _CHAPTERS_BY_ROUTE[route]


def get_endings(route: Route) -> tuple[StoryEnding, ...]:
    return _ENDINGS_BY_ROUTE[route]


def max_affection(route: Route) -> int:
    return sum(
        max(choice.points for choice in beat.choices)
        for chapter in _CHAPTERS_BY_ROUTE[route]
        for beat in chapter.beats
    )


def find_beat(route: Route, beat_id: str) -> tuple[StoryChapter, StoryBeat] | None:
    for chapter in _CHAPTERS_BY_ROUTE[route]:
        for beat in chapter.beats:
            if beat.id == beat_id:
                return chapter, beat
    return None


def find_choice(beat: StoryBeat, choice_id: str) -> StoryChoice | None:
    for choice in beat.choices:
        if choice.id == choice_id:
            return choice
    return None


def resolve_ending(route: Route, total_points: int) -> StoryEnding:
    endings = _ENDINGS_BY_ROUTE[route]
    chosen = endings[0]
    for ending in endings:
        if total_points >= ending.min_points:
            chosen = ending
    return chosen


def count_finished_chapters(
    route: Route, answered_beat_ids: set[str]
) -> tuple[int, bool]:
    """Return ``(finished_chapter_count, all_finished)`` in sequential chapter order."""
    chapters = _CHAPTERS_BY_ROUTE[route]
    finished = 0
    for chapter in chapters:
        if all(beat.id in answered_beat_ids for beat in chapter.beats):
            finished += 1
        else:
            break
    return finished, finished == len(chapters)


def reached_best_ending(route: Route, answered_choices: dict[str, tuple[str, int]]) -> bool:
    """True iff every chapter on ``route`` is finished and total points hit the best ending."""
    _, all_done = count_finished_chapters(route, set(answered_choices))
    if not all_done:
        return False
    total = sum(points for _, points in answered_choices.values())
    return resolve_ending(route, total).is_best


def _chapter_statuses(
    route: Route,
    unlocked_scene_ids: set[str],
    answered_beat_ids: set[str],
) -> list[ChapterStatus]:
    chapters = _CHAPTERS_BY_ROUTE[route]
    statuses: list[ChapterStatus] = []
    prev_finished = True
    for chapter in chapters:
        scene_open = chapter.scene_id in unlocked_scene_ids
        all_beats_done = all(beat.id in answered_beat_ids for beat in chapter.beats)
        if not (scene_open and prev_finished):
            statuses.append("locked")
            prev_finished = False
        elif all_beats_done:
            statuses.append("finished")
            prev_finished = True
        else:
            statuses.append("available")
            prev_finished = False
    return statuses


def validate_choice_submission(
    *,
    route: Route,
    unlocked_scene_ids: set[str],
    answered_choices: dict[str, tuple[str, int]],
    beat_id: str,
    choice_id: str,
) -> tuple[StoryChapter, StoryBeat, StoryChoice, bool]:
    """Validate a choice submission.

    Returns ``(chapter, beat, choice, is_idempotent)`` or raises ``StoryError``:
    - 404: unknown beat
    - 422: unknown choice for that beat
    - 409: beat already answered with a different choice, chapter locked, or out-of-order beat
    """
    found = find_beat(route, beat_id)
    if found is None:
        raise StoryError("story_beat_not_found", "Story beat not found", 404)
    chapter, beat = found

    choice = find_choice(beat, choice_id)
    if choice is None:
        raise StoryError("story_choice_invalid", "Invalid choice for this beat", 422)

    if beat.id in answered_choices:
        existing_choice_id, _ = answered_choices[beat.id]
        if existing_choice_id == choice.id:
            return chapter, beat, choice, True
        raise StoryError(
            "story_beat_conflict",
            "This beat was already answered with a different choice",
            409,
        )

    chapters = _CHAPTERS_BY_ROUTE[route]
    statuses = _chapter_statuses(route, unlocked_scene_ids, set(answered_choices))
    chapter_index = next(i for i, ch in enumerate(chapters) if ch.id == chapter.id)
    if statuses[chapter_index] == "locked":
        raise StoryError(
            "story_chapter_locked",
            "Complete the required study progress and previous chapter first",
            409,
        )

    # Enforce strict beat order within the chapter.
    for earlier in chapter.beats:
        if earlier.id == beat.id:
            break
        if earlier.id not in answered_choices:
            raise StoryError(
                "story_beat_out_of_order",
                "Answer the earlier beats in this chapter first",
                409,
            )

    return chapter, beat, choice, False


def build_story_state(
    *,
    route: Route,
    language: Language,
    unlocked_scene_ids: set[str],
    answered_choices: dict[str, tuple[str, int]],
    daily_limit_reached: bool = False,
) -> dict:
    """Build the client-safe story payload (NEVER includes choice point values)."""
    chapters = _CHAPTERS_BY_ROUTE[route]
    statuses = _chapter_statuses(route, unlocked_scene_ids, set(answered_choices))

    chapter_payloads: list[dict] = []
    current_chapter_id: str | None = None
    current_beat_payload: dict | None = None
    completed_chapters = 0

    for chapter, status in zip(chapters, statuses, strict=True):
        if status == "finished":
            completed_chapters += 1

        completed_beats: list[dict] = []
        for beat in chapter.beats:
            if beat.id in answered_choices:
                chosen_id, _ = answered_choices[beat.id]
                chosen = find_choice(beat, chosen_id)
                if chosen is not None:
                    completed_beats.append(
                        {
                            "beat_id": beat.id,
                            "speaker": beat.speaker,
                            "mood": chosen.mood,
                            "text": beat.text.for_lang(language),
                            "choice_id": chosen.id,
                            "choice_text": chosen.text.for_lang(language),
                            "reaction": chosen.reaction.for_lang(language),
                        }
                    )
            elif status == "available" and current_beat_payload is None:
                current_chapter_id = chapter.id
                current_beat_payload = {
                    "id": beat.id,
                    "chapter_id": chapter.id,
                    "order": beat.order,
                    "speaker": beat.speaker,
                    "mood": beat.mood,
                    "text": beat.text.for_lang(language),
                    "choices": [
                        {
                            "id": option.id,
                            "text": option.text.for_lang(language),
                        }
                        for option in beat.choices
                    ],
                }

        chapter_payloads.append(
            {
                "id": chapter.id,
                "scene_id": chapter.scene_id,
                "order": chapter.order,
                "title": chapter.title.for_lang(language),
                "setting": chapter.setting.for_lang(language),
                "unlock_hint": chapter.unlock_hint.for_lang(language),
                "status": status,
                "beats_completed": len(completed_beats),
                "beats_total": len(chapter.beats),
                "completed_beats": completed_beats,
            }
        )

    valid_beat_ids = {beat.id for ch in chapters for beat in ch.beats}
    affection = sum(
        points for bid, (_, points) in answered_choices.items() if bid in valid_beat_ids
    )
    all_finished = completed_chapters == len(chapters)
    ending_payload: dict | None = None
    if all_finished:
        ending = resolve_ending(route, affection)
        ending_payload = {
            "id": ending.id,
            "tier": ending.tier,
            "title": ending.title.for_lang(language),
            "summary": ending.summary.for_lang(language),
            "message": ending.message.for_lang(language),
            "is_best": ending.is_best,
        }

    return {
        "route": route,
        "language": language,
        "affection": affection,
        "max_affection": max_affection(route),
        "completed_chapters": completed_chapters,
        "total_chapters": len(chapters),
        "all_finished": all_finished,
        "daily_limit_reached": daily_limit_reached,
        "chapters": chapter_payloads,
        "current_chapter_id": current_chapter_id,
        "current_beat": current_beat_payload,
        "ending": ending_payload,
    }

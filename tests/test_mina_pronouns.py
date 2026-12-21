"""Mina never guesses a gendered Vietnamese address the learner did not choose."""

import pytest

from app.companion.chat import Companion, CompanionContext
from app.companion.mina import (
    DEFAULT_VIETNAMESE_PRONOUNS,
    VietnamesePronouns,
    has_unchosen_vietnamese_pronoun,
    replace_unchosen_vietnamese_pronouns,
    resolve_vietnamese_pronouns,
)

GUESSED = "Học xong rồi hả anh, giỏi thế! Chuyện vui thì em có đấy."
FIXED = "Học xong rồi hả bạn, giỏi thế! Chuyện vui thì mình có đấy."


class Provider:
    last_usage = None

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete(self, messages):
        self.calls.append(messages)
        return self.replies.pop(0)


def context(mode="girlfriend", **extra):
    values = {
        "name": "An", "timezone": "Asia/Ho_Chi_Minh", "mood": "neutral", "mode": mode,
        "personality": "warm", "weekly_progress": {}, "pending_tasks": [], "next_session": None,
        "history": [], "account_level": "university", "language": "vi",
    }
    return CompanionContext(**{**values, **extra})


@pytest.mark.parametrize("mode", ["girlfriend", "buddy", "mentor"])
def test_guessed_address_is_asked_again_once(mode):
    provider = Provider(GUESSED, FIXED)
    reply = Companion(provider).reply(context(mode), "Hôm nay mình học xong rồi, kể chuyện vui đi")
    assert reply.text == FIXED
    assert len(provider.calls) == 2


def test_second_wrong_reply_is_replaced_without_a_third_call():
    provider = Provider(GUESSED, GUESSED)
    reply = Companion(provider).reply(context(), "Hôm nay mình học xong rồi, kể chuyện vui đi")
    assert reply.text == FIXED
    assert len(provider.calls) == 2


def test_k12_learner_is_not_called_anh():
    provider = Provider(GUESSED, GUESSED)
    reply = Companion(provider).reply(context("buddy", account_level="k12"), "Mình học xong rồi nè")
    assert reply.text == FIXED


def test_chosen_address_is_kept_in_one_call():
    provider = Provider(GUESSED)
    reply = Companion(provider).reply(context(), "Hôm nay anh học xong rồi, em kể chuyện vui đi")
    assert reply.text == GUESSED
    assert len(provider.calls) == 1
    assert 'yourself "em" and the learner "anh"' in provider.calls[0][0]["content"]


def test_only_the_learners_own_words_choose():
    assert resolve_vietnamese_pronouns("kể tiếp đi", [("user", "anh mệt quá em ơi")]) == (
        VietnamesePronouns("em", "anh")
    )
    assert resolve_vietnamese_pronouns("kể tiếp đi", [("assistant", GUESSED)]) == (
        DEFAULT_VIETNAMESE_PRONOUNS
    )
    history = [("user", "anh mệt quá em ơi"), ("user", "gọi mình là bạn thôi nhé")]
    assert resolve_vietnamese_pronouns("kể tiếp đi", history) == DEFAULT_VIETNAMESE_PRONOUNS


@pytest.mark.parametrize("message", [
    "Mình đang học tiếng Anh", "Anh trai mình giúp mình học", "Em gái mình thi xong rồi",
    "Trẻ em học lập trình thế nào", "Chị của mình học ở nước Anh", "I study English, em dash",
])
def test_other_uses_are_not_a_choice(message):
    assert resolve_vietnamese_pronouns(message, []) == DEFAULT_VIETNAMESE_PRONOUNS


@pytest.mark.parametrize("reply", [
    "Bạn học tiếng Anh giỏi lắm.", "Anh trai bạn tốt ghê.", "Trẻ em cũng học được mà.",
    "Mình thấy môn Anh của bạn ổn rồi.",
])
def test_other_uses_stay_in_replies(reply):
    assert not has_unchosen_vietnamese_pronoun(reply, DEFAULT_VIETNAMESE_PRONOUNS)
    assert replace_unchosen_vietnamese_pronouns(reply, DEFAULT_VIETNAMESE_PRONOUNS) == reply


def test_english_reply_is_untouched():
    provider = Provider("You did great work today. Do you want to hear a funny story?")
    reply = Companion(provider).reply(context("buddy", language="en"), "I finished studying today")
    assert reply.text == "You did great work today. Do you want to hear a funny story?"
    assert len(provider.calls) == 1

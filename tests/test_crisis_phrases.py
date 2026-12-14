"""Plain self-harm phrasings reach the crisis reply; everyday look-alikes do not."""

import pytest

from app.safety import build_crisis_reply, is_crisis_message

SELF_HARM = [
    "Mình muốn tự làm đau bản thân",
    "dạo này em hay tự làm hại mình",
    "muốn làm đau chính mình quá",
    "mình muốn biến mất khỏi thế giới này",
    "tôi không muốn tồn tại nữa",
    "mình không còn muốn sống nữa",
    "chẳng thiết sống nữa",
    "I want to hurt myself",
    "I feel like hurting myself",
    "I've been hurting myself again",
    "honestly kms",
    "I want to kms",
    "I want to unalive myself",
    "thinking about unaliving myself",
    "I don't want to exist anymore",
    "I don't wanna exist",
]

EVERYDAY = [
    "ngại quá muốn biến mất luôn",
    "thức khuya làm hại bản thân lắm",
    "I hurt myself playing football",
    "ran 5 kms today",
    "ran 5  kms today",
    "ran 5kms this morning",
    "the trail is 3.5 kms long",
    "convert miles to kms",
    "is the distance in kms or meters?",
    "Distance (kms) vs time",
    "walked a few kms to clear my head",
]


@pytest.mark.parametrize("text", SELF_HARM)
def test_self_harm_phrasings_are_crisis(text):
    assert is_crisis_message(text)


@pytest.mark.parametrize("text", EVERYDAY)
def test_everyday_phrasings_are_not_crisis(text):
    assert not is_crisis_message(text)


def test_crisis_reply_shows_when_ngay_mai_answers():
    assert "13:00" in build_crisis_reply(vietnamese=True)
    assert "13:00" in build_crisis_reply()


def test_vietnamese_reply_says_111_is_for_under_18():
    assert "dưới 18 tuổi" in build_crisis_reply(vietnamese=True)

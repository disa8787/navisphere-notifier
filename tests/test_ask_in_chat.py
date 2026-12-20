"""Бот спрашивает в Telegram и ждёт ответ.

Код из SMS или приложения набирает сам пользователь и присылает в чат — бот его
только передаёт в поле на странице. Капчу бот не решает: он просит сделать это
в браузере.
"""

import pytest

from navisphere.ask import TelegramQuestion, looks_like_code
from navisphere.errors import TelegramError


class FakeNotifier:
    def __init__(self, updates):
        self.sent = []
        self.updates = list(updates)
        self.offsets = []

    def send(self, text, **_kwargs):
        self.sent.append(text)

    def updates_since(self, offset, timeout_seconds=0):
        self.offsets.append(offset)
        return self.updates.pop(0) if self.updates else []


def message(text, update_id=1, chat_id="-100500", user="Иван"):
    return {"update_id": update_id,
            "message": {"text": text, "chat": {"id": chat_id}, "from": {"first_name": user}}}


def question(updates, **kwargs):
    notifier = FakeNotifier(updates)
    return TelegramQuestion(notifier=notifier, chat_id="-100500",
                            pause_seconds=0, timeout_seconds=5, **kwargs), notifier


# -------------------------------------------------------------------- ожидание

def test_the_answer_comes_back():
    asker, notifier = question([[message("123456")]])

    answer = asker.ask("Пришлите код")

    assert answer == "123456"
    assert "Пришлите код" in notifier.sent[0]


def test_old_messages_are_skipped():
    """Ответ на прошлый вопрос не должен сойти за ответ на этот."""
    asker, notifier = question([[], [message("654321", update_id=9)]], last_update_id=5)

    assert asker.ask("Код?") == "654321"
    assert notifier.offsets[0] == 6, "спрашиваем только то, что пришло после"


def test_messages_from_other_chats_are_ignored():
    asker, _ = question([[message("111", chat_id="-999"), message("222")]])

    assert asker.ask("Код?") == "222"


def test_silence_ends_with_nothing():
    asker, notifier = question([[], [], []])

    assert asker.ask("Код?") is None
    assert any("не дождал" in text.lower() for text in notifier.sent[1:]) is False, \
        "молчание — не повод писать ещё раз"


def test_the_command_prefix_is_stripped():
    asker, _ = question([[message("/code 445566")]])

    assert asker.ask("Код?") == "445566"


def test_telegram_outage_does_not_raise():
    class Broken(FakeNotifier):
        def updates_since(self, offset, timeout_seconds=0):
            raise TelegramError("сервис недоступен")

    asker = TelegramQuestion(notifier=Broken([]), chat_id="-100500",
                             pause_seconds=0, timeout_seconds=1)

    assert asker.ask("Код?") is None


# ------------------------------------------------------- что считается кодом

@pytest.mark.parametrize("text, expected", [
    ("123456", True),
    ("12 34 56", True),
    ("код 445566", True),
    ("Ok", False),
    ("", False),
    ("а я не знаю", False),
])
def test_code_is_recognised(text, expected):
    assert looks_like_code(text) is expected

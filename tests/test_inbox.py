"""Общая почта бота: сообщения читаются один раз, а сбои объясняются."""

from navisphere.errors import TelegramError
from navisphere.inbox import Inbox

CONFLICT = TelegramError(
    'Telegram getUpdates вернул HTTP 409: {"ok":false,"error_code":409,'
    '"description":"Conflict: terminated by other getUpdates request"}')


class Notifier:
    def __init__(self, replies):
        self.replies = list(replies)
        self.sent = []

    def send(self, text, **_kwargs):
        self.sent.append(text)

    def updates_since(self, offset, timeout_seconds=0):
        reply = self.replies.pop(0) if self.replies else []
        if isinstance(reply, Exception):
            raise reply
        return reply


def test_the_offset_moves_past_read_messages():
    notifier = Notifier([[{"update_id": 7, "message": {"text": "/menu"}}]])
    inbox = Inbox(notifier)

    assert len(inbox.updates_since()) == 1
    assert inbox.last_update_id == 7


def test_a_network_hiccup_is_quiet():
    notifier = Notifier([TelegramError("сеть моргнула")])

    assert Inbox(notifier).updates_since() == []
    assert notifier.sent == []


def test_a_second_copy_of_the_bot_is_reported_once():
    """Тот же токен на двух компьютерах: коды и команды уходят то туда, то сюда."""
    notifier = Notifier([CONFLICT, CONFLICT, CONFLICT])
    inbox = Inbox(notifier)

    for _ in range(3):
        assert inbox.updates_since() == []

    assert len(notifier.sent) == 1, "сказать один раз, а не каждые 25 секунд"
    assert "другом компьютере" in notifier.sent[0]

"""Общие правила в чате кнопками: вес, ставка, 🔥, тихие часы."""

import json

import pytest

from navisphere import rules_chat
from navisphere.rules_chat import CALLBACK_PREFIX, press, screen


@pytest.fixture
def search(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps({
        "filters": {"max_weight": 30000, "min_rate_per_mile": 0, "hot_rate_per_mile": 2.5},
        "sources": [{"slug": "ch", "name": "CH", "lanes": [{"name": "A → B"}]}],
    }), encoding="utf-8")
    return path


def filters(path):
    return json.loads(path.read_text(encoding="utf-8"))["filters"]


def test_the_screen_tells_the_current_rules(search):
    text = screen(search).text

    assert "Вес: до 30,000 lb" in text and "Ставка: любая" in text
    assert "🔥 выгодный: от $2.50/mi" in text and "Тихие часы: выкл" in text


def test_weight_and_rates_step_by_buttons(search):
    press(search, CALLBACK_PREFIX + "w:+")
    press(search, CALLBACK_PREFIX + "m:+")
    result = press(search, CALLBACK_PREFIX + "h:-")

    assert filters(search)["max_weight"] == 31000
    assert filters(search)["min_rate_per_mile"] == 0.1
    assert filters(search)["hot_rate_per_mile"] == 2.4
    assert "🔥" in result.note


def test_quiet_hours_switch_on_and_change_mode(search):
    on = press(search, CALLBACK_PREFIX + "q")
    press(search, CALLBACK_PREFIX + "Q")

    quiet = filters(search)["quiet"]
    assert quiet["enabled"] and quiet["mode"] == "silent"
    assert "Тихие часы: 22:00–07:00" in on.note


def test_rates_do_not_go_below_zero(search):
    press(search, CALLBACK_PREFIX + "m:-")

    assert filters(search)["min_rate_per_mile"] == 0


def test_every_button_fits_telegram_limits(search):
    for row in screen(search).markup["inline_keyboard"]:
        for button in row:
            assert len(button["callback_data"].encode("utf-8")) <= 64
    assert rules_chat.CALLBACK_PREFIX == "rl:"


def test_rules_work_from_the_chat(search, tmp_path):
    from navisphere.inbox import Inbox
    from navisphere.menu import BotCommands

    class Chat:
        def __init__(self):
            self.batches = [[{"update_id": 1, "message": {"text": "/rules",
                                                          "chat": {"id": "7"}}}],
                            [{"update_id": 2, "callback_query": {
                                "id": "q", "data": "rl:w:-",
                                "message": {"message_id": 9, "chat": {"id": "7"}}}}]]
            self.sent, self.edited, self.answers = [], [], []

        def send(self, text, **kwargs):
            self.sent.append({"text": text, **kwargs})

        def edit(self, message_id, text, **kwargs):
            self.edited.append(text)

        def answer_callback(self, _query_id, text=""):
            self.answers.append(text)

        def updates_since(self, _offset, timeout_seconds=0):
            return self.batches.pop(0) if self.batches else []

    chat = Chat()
    bot = BotCommands(inbox=Inbox(chat), chat_id="7", search_path=search,
                      status_path=tmp_path / "status.json")
    bot.poll()
    bot.poll()

    assert "Правила" in chat.sent[0]["text"]
    assert chat.answers == ["Вес до 29,000 lb"] and "29,000" in chat.edited[0]

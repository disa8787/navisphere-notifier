"""Пауза: уведомления молчат, а грузы всё равно запоминаются."""

import pytest

from navisphere.errors import ConfigError
from navisphere.pause import describe, expired, is_paused, parse_hours, pause, resume

NOW = 1_800_000_000.0


@pytest.mark.parametrize("text, hours", [
    ("", None), ("2", 2.0), ("2ч", 2.0), ("2h", 2.0), ("1.5", 1.5),
    ("30м", 0.5), ("30m", 0.5), ("30 мин", 0.5), ("90min", 1.5),
])
def test_durations_are_understood(text, hours):
    assert parse_hours(text) == hours


@pytest.mark.parametrize("text", ["завтра", "-2", "0", "999"])
def test_strange_durations_are_refused(text):
    with pytest.raises(ConfigError):
        parse_hours(text)


def test_a_pause_for_some_hours_ends_by_itself(tmp_path):
    path = tmp_path / "pause.json"

    pause(path, hours=2, now=NOW)

    assert is_paused(path, now=NOW + 3600)
    assert not is_paused(path, now=NOW + 3 * 3600)
    assert expired(path, now=NOW + 3 * 3600), "конец паузы надо заметить и объявить"


def test_a_pause_without_hours_lasts_until_resume(tmp_path):
    path = tmp_path / "pause.json"

    pause(path, hours=None, now=NOW)

    assert is_paused(path, now=NOW + 30 * 86400)
    assert not expired(path, now=NOW + 30 * 86400)
    assert "/resume" in describe(path, now=NOW)


def test_resume_ends_the_pause(tmp_path):
    path = tmp_path / "pause.json"
    pause(path, hours=None, now=NOW)

    assert resume(path) is True
    assert not is_paused(path, now=NOW)
    assert resume(path) is False, "второй раз снимать нечего"


def test_no_file_means_working(tmp_path):
    path = tmp_path / "pause.json"

    assert not is_paused(path, now=NOW)
    assert describe(path, now=NOW) == ""


def test_a_broken_file_does_not_silence_the_bot(tmp_path):
    """Лучше прислать лишнее, чем молчать из-за испорченного файла."""
    path = tmp_path / "pause.json"
    path.write_text("{сломано", encoding="utf-8")

    assert not is_paused(path, now=NOW)


# ------------------------------------------------------------ команды в чате

class Inbox:
    def __init__(self, texts):
        self.updates = [{"update_id": i + 1, "message": {"text": text, "chat": {"id": 42}}}
                        for i, text in enumerate(texts)]
        self.sent = []

    def updates_since(self, _offset, timeout_seconds=0):
        updates, self.updates = self.updates, []
        return updates

    def send(self, text, **_kwargs):
        self.sent.append(text)


def commands(tmp_path, texts):
    from navisphere.menu import BotCommands

    inbox = Inbox(texts)
    return BotCommands(inbox=inbox, chat_id="42", search_path=tmp_path / "search.json",
                       status_path=tmp_path / "status.json"), inbox


def test_pause_and_resume_from_the_chat(tmp_path):
    bot, inbox = commands(tmp_path, ["/pause 2ч"])

    bot.poll()

    assert is_paused(tmp_path / "pause.json")
    assert "⏸" in inbox.sent[-1]

    inbox.updates = [{"update_id": 9, "message": {"text": "/resume", "chat": {"id": 42}}}]
    bot.poll()

    assert not is_paused(tmp_path / "pause.json")
    assert "▶️" in inbox.sent[-1]


def test_a_bad_duration_gets_an_explanation(tmp_path):
    bot, inbox = commands(tmp_path, ["/pause когда-нибудь"])

    bot.poll()

    assert not is_paused(tmp_path / "pause.json")
    assert "/pause 2ч" in inbox.sent[-1]


def test_status_mentions_the_pause(tmp_path):
    pause(tmp_path / "pause.json", hours=None)
    (tmp_path / "status.json").write_text('{"at": 1, "total": 3}', encoding="utf-8")
    bot, inbox = commands(tmp_path, ["/status"])

    bot.poll()

    assert "пауз" in inbox.sent[-1].lower()

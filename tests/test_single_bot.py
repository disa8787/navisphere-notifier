"""Один бот на один токен: вторая копия выходит сразу и говорит почему."""

from __future__ import annotations

import pytest

from navisphere import guard, launcher, single_bot
from navisphere.app import supervisor as app_supervisor

READY_SEARCH = (
    '{"mode":"dom","find_loads_url":"https://x/find-loads","lanes":[{"name":"x"}],'
    '"dom":{"row_selector":"tr","field_selectors":{"a":".a","b":".b"}}}'
)
MINIMAL_ENV = "TELEGRAM_BOT_TOKEN=1:2\nTELEGRAM_CHAT_ID=42\n"


def test_the_lock_name_hides_the_token():
    name = single_bot.lock_name("123456:SECRET-token")
    assert "SECRET" not in name and "123456" not in name
    assert name == single_bot.lock_name(" 123456:SECRET-token ")
    assert name != single_bot.lock_name("other:token")


def test_only_one_copy_holds_the_real_lock():
    first = single_bot.claim("test-token-for-single-bot")
    try:
        assert first is not None
        assert single_bot.claim("test-token-for-single-bot") is None
        # Другой токен — другой бот, ему можно.
        other = single_bot.claim("another-test-token")
        assert other is not None
        other.release()
    finally:
        first.release()
    again = single_bot.claim("test-token-for-single-bot")
    assert again is not None
    again.release()


def test_a_broken_lock_does_not_stop_the_search():
    def broken(_name):
        raise OSError("нет прав")

    assert single_bot.claim("x", take=broken) is not None


@pytest.fixture
def ready(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(MINIMAL_ENV, encoding="utf-8")
    (tmp_path / "search.json").write_text(READY_SEARCH, encoding="utf-8")
    sent: list[str] = []
    monkeypatch.setattr(launcher.TelegramNotifier, "send", lambda _s, text, **_k: sent.append(text))
    monkeypatch.setattr(launcher, "cdp_version", lambda _port: {"Browser": "Chrome/152"})
    monkeypatch.setattr(launcher, "open_board_tabs", lambda *_a, **_k: [])
    return tmp_path, sent


def test_a_second_bot_on_the_same_token_does_not_start(ready, monkeypatch, capsys):
    root, sent = ready
    monkeypatch.setattr(launcher, "run_forever",
                        lambda *_a: pytest.fail("вторая копия не должна искать грузы"))
    holder = single_bot.claim("1:2")
    try:
        assert launcher.start(root) == guard.EXIT_BUSY
    finally:
        holder.release()
    out = capsys.readouterr().out
    assert "уже работает" in out
    assert sent == []                   # и в Telegram о «запуске» не пишет


def test_the_lock_is_let_go_when_the_bot_stops(ready, monkeypatch):
    root, _sent = ready
    monkeypatch.setattr(launcher, "run_forever", lambda *_a: 0)
    assert launcher.start(root) == 0
    assert launcher.start(root) == 0    # замок отпущен — второй запуск после первого идёт


def test_the_console_guard_does_not_restart_a_busy_bot():
    calls = []

    def run(_command, *, env):
        calls.append(env)
        return guard.EXIT_BUSY

    assert guard.supervise(run=run, sleep=lambda _s: pytest.fail("ждать нечего"),
                           say=lambda _t: None) == guard.EXIT_BUSY
    assert len(calls) == 1


class _Done:
    pid = None

    def __init__(self, code):
        self.code = code

    def wait(self):
        return self.code


def test_the_app_waits_while_another_bot_works_and_then_takes_over(tmp_path):
    codes = [guard.EXIT_BUSY, guard.EXIT_BUSY, 0]
    states = []
    waits = []

    def spawn(_env):
        return _Done(codes.pop(0))

    def wait(seconds):
        waits.append(seconds)
        return not codes            # движок вышел сам — окно закрывают

    supervisor = app_supervisor.Supervisor({}, tmp_path / "engine.log", on_state=states.append,
                                           spawn=spawn, wait=wait)
    supervisor.run()
    busy = [state for state in states if state.state == app_supervisor.WAITING]
    assert busy and "другая копия" in busy[0].note
    # Это не сбой: ждём обычные полминуты и в Telegram «перезапустился после сбоя» не пишем.
    assert waits[:2] == [app_supervisor.BUSY_DELAY_SECONDS] * 2
    assert all("код 76" not in state.note for state in states)

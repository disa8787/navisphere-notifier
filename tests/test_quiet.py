"""Тихие часы: ночью только 🔥 или ничего, утром — сводка пропущенного."""

from contextlib import contextmanager

import pytest

from navisphere import quiet, runner
from navisphere.config import Config
from navisphere.loads import Load
from navisphere.rules import QUIET_HOT_ONLY, QUIET_SILENT, QuietHours, Rules
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig, Sites)

HOT = Load(load_id="1", lane="A", rate="$3,000", miles="1,000", hot=True, source="ch",
           source_name="CH", url="https://ch.test/1", origin="Joliet, IL", destination="Dallas, TX")
PLAIN = Load(load_id="2", lane="A", rate="$1,500", miles="1,000", source="ch", source_name="CH",
             url="https://ch.test/2", origin="Joliet, IL", destination="Waco, TX")


def test_only_hot_loads_pass_in_hot_only_mode():
    to_send, held = quiet.hold([HOT, PLAIN], QUIET_HOT_ONLY)

    assert to_send == [HOT] and held == [PLAIN]


def test_nothing_passes_in_silent_mode():
    to_send, held = quiet.hold([HOT, PLAIN], QUIET_SILENT)

    assert to_send == [] and held == [HOT, PLAIN]


def test_the_morning_digest_lists_the_best_and_clears(tmp_path):
    path = tmp_path / "quiet_digest.json"
    quiet.keep(path, [PLAIN, HOT])

    text = quiet.digest(path)

    assert "2 груз" in text
    assert text.index("$3.00/mi") < text.index("$1.50/mi"), "лучшие по ставке за милю — сверху"
    assert "https://ch.test/1" in text
    assert quiet.digest(path) is None, "сводка приходит один раз"


def test_no_digest_when_nothing_was_held(tmp_path):
    assert quiet.digest(tmp_path / "quiet_digest.json") is None


# ----------------------------------------------------------- внутри цикла

def board():
    return SearchConfig(mode="graphql", find_loads_url="https://ch.test/find",
                        lanes=(Lane(name="A"),), api=ApiSettings(), dom=DomSettings(),
                        graphql=GraphQLSettings(url="https://ch.test/api", kind="ch"),
                        name="CH", slug="ch", url_match="ch.test")


class Notifier:
    def __init__(self):
        self.sent = []

    def send(self, text, **_kwargs):
        self.sent.append(text)


@pytest.fixture
def config(tmp_path, telegram_env):
    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    return config


@pytest.fixture
def wired(monkeypatch):
    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {})
    monkeypatch.setattr(runner, "_keep_tabs_for", lambda *_a: None)
    monkeypatch.setattr(runner, "SEND_PAUSE_SECONDS", 0)
    monkeypatch.setattr(runner, "_api_work",
                        lambda *_a, **_k: (lambda: [HOT, PLAIN]))


def sites(mode):
    return Sites(sources=(board(),), rules=Rules(quiet=QuietHours(enabled=True, mode=mode)))


def test_at_night_only_hot_loads_are_sent(config, wired, monkeypatch):
    monkeypatch.setattr(runner, "quiet_mode_now", lambda rules: QUIET_HOT_ONLY)
    notifier = Notifier()

    result = runner.poll_once(config, sites(QUIET_HOT_ONLY), notifier)

    assert result.sent == 1
    assert result.new == 1, "отложенный до утра — не «новый» в итоге цикла"
    assert any("$3,000" in text for text in notifier.sent)
    assert not any("$1,500" in text for text in notifier.sent)


def test_held_loads_come_as_a_digest_when_the_night_ends(config, wired, monkeypatch):
    monkeypatch.setattr(runner, "quiet_mode_now", lambda rules: QUIET_SILENT)
    notifier = Notifier()
    runner.poll_once(config, sites(QUIET_SILENT), notifier)
    assert notifier.sent == [], "ночью тихо"

    monkeypatch.setattr(runner, "quiet_mode_now", lambda rules: "")
    runner.poll_once(config, sites(QUIET_SILENT), notifier)

    assert len(notifier.sent) == 1 and "2 груз" in notifier.sent[0]


def test_a_load_held_for_the_morning_is_held_once_and_not_sent_again(config, wired,
                                                                     monkeypatch):
    """Выгодный ушёл, обычный отложен — запомнены оба: отложенный не копится в сводке
    каждый цикл и утром не приходит ещё раз отдельным сообщением."""
    monkeypatch.setattr(runner, "quiet_mode_now", lambda rules: QUIET_HOT_ONLY)
    notifier = Notifier()
    runner.poll_once(config, sites(QUIET_HOT_ONLY), notifier)
    runner.poll_once(config, sites(QUIET_HOT_ONLY), notifier)
    assert len(notifier.sent) == 1, "ночью — только выгодный, и один раз"

    monkeypatch.setattr(runner, "quiet_mode_now", lambda rules: "")
    runner.poll_once(config, sites(QUIET_HOT_ONLY), notifier)

    assert len(notifier.sent) == 2, "утром — только сводка"
    assert "1 груз" in notifier.sent[1]


def test_the_morning_digest_waits_if_telegram_is_down(config, wired, monkeypatch):
    """Сбой Telegram утром не теряет отложенное за ночь — сводка придёт следующим циклом."""
    monkeypatch.setattr(runner, "quiet_mode_now", lambda rules: QUIET_SILENT)
    runner.poll_once(config, sites(QUIET_SILENT), Notifier())
    monkeypatch.setattr(runner, "quiet_mode_now", lambda rules: "")

    class Down(Notifier):
        def send(self, text, **_kwargs):
            raise RuntimeError("Telegram недоступен")

    runner._morning_news(config, None, Down())
    later = Notifier()
    runner._morning_news(config, None, later)

    assert len(later.sent) == 1 and "2 груз" in later.sent[0]

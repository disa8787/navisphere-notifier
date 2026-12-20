"""Фоновые биржи читаются в своём темпе: дочиталась — сразу снова, цикла не ждёт.

Раньше быстрая биржа (CH — 0,6 с) ждала конца цикла, а цикл — Uber и самую медленную
биржу: каждую читали раз в ~3 секунды. Теперь между чтениями биржи — около секунды.
"""

import threading
import time
from contextlib import contextmanager

import pytest

from navisphere import runner
from navisphere.config import Config
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig, Sites)

URL = ("https://www.navispherecarrier.com/find-loads/single?originCity=Dallas"
       "&originStateProvinceCode=TX&destinationCity=Mundelein&destinationStateProvinceCode=IL")


def ch(**extra):
    base = dict(mode="graphql", find_loads_url="https://www.navispherecarrier.com/find-loads",
                lanes=(Lane(name="Dallas → Mundelein", url=URL),), api=ApiSettings(),
                dom=DomSettings(),
                graphql=GraphQLSettings(url="https://api.test/search", kind="ch",
                                        capture="/search/"),
                name="C.H. Robinson", slug="ch", url_match="navispherecarrier.com")
    base.update(extra)
    return SearchConfig(**base)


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
def chain(monkeypatch):
    """Перезапуск включён, а «через секунду» — сразу: тесту незачем ждать."""
    monkeypatch.setattr(runner, "CHAIN_ENABLED", True)
    monkeypatch.setattr(runner, "BOARD_GAP_SECONDS", 0.2)   # быстрый темп — тест не ждёт секунды
    started = []

    def later(delay, action):
        started.append(delay)
        timer = threading.Timer(delay, action)
        timer.daemon = True
        timer.start()

    monkeypatch.setattr(runner, "_later", later)
    monkeypatch.setattr(runner, "cached_headers", lambda _source: {"authorization": "t"})
    monkeypatch.setattr(runner, "cached_side_headers", lambda _source: {})
    runner.PACER.clear()
    yield started
    runner._set_post(None)              # останавливает цепочку
    time.sleep(0.2)
    with runner._INFLIGHT_LOCK:
        runner._INFLIGHT.clear()
        runner._LATEST.clear()


def wait_for(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def fake_board(monkeypatch, reads):
    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    def post(*_args, **_kwargs):
        reads.append(time.monotonic())
        return {"results": [{"number": 7, "originCity": "Dallas",
                             "originStateProvinceCode": "TX"}]}

    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {"authorization": "t"})
    monkeypatch.setattr(runner, "side_headers", lambda *_a: {})
    monkeypatch.setattr(runner, "post_json", post)


def test_a_background_board_reads_again_without_waiting_for_the_cycle(config, monkeypatch,
                                                                      chain):
    reads = []
    fake_board(monkeypatch, reads)

    runner.poll_once(config, Sites(sources=(ch(),)), Notifier())

    assert wait_for(lambda: len(reads) >= 3), "биржа читается дальше сама, без нового цикла"
    assert chain and all(delay <= runner.BOARD_GAP_SECONDS + runner.CHAIN_SLACK_SECONDS
                         for delay in chain), "следующее чтение — через темп биржи, не позже"


def test_without_a_fresh_login_the_board_waits_for_the_cycle(config, monkeypatch, chain):
    reads = []
    fake_board(monkeypatch, reads)
    monkeypatch.setattr(runner, "cached_headers", lambda _source: None)

    runner.poll_once(config, Sites(sources=(ch(),)), Notifier())
    time.sleep(0.3)

    assert len(reads) == 1, "вход обновляет цикл: ему нужен браузер"


def test_a_resting_board_is_not_restarted(config, monkeypatch, chain):
    reads = []
    fake_board(monkeypatch, reads)

    runner.poll_once(config, Sites(sources=(ch(),)), Notifier())
    wait_for(lambda: len(reads) >= 2)
    runner.PACER.slowed("ch")               # сайт попросил реже
    count = len(reads)
    time.sleep(0.3)

    assert len(reads) <= count + 1, "после 429 биржа отдыхает, а не читается дальше"


def test_a_board_with_a_long_own_interval_is_left_to_the_cycle(config, monkeypatch, chain):
    """Echo читается раз в 30 с — так и остаётся: его ведёт цикл, как раньше."""
    reads = []
    fake_board(monkeypatch, reads)

    runner.poll_once(config, Sites(sources=(ch(min_interval_seconds=30),)), Notifier())
    time.sleep(0.3)

    assert len(reads) == 1 and chain == []


def test_a_board_taken_out_of_the_settings_stops(config, monkeypatch, chain):
    reads = []
    fake_board(monkeypatch, reads)
    runner.poll_once(config, Sites(sources=(ch(),)), Notifier())
    wait_for(lambda: len(reads) >= 2)

    with runner._INFLIGHT_LOCK:
        runner._LATEST.clear()              # так цикл видит снятую биржу
    time.sleep(0.2)
    count = len(reads)
    time.sleep(0.3)

    assert len(reads) <= count + 1


def test_the_cycle_does_not_wait_for_a_board_restarted_on_its_own(config, monkeypatch, chain):
    slow = threading.Event()
    reads = []

    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    def post(*_args, **_kwargs):
        reads.append(1)
        if len(reads) > 1:
            slow.wait(3)                    # второе чтение — «медленное»
        return {"results": []}

    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {"authorization": "t"})
    monkeypatch.setattr(runner, "side_headers", lambda *_a: {})
    monkeypatch.setattr(runner, "post_json", post)

    runner.poll_once(config, Sites(sources=(ch(),)), Notifier())
    assert wait_for(lambda: len(reads) >= 2)
    started = time.monotonic()
    runner.poll_once(config, Sites(sources=(ch(),)), Notifier())
    took = time.monotonic() - started
    slow.set()

    assert took < 1.5, f"цикл ждал фоновое чтение {took:.1f} с"

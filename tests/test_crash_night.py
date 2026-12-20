"""Ночь 23.10.2026: игра съела память, Chrome бота упал, бот закрылся и не поднялся.

Отсюда: сторож перезапускает бота; нехватка памяти — объяснение, а не отчёт о
сбое; драйвер Playwright один на сеанс; разовые 5xx не останавливают биржу;
сбой getLoads у Arrive повторяется.
"""

from contextlib import contextmanager

import pytest

from navisphere import guard, launcher, runner, session
from navisphere.arrive import _loads_of_filter
from navisphere.config import Config
from navisphere.errors import FetchError, ManualInterventionRequired, RateLimited
from navisphere.loads import Load
from navisphere.memory import advice, is_low_memory
from navisphere.runner import PollResult, run_forever
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig, Sites)

PAGING_FILE = OSError(22, "Файл подкачки слишком мал для завершения операции", None, 1455)


# ------------------------------------------------------------------ сторож

def run_script(codes, seen_env=None):
    queue = list(codes)

    def run(_command, *, env):
        if seen_env is not None:
            seen_env.append(env.get(guard.RESTARTED_ENV, ""))
        return queue.pop(0)

    return run


def test_the_guard_brings_the_bot_back_after_a_crash():
    envs, said = [], []
    code = guard.supervise(run=run_script([3, 0xC0000005, 0], envs), sleep=lambda _s: None,
                           say=said.append)

    assert code == 0
    assert envs == ["", "код 3: аварийное закрытие Python — чаще всего от нехватки памяти",
                    "код 0xC0000005: сбой доступа к памяти"]
    assert len(said) == 2 and "Перезапускаю" in said[0]


@pytest.mark.parametrize("code", [guard.EXIT_OK, guard.EXIT_SETUP, guard.EXIT_MANUAL,
                                  guard.STATUS_CONTROL_C_EXIT])
def test_a_deliberate_stop_is_not_restarted(code):
    runs = []

    def run(_command, *, env):
        runs.append(1)
        return code

    assert guard.supervise(run=run, sleep=lambda _s: None, say=lambda _t: None) == code
    assert runs == [1]


def test_a_crash_loop_stops_instead_of_spinning():
    said = []
    code = guard.supervise(run=run_script([1] * 10), sleep=lambda _s: None, say=said.append,
                           now=lambda: 0.0)

    assert code == 1
    assert "слишком часто" in said[-1]


def test_the_worker_tells_the_guard_what_kind_of_stop_it_was(monkeypatch):
    monkeypatch.setattr(launcher, "start", lambda: runner.EXIT_MANUAL_ACTION)
    assert launcher._work() == guard.EXIT_MANUAL

    def boom():
        raise RuntimeError("неожиданно")

    monkeypatch.setattr(launcher, "start", boom)
    assert launcher._work() == 1, "неожиданная ошибка — перезапуск"


def test_after_a_restart_the_bot_says_why_in_telegram(monkeypatch):
    sent = []

    class Notifier:
        def send(self, text, **_kwargs):
            sent.append(text)

    monkeypatch.setenv(guard.RESTARTED_ENV, "код 3: аварийное закрытие Python")
    launcher.check_telegram(Notifier(), "-1")

    assert sent == ["🔄 Бот Navisphere перезапустился после сбоя (код 3: аварийное "
                    "закрытие Python) — работаю дальше."]


def test_a_browser_that_did_not_open_at_start_is_retried(monkeypatch, tmp_path):
    """После нехватки памяти Chrome может не открыться с первого раза — это не повод
    останавливать сторожа навсегда."""
    step = launcher.Step(ok=False, message="Chrome не открылся")
    assert launcher._fail(step, retry=True) == 1
    assert launcher._fail(step) == guard.EXIT_SETUP


# ------------------------------------------------------------------ нехватка памяти

def test_low_memory_is_recognised_also_when_wrapped():
    assert is_low_memory(PAGING_FILE)
    assert is_low_memory(MemoryError())
    try:
        try:
            raise PAGING_FILE
        except OSError as inner:
            raise FetchError("цикл не прошёл") from inner
    except FetchError as outer:
        assert is_low_memory(outer)
    assert not is_low_memory(OSError(2, "нет файла"))


def test_the_advice_names_who_ate_the_memory():
    text = advice([("deadlock.exe", 11.2), ("chrome.exe", 10.4)])
    assert "deadlock.exe — 11.2 ГБ" in text and "Виртуальная память" in text


class Notifier:
    def __init__(self):
        self.messages = []
        self.documents = []

    def send(self, text, **_kwargs):
        self.messages.append(text)

    def send_document(self, *args, **_kwargs):
        self.documents.append(args)


def test_low_memory_is_explained_once_and_the_bot_keeps_going(tmp_path, telegram_env,
                                                              monkeypatch):
    config = Config.load(tmp_path)
    outcomes = [PAGING_FILE, PAGING_FILE,
                PollResult(total=1, new=0, sent=0, seeded=False),
                ManualInterventionRequired("стоп")]

    def poll(*_args, **_kwargs):
        outcome = outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(runner, "poll_once", poll)
    monkeypatch.setattr(runner, "_wait_between_cycles", lambda *_a: None)
    monkeypatch.setattr(runner, "memory_advice", lambda: "закройте игру")
    dropped = []
    monkeypatch.setattr(runner, "drop_driver", lambda: dropped.append(1))
    notifier = Notifier()

    run_forever(config, None, notifier)

    memory = [text for text in notifier.messages if "кончается память" in text]
    assert len(memory) == 1 and "закройте игру" in memory[0]
    assert notifier.documents == [], "отчёт о сбое здесь не нужен"
    assert dropped == [1, 1]
    assert outcomes == [], "после нехватки памяти бот продолжил циклы"


# ------------------------------------------------------------------ драйвер Playwright

class FakeBrowser:
    def __init__(self):
        self.contexts = [type("Ctx", (), {"pages": [], "set_default_timeout":
                                          lambda self, _ms: None})()]

    def close(self):
        return None


class FakeDriver:
    started = 0

    def __init__(self, fail=False):
        self.fail = fail
        self.stopped = False
        driver = self

        class Chromium:
            def connect_over_cdp(self, _url, timeout):
                if driver.fail:
                    raise RuntimeError("Connection closed")
                return FakeBrowser()

        self.chromium = Chromium()

    def stop(self):
        self.stopped = True


@pytest.fixture
def fake_playwright(monkeypatch):
    drivers = []

    class Starter:
        def start(self):
            driver = FakeDriver(fail=bool(drivers) and False)
            drivers.append(driver)
            return driver

    monkeypatch.setattr(session, "sync_playwright", lambda: Starter())
    monkeypatch.setattr(session, "require_attached", lambda _port: None)
    session.drop_driver()
    yield drivers
    session.drop_driver()


def test_one_playwright_driver_serves_every_cycle(tmp_path, telegram_env, fake_playwright):
    config = Config.load(tmp_path)
    for _ in range(3):
        with session.attached_session(config):
            pass

    assert len(fake_playwright) == 1, "раньше процесс node запускался каждый цикл"


def test_a_dead_driver_is_replaced_next_cycle(tmp_path, telegram_env, fake_playwright):
    config = Config.load(tmp_path)
    with session.attached_session(config):
        pass
    fake_playwright[0].fail = True

    with pytest.raises(RuntimeError):
        with session.attached_session(config):
            pass
    with session.attached_session(config):
        pass

    assert fake_playwright[0].stopped and len(fake_playwright) == 2


# ------------------------------------------------------------------ разовые 5xx

def board(slug, lanes):
    return SearchConfig(mode="graphql", find_loads_url=f"https://{slug}.test/find",
                        lanes=tuple(Lane(name=name) for name in lanes), api=ApiSettings(),
                        dom=DomSettings(), graphql=GraphQLSettings(url=f"https://{slug}.test/g",
                                                                   kind=slug),
                        name=slug.upper(), slug=slug, url_match=f"{slug}.test")


@pytest.fixture
def cycle(monkeypatch):
    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [])

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {})
    monkeypatch.setattr(runner, "_keep_tabs_for", lambda *_a: None)


def lanes_failing(monkeypatch, broken):
    def work(source, _headers, _needs, **_kwargs):
        lane = source.lanes[0].name

        def run():
            if lane in broken:
                raise broken[lane]
            return [Load(load_id=lane, lane=lane)]
        return run

    monkeypatch.setattr(runner, "_api_work", work)


def test_one_cloudflare_522_does_not_stop_ch(tmp_path, telegram_env, cycle, monkeypatch):
    from navisphere.pacer import PACER

    lanes_failing(monkeypatch, {"A": RateLimited("search: сайт перегружен (HTTP 522)",
                                                 status=522)})
    result = runner.poll_once(Config.load(tmp_path), Sites(sources=(board("ch", "ABCDEF"),)),
                              object(), dry_run=True)

    assert result.total == 5 and result.failed == ()
    assert PACER.resting("ch") == 0, "CH читается дальше без паузы"


def test_a_429_on_one_direction_still_rests_the_board(tmp_path, telegram_env, cycle,
                                                      monkeypatch):
    from navisphere.pacer import PACER

    lanes_failing(monkeypatch, {"A": RateLimited("search: сайт просит реже (HTTP 429)")})
    runner.poll_once(Config.load(tmp_path), Sites(sources=(board("ch", "ABCDEF"),)),
                     object(), dry_run=True)

    assert PACER.resting("ch") > 0


@pytest.mark.parametrize("code", [520, 522, 524])
def test_cloudflare_origin_errors_mean_overloaded(code):
    import io
    import urllib.error

    from navisphere.graphql import post_json

    def opener(request, timeout):
        raise urllib.error.HTTPError(request.full_url, code, "CF", {}, io.BytesIO(b"<html>"))

    with pytest.raises(RateLimited) as caught:
        post_json("https://emerge.test/g", {}, {}, name="SpotLoads", opener=opener)
    assert caught.value.status == code


# ------------------------------------------------------------------ Arrive getLoads

class FlakyArrive:
    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = 0

    def ask(self, _query, _variables, *, name=""):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return {"getLoads": {"totalRecords": 1, "data": [{"LoadBoardId": 7}]}}


def test_arrive_null_get_loads_is_retried_once(monkeypatch):
    monkeypatch.setattr("navisphere.arrive.RETRY_PAUSE_SECONDS", 0)
    client = FlakyArrive([FetchError("getLoads: Cannot return null for non-nullable field "
                                     "Query.getLoads.")])

    assert _loads_of_filter(client, {}, 100) == [{"LoadBoardId": 7}]
    assert client.calls == 2


def test_other_arrive_errors_are_not_retried(monkeypatch):
    monkeypatch.setattr("navisphere.arrive.RETRY_PAUSE_SECONDS", 0)
    client = FlakyArrive([FetchError("getLoads: HTTP 500")])

    with pytest.raises(FetchError, match="HTTP 500"):
        _loads_of_filter(client, {}, 100)
    assert client.calls == 1

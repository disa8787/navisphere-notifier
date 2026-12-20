"""Груз вернулся на борд — приходит снова; медленная биржа не держит быстрые."""

import json
import threading
import time
from contextlib import contextmanager

import pytest

from navisphere import runner
from navisphere.config import Config
from navisphere.errors import FetchError
from navisphere.loads import Load
from navisphere.presence import PRESENCE, Presence, away_text
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig, Sites)

LANE = "Dallas, TX → Mundelein, IL"


def load(number, lane=LANE, source="ch"):
    return Load(load_id=number, origin="Dallas, TX", destination="Mundelein, IL",
                pickup_date=f"Oct {number}", lane=lane, source=source)


# ------------------------------------------------------------------ учёт присутствия

def test_a_load_that_was_gone_long_enough_counts_as_returned():
    seen = Presence()
    seen.update("ch", [LANE], [load("1")], now=0)
    seen.update("ch", [LANE], [], now=60)
    seen.update("ch", [LANE], [], now=120)

    assert seen.returned(load("1"), after=180, now=200) == 0, "отсутствовал меньше порога"
    assert seen.returned(load("1"), after=180, now=300) == 240


def test_a_single_miss_is_a_blink_not_a_disappearance():
    seen = Presence()
    seen.update("ch", [LANE], [load("1")], now=0)
    seen.update("ch", [LANE], [], now=60)

    assert seen.returned(load("1"), after=10, now=1000) == 0


def test_a_lane_that_was_not_read_says_nothing_about_its_loads():
    """Сбой чтения направления — не повод считать его грузы пропавшими."""
    seen = Presence()
    other = "Mundelein, IL → Dallas, TX"
    seen.update("ch", [LANE, other], [load("1"), load("2", lane=other)], now=0)
    for moment in (60, 120, 180):
        seen.update("ch", [other], [load("2", lane=other)], now=moment)   # LANE не прочитан

    assert seen.returned(load("1"), after=10, now=1000) == 0


def test_a_load_that_moved_to_another_lane_did_not_disappear():
    seen = Presence()
    other = "Mundelein, IL → Dallas, TX"
    seen.update("ch", [LANE, other], [load("1")], now=0)
    for moment in (60, 120):
        seen.update("ch", [LANE, other], [load("1", lane=other)], now=moment)

    assert seen.returned(load("1"), after=10, now=1000) == 0


def test_a_repost_with_a_new_number_is_recognised_by_its_route_and_dates():
    seen = Presence()
    first = load("1")
    seen.update("ch", [LANE], [first], now=0)
    seen.update("ch", [LANE], [], now=60)
    seen.update("ch", [LANE], [], now=120)
    renumbered = Load(load_id="999", origin=first.origin, destination=first.destination,
                      pickup_date=first.pickup_date, lane=LANE, source="ch")

    assert seen.returned(renumbered, after=60, now=300) > 0


def test_the_note_says_how_long_the_load_was_gone():
    assert away_text(12 * 60) == "Снова на борде — груза не было 12 мин"
    assert away_text(2 * 3600 + 5 * 60) == "Снова на борде — груза не было 2 ч 5 мин"


# ------------------------------------------------------------------ в цикле

def board(slug, lanes=(LANE,), **extra):
    return SearchConfig(mode="graphql", find_loads_url=f"https://{slug}.test/find",
                        lanes=tuple(Lane(name=name) for name in lanes), api=ApiSettings(),
                        dom=DomSettings(),
                        graphql=GraphQLSettings(url=f"https://{slug}.test/g", kind=slug),
                        name=slug.upper(), slug=slug, url_match=f"{slug}.test", **extra)


class Notifier:
    def __init__(self):
        self.sent = []

    def send(self, text, **_kwargs):
        self.sent.append(text)


@pytest.fixture
def config(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("REPOST_AFTER_MINUTES", "3")
    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    config.search_config_path.write_text(json.dumps({"sources": []}), encoding="utf-8")
    return config


@pytest.fixture
def boards(monkeypatch):
    """Выдача бирж по сценарию: слаг → список грузов (меняется между циклами)."""
    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    offer: dict[str, list] = {}
    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {})
    monkeypatch.setattr(runner, "_keep_tabs_for", lambda *_a: None)
    monkeypatch.setattr(runner, "SEND_PAUSE_SECONDS", 0)
    monkeypatch.setattr(runner, "_api_work",
                        lambda source, *_a, **_k: (lambda: list(offer[source.slug])))
    return offer


def test_a_load_removed_and_put_back_is_sent_again(config, boards, monkeypatch):
    clock = [1_000_000.0]
    monkeypatch.setattr("navisphere.presence.time.time", lambda: clock[0])
    sites = Sites(sources=(board("ch"),))
    notifier = Notifier()

    boards["ch"] = [load("514873219")]
    runner.poll_once(config, sites, notifier)               # впервые — пришёл
    for _ in range(3):                                       # сняли с борда на 6 минут
        clock[0] += 120
        boards["ch"] = []
        runner.poll_once(config, sites, notifier)
    clock[0] += 60
    boards["ch"] = [load("514873219")]
    result = runner.poll_once(config, sites, notifier)       # вернули — пришёл снова

    assert len(notifier.sent) == 2
    # Считаем от первого чтения, в котором груза уже не было.
    assert "♻️ <b>Снова на борде — груза не было 5 мин</b>" in notifier.sent[1]
    assert result.sent == 1


def test_a_load_that_just_stays_is_not_repeated(config, boards):
    sites = Sites(sources=(board("ch"),))
    notifier = Notifier()
    boards["ch"] = [load("514873219")]

    for _ in range(4):
        runner.poll_once(config, sites, notifier)

    assert len(notifier.sent) == 1


def test_a_returned_load_goes_to_autosend_too(config, boards, monkeypatch):
    from navisphere.gchat import set_autosend

    clock = [1_000_000.0]
    monkeypatch.setattr("navisphere.presence.time.time", lambda: clock[0])
    asked = []

    class Poster:
        def submit(self, load_id, *, auto=False, **_kwargs):
            asked.append(load_id)

    monkeypatch.setattr(runner, "_GCHAT", Poster())
    set_autosend(config.search_config_path, True)
    sites = Sites(sources=(board("ch"),))
    boards["ch"] = [load("514873219")]
    runner.poll_once(config, sites, Notifier())
    for _ in range(3):
        clock[0] += 120
        boards["ch"] = []
        runner.poll_once(config, sites, Notifier())
    boards["ch"] = [load("514873219")]
    runner.poll_once(config, sites, Notifier())

    assert asked == ["514873219", "514873219"]


# ------------------------------------------------------------------ медленная биржа

def test_a_slow_board_does_not_hold_up_the_fast_ones(config, monkeypatch):
    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    release = threading.Event()

    def work(source, *_a, **_k):
        def run():
            if source.slug == "echo":
                release.wait(10)
                return [load("e1", source="echo")]
            return [load("c1")]
        return run

    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {})
    monkeypatch.setattr(runner, "_keep_tabs_for", lambda *_a: None)
    monkeypatch.setattr(runner, "SEND_PAUSE_SECONDS", 0)
    monkeypatch.setattr(runner, "COLLECT_WAIT_SECONDS", 0.3)
    monkeypatch.setattr(runner, "_api_work", work)
    sites = Sites(sources=(board("ch"), board("echo")))
    notifier = Notifier()

    started = time.monotonic()
    first = runner.poll_once(config, sites, notifier)
    took = time.monotonic() - started

    assert took < 2, f"цикл ждал медленную биржу {took:.1f} с"
    assert first.sent == 1 and "ECHO" not in first.failed
    release.set()
    time.sleep(0.2)
    second = runner.poll_once(config, sites, notifier)
    assert second.sent == 1, "груз медленной биржи пришёл, как только она дочиталась"


def test_a_board_that_never_answers_is_reported(config, monkeypatch):
    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    never = threading.Event()
    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {})
    monkeypatch.setattr(runner, "_keep_tabs_for", lambda *_a: None)
    monkeypatch.setattr(runner, "COLLECT_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(runner, "INFLIGHT_LIMIT_SECONDS", 0.2)
    monkeypatch.setattr(runner, "_api_work",
                        lambda source, *_a, **_k: (lambda: never.wait(5) or []))
    sites = Sites(sources=(board("echo"), board("ch")))
    monkeypatch.setattr(runner, "_api_work",
                        lambda source, *_a, **_k: (lambda: (never.wait(5) and [])
                                                   if source.slug == "echo" else [load("c1")]))

    runner.poll_once(config, sites, Notifier())
    time.sleep(0.3)
    result = runner.poll_once(config, sites, Notifier())
    never.set()

    assert "ECHO" in result.failed and "не ответила" in result.reasons["ECHO"]


# ------------------------------------------------------------------ подключение и карточки

def test_one_chrome_connection_serves_many_cycles_and_is_renewed_when_broken(tmp_path,
                                                                             telegram_env,
                                                                             monkeypatch):
    from navisphere import session

    connects = []

    class Ping:
        def send(self, _method):
            return {}

    class Browser:
        def __init__(self):
            self.alive = True
            self.contexts = [type("Ctx", (), {"pages": [],
                                              "set_default_timeout": lambda self, _ms: None})()]

        def is_connected(self):
            return self.alive

        def new_browser_cdp_session(self):
            return Ping()

        def close(self):
            self.alive = False

    class Driver:
        class chromium:
            @staticmethod
            def connect_over_cdp(_url, timeout):
                connects.append(Browser())
                return connects[-1]

    monkeypatch.setattr(session, "_driver", lambda: Driver())
    monkeypatch.setattr(session, "require_attached", lambda _port: None)
    config = Config.load(tmp_path)

    for _ in range(3):
        with session.attached_session(config):
            pass
    assert len(connects) == 1, "раньше подключались каждый цикл"

    connects[0].alive = False                 # Chrome перезапустили
    with session.attached_session(config):
        pass
    assert len(connects) == 2


def test_cards_of_new_loads_are_read_side_by_side():
    from navisphere.cards import fill_in

    started = []
    lock = threading.Lock()

    def read(one):
        with lock:
            started.append(time.monotonic())
        time.sleep(0.2)
        return f"{one}+карточка"

    began = time.monotonic()
    result = fill_in(["a", "b", "c", "d"], [0, 2, 3], read)

    assert result == ["a+карточка", "b", "c+карточка", "d+карточка"]
    assert time.monotonic() - began < 0.5, "три карточки по 0.2 с — одновременно"


def test_a_board_known_to_be_slow_is_not_waited_for_at_all(config, monkeypatch):
    """Arrive обычно читается дольше, чем цикл готов ждать, — его и не ждём."""
    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    def work(source, *_a, **_k):
        def run():
            if source.slug == "arrive":
                time.sleep(0.6)
                return [load("a1", source="arrive")]
            return [load("c1")]
        return run

    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {})
    monkeypatch.setattr(runner, "_keep_tabs_for", lambda *_a: None)
    monkeypatch.setattr(runner, "COLLECT_WAIT_SECONDS", 0.4)
    monkeypatch.setattr(runner, "_api_work", work)
    sites = Sites(sources=(board("ch"), board("arrive")))

    runner.poll_once(config, sites, Notifier(), dry_run=True)      # узнали, что Arrive медленный
    time.sleep(0.7)
    runner.poll_once(config, sites, Notifier(), dry_run=True)      # дочитали прошлое чтение
    started = time.monotonic()
    runner.poll_once(config, sites, Notifier(), dry_run=True)
    assert time.monotonic() - started < 0.3, "медленную биржу цикл больше не ждёт"


def test_a_slow_board_that_finished_between_cycles_starts_again_at_once(config, monkeypatch):
    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    reads = []

    def work(source, *_a, **_k):
        def run():
            reads.append(source.slug)
            if source.slug == "arrive":
                time.sleep(0.3)
            return [load(f"{source.slug}-{len(reads)}", source=source.slug)]
        return run

    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {})
    monkeypatch.setattr(runner, "_keep_tabs_for", lambda *_a: None)
    monkeypatch.setattr(runner, "COLLECT_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(runner, "_api_work", work)
    sites = Sites(sources=(board("arrive"),))

    runner.poll_once(config, sites, Notifier(), dry_run=True)
    time.sleep(0.4)                                         # дочиталась между циклами
    second = runner.poll_once(config, sites, Notifier(), dry_run=True)

    assert second.total == 1, "прошлое чтение разобрано"
    assert reads.count("arrive") == 2, "и новое запущено в том же цикле"


# ------------------------------------------------------------------ сразу по биржам

@pytest.fixture
def quick(monkeypatch):
    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {})
    monkeypatch.setattr(runner, "_keep_tabs_for", lambda *_a: None)
    monkeypatch.setattr(runner, "SEND_PAUSE_SECONDS", 0)


def _until(check, seconds=3.0):
    deadline = time.monotonic() + seconds
    while not check() and time.monotonic() < deadline:
        time.sleep(0.01)
    return check()


def test_a_board_is_sent_as_soon_as_it_is_read_while_uber_still_reads(config, quick,
                                                                     monkeypatch):
    """CH прочитался за доли секунды — его груз уже в чате, пока Uber ещё читается."""
    notifier = Notifier()
    in_chat_while_uber_read = []

    def read_uber(*_a, **_k):
        _until(lambda: notifier.sent)
        in_chat_while_uber_read.extend(notifier.sent)
        return [load("u1", source="uber")]

    monkeypatch.setattr(runner, "_api_work", lambda *_a, **_k: (lambda: [load("c1")]))
    monkeypatch.setattr(runner, "_read_source", read_uber)
    sites = Sites(sources=(board("ch"), board("uber")))

    result = runner.poll_once(config, sites, notifier)

    assert len(in_chat_while_uber_read) == 1, "груз CH не ждал, пока дочитается Uber"
    assert result.sent == 2 and len(notifier.sent) == 2


def test_a_slow_board_sends_by_itself_without_waiting_for_the_next_cycle(config, quick,
                                                                        monkeypatch):
    release = threading.Event()

    def work(source, *_a, **_k):
        def run():
            if source.slug == "echo":
                release.wait(10)
                return [load("e1", source="echo")]
            return [load("c1")]
        return run

    monkeypatch.setattr(runner, "COLLECT_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(runner, "_api_work", work)
    notifier = Notifier()

    runner.poll_once(config, Sites(sources=(board("ch"), board("echo"))), notifier)
    assert len(notifier.sent) == 1
    release.set()

    assert _until(lambda: len(notifier.sent) == 2), "груз Echo пришёл, как только она дочиталась"


def test_boards_finishing_together_keep_each_others_memory(config, quick, monkeypatch):
    """Биржи разбираются в разных потоках — память о показанном одна, и ничего не теряется."""
    together = threading.Barrier(3, timeout=5)

    def work(source, *_a, **_k):
        def run():
            together.wait()
            return [load(f"{source.slug}{index}", source=source.slug) for index in range(3)]
        return run

    monkeypatch.setattr(runner, "_api_work", work)
    sites = Sites(sources=(board("ch"), board("emerge"), board("arrive")))
    notifier = Notifier()

    first = runner.poll_once(config, sites, notifier)
    together.reset()
    second = runner.poll_once(config, sites, notifier)

    assert first.sent == 9 and second.sent == 0, "показанное с каждой биржи запомнено"
    assert len(notifier.sent) == 9


def test_a_board_finishing_after_pause_was_pressed_stays_silent(config, quick, monkeypatch):
    """Паузу нажали между циклами — дочитавшаяся биржа запоминает грузы, но в чат не шлёт."""
    release = threading.Event()

    def work(source, *_a, **_k):
        def run():
            if source.slug == "echo":
                release.wait(10)
                return [load("e1", source="echo")]
            return []
        return run

    monkeypatch.setattr(runner, "COLLECT_WAIT_SECONDS", 0.1)
    monkeypatch.setattr(runner, "_api_work", work)
    notifier = Notifier()
    sites = Sites(sources=(board("ch"), board("echo")))
    runner.poll_once(config, sites, notifier)

    from navisphere.pause import pause

    pause(config.seen_store_path.with_name("pause.json"), hours=None)
    release.set()
    _until(lambda: not runner._is_reading("ECHO"))
    runner._DELIVERIES.wait(3)

    assert notifier.sent == [], "на паузе в чат ничего"
    assert "echo:id:e1" in runner.SeenStore.load(config.seen_store_path)


def test_telegram_failing_in_the_background_fails_the_cycle(config, quick, monkeypatch):
    """Фоновый разбор не глушит сбой Telegram: цикл сообщает о нём, как раньше."""
    class Broken:
        def send(self, *_a, **_k):
            raise RuntimeError("Telegram недоступен")

    monkeypatch.setattr(runner, "_api_work", lambda *_a, **_k: (lambda: [load("c1")]))

    with pytest.raises(RuntimeError):
        runner.poll_once(config, Sites(sources=(board("ch"),)), Broken())

    retry = Notifier()
    assert runner.poll_once(config, Sites(sources=(board("ch"),)), retry).sent == 1,         "неотправленный груз уходит в следующем цикле"


def test_an_uber_lane_that_did_not_answer_neither_fails_uber_nor_loses_its_loads(
        config, quick, monkeypatch):
    """Uber ответил ошибкой на одно направление из двух: биржа прочитана, грузы второго
    направления дошли, а про грузы первого «пропали» никто не судит."""
    other = "Mundelein, IL → Dallas, TX"
    noted = []

    class Seen:
        def returned(self, *_a, **_k):
            return 0

        def update(self, slug, lanes, loads):
            noted.append((slug, list(lanes)))

    def read_uber(*_a, broken=None, **_k):
        broken.add(LANE)
        return [load("u1", lane=other, source="uber")]

    monkeypatch.setattr(runner, "PRESENCE", Seen())
    monkeypatch.setattr(runner, "_read_source", read_uber)
    notifier = Notifier()

    result = runner.poll_once(config, Sites(sources=(board("uber", lanes=(LANE, other)),)),
                              notifier)

    assert result.failed == () and result.sent == 1
    assert noted == [("uber", [other])], "непрочитанное направление в учёт присутствия не идёт"

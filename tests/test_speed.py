"""Скорость: груз — в чат как можно раньше (замеры 10.12).

* Темп фоновой биржи — по бюджету запросов: 6–7 направлений раз в 3 с (~120 запросов в
  минуту) держались неделями без 429, значит 4 направления можно читать раз в 2 с.
* Соединение с биржей держим открытым: новое — это ещё TCP и TLS (у Echo ~260 мс).
* Направление дочиталось — его новые грузы уходят сразу, не ждут самое медленное.
* Окно узнаёт о грузе для компьютера до отправки в Telegram.
"""

import gzip
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from navisphere import graphql, runner
from navisphere.config import Config
from navisphere.errors import RateLimited, SessionExpired
from navisphere.loads import Load
from navisphere.loads_feed import FEED_NAME
from navisphere.pause import pause
from navisphere.rules import Rules
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig, Sites)

DALLAS = ("https://www.navispherecarrier.com/find-loads/single?originCity=Dallas"
          "&originStateProvinceCode=TX&destinationCity=Mundelein&destinationStateProvinceCode=IL")
HOUSTON = ("https://www.navispherecarrier.com/find-loads/single?originCity=Houston"
           "&originStateProvinceCode=TX&destinationCity=Mundelein&destinationStateProvinceCode=IL")


def ch(lanes=None, **extra):
    base = dict(mode="graphql", find_loads_url="https://www.navispherecarrier.com/find-loads",
                lanes=lanes or (Lane(name="Dallas → Mundelein", url=DALLAS),
                                Lane(name="Houston → Mundelein", url=HOUSTON)),
                api=ApiSettings(), dom=DomSettings(),
                graphql=GraphQLSettings(url="https://api.test/search", kind="ch",
                                        capture="/search/"),
                name="C.H. Robinson", slug="ch", url_match="navispherecarrier.com")
    base.update(extra)
    return SearchConfig(**base)


def lanes(count):
    return tuple(Lane(name=f"лейн {index}", url=DALLAS) for index in range(count))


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


@pytest.fixture(autouse=True)
def clean_board_state():
    runner.PACER.clear()
    yield
    runner._set_post(None)
    runner.PACER.clear()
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


# ------------------------------------------------------------- темп по бюджету запросов

@pytest.fixture
def real_pace(monkeypatch):
    monkeypatch.setattr(runner, "BOARD_GAP_SECONDS", 1.5)
    monkeypatch.setattr(runner, "LANE_REQUEST_SECONDS", 0.5)


def test_four_lanes_are_read_every_two_seconds(real_pace):
    """6 направлений раз в 3 с держались неделями — 4 направления: раз в 2 с."""
    assert runner._every(ch(lanes=lanes(4))) == pytest.approx(2.0)
    assert runner._every(ch(lanes=lanes(6))) == pytest.approx(3.0)


def test_a_board_is_never_read_faster_than_the_floor(real_pace):
    """Раз в ~1 с CH отвечал 429 (19.11) — даже с одним направлением не чаще 1,5 с."""
    assert runner._every(ch(lanes=lanes(1))) == pytest.approx(1.5)


def test_own_interval_and_learned_pace_still_win(real_pace):
    """Echo — раз в 30 с, как и был; биржа, просившая реже, — по выученному темпу."""
    assert runner._every(ch(lanes=lanes(4), min_interval_seconds=30)) == 30
    runner.PACER.slowed("ch")
    assert runner._every(ch(lanes=lanes(4))) == pytest.approx(4.0)


def test_uber_keeps_the_cycle_pace(real_pace):
    """Uber читает цикл из вкладки — бюджет фоновых бирж его не касается."""
    uber = ch(slug="uber", name="Uber Freight",
              graphql=GraphQLSettings(url="https://www.uber.com/api", kind="uber"))
    assert runner._every(uber) == 0


# ------------------------------------------------------------- соединение держим открытым

class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    ports: list = []
    seen: list = []
    paths: list = []
    drops_left = 0

    def log_message(self, *_args):
        pass

    def _answer(self, status: int, body: bytes, extra: dict | None = None) -> None:
        self.send_response(status)
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self._route()

    def do_GET(self):
        self._route()

    def _route(self):
        _Handler.ports.append(self.client_address[1])
        _Handler.seen.append(dict(self.headers))
        _Handler.paths.append(self.path)
        if self.path.startswith("/drop") and _Handler.drops_left > 0:
            _Handler.drops_left -= 1
            self.close_connection = True        # закрыть, ничего не ответив
            return
        if self.path.startswith("/slow"):
            time.sleep(1.5)
        if self.path.startswith("/limit"):
            self._answer(429, b'{"errors": []}')
        elif self.path.startswith("/login"):
            self._answer(401, b"{}")
        elif self.path.startswith("/zip"):
            body = gzip.compress(json.dumps({"results": [1, 2, 3]}).encode())
            self._answer(200, body, {"Content-Encoding": "gzip",
                                     "Content-Type": "application/json"})
        else:
            self._answer(200, b'{"results": []}',
                         {"Content-Type": "application/json", "Set-Cookie": "seen=1; Path=/"})


class _Server(ThreadingHTTPServer):
    block_on_close = False

    def handle_error(self, *_args):
        pass                                    # «медленный» ответ некому дочитать — так и надо


@pytest.fixture
def server():
    _Handler.ports, _Handler.seen, _Handler.paths, _Handler.drops_left = [], [], [], 0
    httpd = _Server(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_requests_to_a_board_reuse_one_connection(server):
    for _ in range(3):
        graphql.post_json(server + "/search", {"authorization": "t"}, {"a": 1}, name="search")

    assert len(set(_Handler.ports)) == 1, "три поиска — одно соединение, без нового TLS"


def test_board_answers_keep_their_meaning(server):
    with pytest.raises(RateLimited):
        graphql.post_json(server + "/limit", {}, {}, name="search")
    with pytest.raises(SessionExpired):
        graphql.get_json(server + "/login", {}, name="карточка")
    assert graphql.get_json(server + "/zip", {}) == {"results": [1, 2, 3]}, "сжатый ответ"


def test_no_cookies_are_kept_between_requests(server):
    """Куки сайта бот не копит — запрос уходит только с заголовками входа, как раньше."""
    graphql.post_json(server + "/search", {}, {}, name="search")
    graphql.post_json(server + "/search", {}, {}, name="search")

    assert all("Cookie" not in headers for headers in _Handler.seen)


def test_a_dead_board_is_a_fetch_error_not_a_crash():
    with pytest.raises(Exception) as caught:
        graphql.post_json("http://127.0.0.1:9/search", {}, {}, name="search",
                          timeout_seconds=2)
    assert "сайт не ответил" in str(caught.value)


def test_a_slow_board_is_asked_once(server):
    """Биржа не ответила за отведённое время — второй раз не спрашиваем и не ждём вдвое."""
    started = time.monotonic()
    with pytest.raises(Exception) as caught:
        graphql.post_json(server + "/slow", {}, {}, name="search", timeout_seconds=0.5)

    assert "сайт не ответил" in str(caught.value)
    assert _Handler.paths.count("/slow") == 1
    assert time.monotonic() - started < 1.2


def test_a_dropped_kept_connection_is_retried_once(server):
    """Сервер закрыл простаивавшее соединение — запрос молча уходит по новому."""
    _Handler.drops_left = 1

    assert graphql.post_json(server + "/drop", {}, {}, name="search") == {"results": []}
    assert _Handler.paths.count("/drop") == 2


def test_only_encodings_we_can_unpack_are_asked_for(server):
    graphql.get_json(server + "/zip", {"accept-encoding": "gzip, deflate, br, zstd"})

    assert _Handler.seen[-1]["Accept-Encoding"] == "gzip, deflate"


def test_the_kept_opener_raises_like_urllib(server):
    """Кто ловит urllib.error.HTTPError (Arrive, Emerge), ловит его и теперь."""
    request = urllib.request.Request(server + "/limit", data=b"{}", method="POST")
    with pytest.raises(urllib.error.HTTPError) as caught:
        graphql._default_opener(request, timeout=5)
    assert caught.value.code == 429


# ------------------------------------------------------------- направление — сразу в чат

@pytest.fixture
def early(monkeypatch):
    monkeypatch.setattr(runner, "EARLY_SEND", True)

    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {"authorization": "t"})
    monkeypatch.setattr(runner, "side_headers", lambda *_a: {})


@pytest.fixture
def sent_ids(monkeypatch):
    """Номера грузов в том порядке, в каком они ушли в чат."""
    ids = []
    real = runner._send_load

    def recording(notifier, load, *args, **kwargs):
        ids.append(load.load_id)
        return real(notifier, load, *args, **kwargs)

    monkeypatch.setattr(runner, "_send_load", recording)
    return ids


def two_lanes(monkeypatch, notifier, *, dallas=(7,), wait=3.0):
    """Dallas отвечает сразу, Houston — медленно: до `wait` с ждёт, не уйдёт ли что-то
    в чат, пока он читается. Возвращает список «ушло ли» — по разу на чтение Houston."""
    seen_early = []

    def post(_url, _headers, body, **_kwargs):
        if body.get("originCity") == "Houston":
            seen_early.append(wait_for(lambda: notifier.sent, seconds=wait))
            return {"results": [{"number": 8, "originCity": "Houston",
                                 "originStateProvinceCode": "TX"}]}
        return {"results": [{"number": number, "originCity": "Dallas",
                             "originStateProvinceCode": "TX"} for number in dallas]}

    monkeypatch.setattr(runner, "post_json", post)
    return seen_early


def test_a_fast_lane_is_sent_before_the_slow_one_finishes(config, monkeypatch, early,
                                                          sent_ids):
    notifier = Notifier()
    seen_early = two_lanes(monkeypatch, notifier)

    runner.poll_once(config, Sites(sources=(ch(),)), notifier)
    assert wait_for(lambda: len(notifier.sent) >= 2)
    time.sleep(0.2)

    assert seen_early == [True], "груз быстрого направления ушёл, пока медленное читалось"
    assert sent_ids == ["7", "8"], "каждый груз — один раз"


def test_nothing_goes_early_after_pause_is_pressed(config, monkeypatch, early):
    """Паузу нажали, когда цикл уже шёл: грузы направления не уходят и сразу."""
    notifier = Notifier()
    pause(config.seen_store_path.with_name("pause.json"), hours=1)
    seen_early = two_lanes(monkeypatch, notifier, wait=0.5)

    runner.poll_once(config, Sites(sources=(ch(),)), notifier)

    assert seen_early == [False]


def test_rules_apply_to_early_loads(config, monkeypatch, early, sent_ids):
    """Правила (вес, ставка) режут и ранние грузы: отсеянный груз не уходит и сразу."""
    notifier = Notifier()
    seen_early = two_lanes(monkeypatch, notifier, dallas=(7, 9))

    class DropSeven(Rules):
        def apply(self, loads):
            return [load for load in super().apply(loads) if load.load_id != "7"]

    runner.poll_once(config, Sites(sources=(ch(),), rules=DropSeven()), notifier)
    assert wait_for(lambda: len(notifier.sent) >= 2)
    time.sleep(0.2)

    assert seen_early == [True], "груз 9 ушёл, пока медленное направление читалось"
    assert sent_ids == ["9", "8"]


# ------------------------------------------------------------- лента окна — до Telegram

def post_for(config, notifier):
    return runner._Post(config=config, notifier=notifier, names=frozenset({"C.H. Robinson"}))


def load(number="5"):
    return Load(load_id=number, origin="Dallas, TX", destination="Mundelein, IL",
                source="ch", source_name="C.H. Robinson", lane="Dallas → Mundelein")


def feed_lines(config):
    path = config.seen_store_path.with_name(FEED_NAME)
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def test_the_desktop_learns_about_a_load_before_telegram(config):
    checked = []

    class Watching(Notifier):
        def send(self, text, **kwargs):
            checked.append(len(feed_lines(config)))
            super().send(text, **kwargs)

    notifier = Watching()
    store = runner._store_now(config)
    runner._send_new(post_for(config, notifier), store, [load()], [load()], [], {})

    assert checked and checked[0] == 1, "запись для окна уже в ленте, когда шлём в Telegram"
    assert len(feed_lines(config)) == 1


def test_a_failed_telegram_send_does_not_double_the_desktop_alert(config):
    class Broken(Notifier):
        def send(self, text, **kwargs):
            raise RuntimeError("telegram down")

    store = runner._store_now(config)
    with pytest.raises(RuntimeError):
        runner._send_new(post_for(config, Broken()), store, [load()], [load()], [], {})
    notifier = Notifier()
    runner._send_new(post_for(config, notifier), runner._store_now(config), [load()], [load()],
                     [], {})

    assert len(notifier.sent) == 1, "Telegram получил груз со второй попытки"
    assert len(feed_lines(config)) == 1, "окно не показывает тот же груз дважды"


def test_a_second_status_change_still_reaches_the_desktop(config):
    """Повтор той же отправки ленту не дублирует, а новая смена статуса в неё попадает."""
    runner._to_feed(config, load(), "был Book Now", "changed", desktop=True)
    runner._to_feed(config, load(), "был Book Now", "changed", desktop=True)
    runner._to_feed(config, load(), "был Bid", "changed", desktop=True)

    assert len(feed_lines(config)) == 2


# ------------------------------------------------------------- журнал: как быстро ушёл груз

def test_the_log_tells_how_fast_a_load_went_out(config, caplog):
    store = runner._store_now(config)
    with caplog.at_level(logging.INFO, logger="navisphere.runner"):
        runner._send_new(post_for(config, Notifier()), store, [load("42")], [load("42")], [],
                         {}, found_at={"ch": time.monotonic() - 0.25})

    lines = [record.getMessage() for record in caplog.records if "⚡" in record.getMessage()]
    assert lines and "42" in lines[0] and "C.H. Robinson" in lines[0]

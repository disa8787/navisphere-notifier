"""Движок внутри программы: браузером управляет окно, Chrome бот не запускает."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from navisphere import browser, doctor, embedded, launcher, runner, session
from navisphere.config import Config
from navisphere.errors import BrowserStuck, BrowserUnavailable
from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig


@pytest.fixture
def window(monkeypatch):
    """Окно программы: запоминает просьбы движка и отвечает по протоколу моста."""
    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            asked.append((self.path, body, self.headers.get(embedded.TOKEN_HEADER)))
            answer = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("content-length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv(embedded.BRIDGE_ENV, f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv(embedded.TOKEN_ENV, "секрет-моста".encode("utf-8").hex())
    yield asked
    server.shutdown()
    server.server_close()


def test_outside_the_program_nothing_changes():
    assert not embedded.active()
    assert embedded.open_tab("https://x.test") is False


def test_a_tab_is_opened_by_the_window_not_through_the_debug_port(window, monkeypatch):
    monkeypatch.setattr(browser.urllib.request, "Request",
                        browser.urllib.request.Request)

    assert browser.open_tab(9222, "https://carrier.test/find") is True

    path, body, token = window[0]
    assert path == "/tabs/open" and body == {"url": "https://carrier.test/find"}
    assert token, "окно проверяет ключ запроса"


def test_a_silent_window_is_not_an_error(monkeypatch):
    monkeypatch.setenv(embedded.BRIDGE_ENV, "http://127.0.0.1:9")

    assert embedded.open_tab("https://x.test") is False
    assert embedded.restart_browser() is False


def test_the_engine_keeps_no_lane_tabs_in_the_program(window, monkeypatch):
    def forbidden(*_a, **_k):
        pytest.fail("вкладки по направлениям в программе не нужны")

    monkeypatch.setattr(runner, "keep_url_tabs", forbidden)
    monkeypatch.setattr(runner, "keep_lane_tabs", forbidden)
    source = SearchConfig(mode="graphql", find_loads_url="https://x.test",
                          lanes=(Lane(name="л", url="https://x.test/?a=1"),),
                          api=ApiSettings(), dom=DomSettings(), slug="x", url_match="x.test")

    runner._keep_tabs_for(object(), object(), source)


def test_the_engine_never_starts_chrome_in_the_program(window, tmp_path, telegram_env,
                                                       monkeypatch):
    monkeypatch.setattr(launcher, "CHROME_BOOT_SECONDS", 0)
    monkeypatch.setattr(launcher, "find_chrome",
                        lambda *_a: pytest.fail("Chrome в программе не нужен"))
    monkeypatch.setattr(launcher, "cdp_version", lambda _port: None)

    result = launcher.ensure_browser(Config.load(tmp_path))

    assert not result.ok and "браузер программы" in result.message


def test_the_engine_waits_for_the_window_browser(window, tmp_path, telegram_env, monkeypatch):
    answers = [None, {"Browser": "Edg/156"}]
    monkeypatch.setattr(launcher, "cdp_version",
                        lambda _port: answers.pop(0) if answers else {"Browser": "Edg/156"})
    monkeypatch.setattr(launcher.time, "sleep", lambda _s: None)

    assert launcher.ensure_browser(Config.load(tmp_path)).ok


def test_the_doctor_asks_the_window_to_restart_the_browser(window, tmp_path, telegram_env):
    class Notifier:
        def send(self, *_a, **_k):
            pass

    healer = doctor.BrowserDoctor(config=Config.load(tmp_path), notifier=Notifier(),
                                  sites=lambda: None)

    healer.treat(BrowserUnavailable("закрыт"))
    assert [path for path, _body, _token in window] == ["/browser/restart"]

    healer.healthy()
    healer.treat(BrowserStuck("завис"))
    assert [path for path, _body, _token in window] == ["/browser/restart"] * 2, \
        "зависшую вкладку окна закрывать некому — сразу перезапуск"


def test_the_engine_stops_when_the_window_is_gone(monkeypatch):
    monkeypatch.setenv(embedded.PARENT_ENV, "4242")
    stopped = threading.Event()

    thread = embedded.watch_parent(alive=lambda _pid: False, stop=lambda _code: stopped.set(),
                                   pause=lambda _s: None)

    thread.join(2)
    assert stopped.is_set()


class NoNewPages:
    pages = []

    def new_page(self):
        pytest.fail("в программе вкладку открывает только окно: иначе она всплывёт отдельным окном")


def test_a_silent_window_does_not_make_the_engine_open_a_tab_itself(monkeypatch):
    monkeypatch.setenv(embedded.BRIDGE_ENV, "http://127.0.0.1:9")
    monkeypatch.setattr(session, "open_tab", lambda *_a: False)

    session._open_tab(NoNewPages(), "https://x.test", 1000, 9223)


def test_missing_board_tabs_are_not_opened_by_the_engine_either(monkeypatch):
    monkeypatch.setenv(embedded.BRIDGE_ENV, "http://127.0.0.1:9")
    monkeypatch.setattr(runner, "open_tab", lambda *_a: False)
    source = SearchConfig(mode="dom", find_loads_url="https://x.test",
                          lanes=(Lane(name="л"),), api=ApiSettings(), dom=DomSettings(),
                          slug="x", url_match="x.test")
    config = SimpleNamespace(cdp_port=9223, timeout_ms=1000)

    assert runner._open_missing_plain_tabs(config, NoNewPages(), [], source) == []
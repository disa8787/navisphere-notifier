"""Программа Navisphere: всё, что можно проверить без окна."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from navisphere import embedded
from navisphere.app import history_store, main, status_line, supervisor, tabs_model
from navisphere.app.bridge import Bridge
from navisphere.app.cookies import SessionCookieKeeper
from navisphere.app.first_run import Dialog, walk_through
from navisphere.app.supervisor import (NEEDS_SETUP, RUNNING, STARTING, STOPPED, WAITING,
                                       EngineState, Supervisor)
from navisphere.app.tabs_model import BLANK, BoardPage, Tabs, address_of

CH = BoardPage(slug="ch", name="C.H. Robinson", url="https://ch.test/find", marks=("ch.test",))
ECHO = BoardPage(slug="echo", name="Echo", url="https://echo.test/find")


# ------------------------------------------------------------------ вкладки

def test_every_board_gets_its_own_tab_once():
    tabs = Tabs()

    created = tabs.ensure_boards([CH, ECHO])
    again = tabs.ensure_boards([CH, ECHO])

    assert [tab.board for tab in created] == ["ch", "echo"] and again == []
    assert tabs.of_board("ch").url == CH.url


def test_a_board_tab_cannot_be_closed_but_a_plain_one_can():
    tabs = Tabs()
    board = tabs.ensure_boards([CH])[0]
    plain = tabs.open("https://x.test")

    assert tabs.close(board.id) is False and tabs.get(board.id) is not None
    assert tabs.close(plain.id) is True and tabs.get(plain.id) is None
    assert tabs.active == board.id, "закрыли выбранную — выбирается соседняя"


def test_tabs_come_back_after_a_restart(tmp_path):
    path = tmp_path / "tabs.json"
    tabs = Tabs()
    board = tabs.ensure_boards([CH])[0]
    tabs.update(board.id, url="https://sso.test/authorize?state=одноразовый")
    plain = tabs.open("https://x.test/page", title="Страница")

    tabs_model.save(path, tabs, [CH])
    loaded = tabs_model.load(path)

    assert loaded.of_board("ch").url == CH.url, "вкладка биржи — с адреса биржи, не со страницы входа"
    assert loaded.get(plain.id).url == "https://x.test/page"
    assert loaded.active == plain.id


@pytest.mark.parametrize("content", ["не json", "[]", '{"tabs": [{"url": "x"}]}'])
def test_a_broken_tabs_file_is_not_fatal(tmp_path, content):
    path = tmp_path / "tabs.json"
    path.write_text(content, encoding="utf-8")

    assert tabs_model.load(path).items == []


def test_a_tab_of_a_removed_board_becomes_closable():
    tabs = Tabs()
    tabs.ensure_boards([CH, ECHO])
    echo = tabs.of_board("echo")

    tabs.ensure_boards([CH])

    assert tabs.of_board("echo") is None and tabs.get(echo.id).board == ""
    assert tabs.close(echo.id) is True


def test_unread_settings_do_not_unpin_the_boards():
    tabs = Tabs()
    tabs.ensure_boards([CH])

    tabs.ensure_boards([])

    assert tabs.of_board("ch") is not None


def test_boards_come_from_enabled_sources_only():
    boards = tabs_model.boards_from([
        {"slug": "ch", "name": "CH", "find_loads_url": "https://ch.test", "url_match": "ch.test",
         "login": {"page_match": "okta.com"}},
        {"slug": "off", "enabled": False, "find_loads_url": "https://off.test"},
    ])

    assert [board.slug for board in boards] == ["ch"]
    assert boards[0].marks == ("ch.test", "okta.com")


@pytest.mark.parametrize("typed, expected", [
    ("", BLANK),
    ("https://x.test/a", "https://x.test/a"),
    ("x.test/a", "https://x.test/a"),
    ("127.0.0.1:8080/a", "http://127.0.0.1:8080/a"),
    ("грузы из Далласа", "https://www.google.com/search?q=%D0%B3%D1%80%D1%83%D0%B7%D1%8B+%D0%B8%D0%B7+"
                         "%D0%94%D0%B0%D0%BB%D0%BB%D0%B0%D1%81%D0%B0"),
])
def test_the_address_bar(typed, expected):
    assert address_of(typed) == expected


# ------------------------------------------------------------------ история

def test_the_history_skips_reloads_and_service_pages(tmp_path):
    history = history_store.History(tmp_path / "history.jsonl", clock=lambda: 5.0)

    assert history.visit("t1", "https://x.test/a") is True
    assert history.visit("t1", "https://x.test/a") is False, "перезагрузка — не новый переход"
    assert history.visit("t1", "about:blank") is False
    assert history.visit("t2", "https://x.test/a") is True, "другая вкладка — другой переход"
    assert len(history.search()) == 2


def test_the_history_finds_clears_and_learns_titles(tmp_path):
    history = history_store.History(tmp_path / "history.jsonl")
    history.visit("t1", "https://one.test/")
    history.named("t1", "https://one.test/", "Первая")
    history.visit("t1", "https://two.test/")

    assert [item["url"] for item in history.search()] == ["https://two.test/", "https://one.test/"]
    assert history.search("перв")[0]["title"] == "Первая"
    history.clear()
    assert history.search() == []
    assert history.visit("t1", "https://two.test/") is True, "после очистки — снова с начала"


# ------------------------------------------------------------------ мост

@pytest.fixture
def bridge():
    item = Bridge()
    item.start()
    yield item
    item.stop()


def _post(bridge, path, body=b"{}", token=None):
    request = urllib.request.Request(bridge.url + path, data=body, method="POST",
                                     headers={embedded.TOKEN_HEADER: bridge.token
                                              if token is None else token})
    return urllib.request.urlopen(request, timeout=5)


def test_the_bridge_queues_requests_for_the_window(bridge):
    assert _post(bridge, "/tabs/open", json.dumps({"url": "https://x.test"}).encode()).status == 200
    _post(bridge, "/browser/restart")

    assert bridge.drain() == [("open", {"url": "https://x.test"}), ("restart", {})]
    assert bridge.drain() == []


def test_the_bridge_refuses_without_the_key(bridge):
    with pytest.raises(urllib.error.HTTPError) as caught:
        _post(bridge, "/quit", token="чужой".encode("utf-8").hex())

    assert caught.value.code == 403 and bridge.drain() == []


@pytest.mark.parametrize("path, body, code", [("/nope", b"{}", 404), ("/show", b"[1]", 400),
                                              ("/show", b"not json", 400)])
def test_the_bridge_refuses_nonsense(bridge, path, body, code):
    with pytest.raises(urllib.error.HTTPError) as caught:
        _post(bridge, path, body)

    assert caught.value.code == code


# ------------------------------------------------------------------ присмотр за движком

class FakeProcess:
    def __init__(self, code):
        self.code = code
        self.pid = None

    def wait(self):
        return self.code


def _supervised(tmp_path, codes, stop_after=None):
    states = []
    started = []
    queue = list(codes)
    waits = []

    def spawn(env):
        started.append(dict(env))
        return FakeProcess(queue.pop(0))

    item = None

    def wait(seconds):
        waits.append(seconds)
        return not queue            # кончился сценарий — окно закрылось

    item = Supervisor({"A": "1"}, tmp_path / "logs" / "engine.log", on_state=states.append,
                      spawn=spawn, wait=wait)
    return item, states, started, waits


def test_a_crashed_engine_comes_back_and_says_why(tmp_path):
    item, states, started, waits = _supervised(tmp_path, [3, 3])

    item.run()

    assert len(started) == 2 and waits == [30, 30]
    assert "код 3" in started[1]["NAVISPHERE_RESTARTED"]
    assert "NAVISPHERE_RESTARTED" not in started[0]
    assert [state.state for state in states[:3]] == [STARTING, RUNNING, WAITING]
    assert states[-1].state == STOPPED


def test_many_crashes_slow_it_down_but_never_stop_it(tmp_path):
    item, _states, started, waits = _supervised(tmp_path, [1] * 8)

    item.run()

    assert len(started) == 8 and waits[-1] == supervisor.LONG_DELAY_SECONDS


def test_an_engine_that_cannot_start_is_shown_and_retried(tmp_path):
    states = []
    tries = []

    def spawn(_env):
        tries.append(1)
        raise PermissionError("антивирус не дал запустить")

    item = Supervisor({}, tmp_path / "logs" / "engine.log", on_state=states.append, spawn=spawn,
                      wait=lambda _s: len(tries) >= 2)

    item.run()

    assert len(tries) == 2
    waiting = [state for state in states if state.state == WAITING]
    assert "антивирус" in waiting[0].note


def test_closing_while_the_engine_starts_kills_it(tmp_path, monkeypatch):
    killed = []
    monkeypatch.setattr(supervisor, "_kill_tree", killed.append)
    process = FakeProcess(0)
    item = None

    def spawn(_env):
        item._stop.set()            # окно закрыли ровно в этот момент
        return process

    item = Supervisor({}, tmp_path / "logs" / "engine.log", spawn=spawn)

    item.run()

    assert killed == [process]


def test_the_engine_console_log_survives_a_restart(tmp_path, monkeypatch):
    log = tmp_path / "logs" / "engine.log"
    log.parent.mkdir()
    log.write_text("причина падения\n", encoding="utf-8")
    monkeypatch.setattr(supervisor.subprocess, "Popen", lambda *_a, **_k: FakeProcess(0))
    monkeypatch.setattr(supervisor.guard, "worker_command", lambda: ["python"])

    Supervisor({}, log)._start_process({})

    assert "причина падения" in log.read_text(encoding="utf-8")


def test_incomplete_settings_are_not_restarted(tmp_path):
    item, states, started, _waits = _supervised(tmp_path, [2, 3])

    item.run()

    assert len(started) == 1 and states[-1].state == NEEDS_SETUP


# ------------------------------------------------------------------ сессионные куки

class Task:
    def __init__(self, result, done=True):
        self.Result, self.IsCompleted = result, done
        self.IsFaulted = self.IsCanceled = False


class Cookie:
    def __init__(self, session):
        self.IsSession, self.Expires = session, None


class Manager:
    def __init__(self, cookies):
        self.cookies, self.saved, self.asked = cookies, [], 0

    def GetCookiesAsync(self, _uri):  # noqa: N802 — имя задано WebView2
        self.asked += 1
        return Task(self.cookies)

    def AddOrUpdateCookie(self, cookie):  # noqa: N802 — имя задано WebView2
        self.saved.append(cookie)


def test_session_cookies_become_lasting_and_others_stay_as_they_are():
    session, lasting = Cookie(True), Cookie(False)
    manager = Manager([session, lasting])
    moment = [0.0]
    keeper = SessionCookieKeeper(lambda: manager, lambda: "через 30 дней", every=60,
                                 clock=lambda: moment[0])

    keeper.tick()                           # спросили
    assert keeper.tick() == 1               # получили

    assert session.Expires == "через 30 дней" and manager.saved == [session]
    assert lasting.Expires is None


def test_cookies_are_checked_once_a_minute_and_wait_for_the_browser():
    manager = Manager([])
    moment = [0.0]
    keeper = SessionCookieKeeper(lambda: manager, lambda: None, every=60, clock=lambda: moment[0])
    keeper.tick()
    keeper.tick()
    keeper.tick()
    assert manager.asked == 1
    moment[0] = 61.0
    keeper.tick()
    assert manager.asked == 2


def test_no_browser_yet_is_not_an_error():
    keeper = SessionCookieKeeper(lambda: None, lambda: None)

    assert keeper.tick() == 0


# ------------------------------------------------------------------ строка состояния

@pytest.mark.parametrize("engine, status, level, word", [
    (EngineState(STARTING), {}, "warn", "запускается"),
    (EngineState(WAITING, "движок остановился"), {}, "bad", "остановился"),
    (EngineState(NEEDS_SETUP), {}, "bad", "настройки"),
    (EngineState(STOPPED), {}, "bad", "остановлен"),
    (EngineState(RUNNING), {}, "warn", "Первый поиск"),
    (EngineState(RUNNING), {"at": 1000.0, "total": 9, "by_source": {"a": 9}}, "ok", "на 1 биржах"),
    (EngineState(RUNNING), {"at": 1000.0, "failed": ["Echo"], "by_source": {}}, "warn", "Echo"),
])
def test_the_status_line(engine, status, level, word):
    line = status_line.describe(engine, status, now=1001.0)

    assert line["level"] == level and word.lower() in line["text"].lower()


def test_a_silent_search_is_noticed():
    line = status_line.describe(EngineState(RUNNING), {"at": 1000.0},
                                now=1000.0 + status_line.STALE_SECONDS + 60)

    assert line["level"] == "bad" and "молчит" in line["text"]


# ------------------------------------------------------------------ запуск

def test_a_second_launch_shows_the_first_window(tmp_path):
    lock = tmp_path / main.LOCK_NAME
    lock.write_text(json.dumps({"bridge": "http://127.0.0.1:1", "token": "t"}), encoding="utf-8")
    asked = []

    assert main.already_running(lock, post=lambda url, token: asked.append((url, token)) or True)
    assert asked == [("http://127.0.0.1:1", "t")]


def test_a_stale_lock_does_not_block_the_start(tmp_path):
    lock = tmp_path / main.LOCK_NAME
    assert main.already_running(lock) is False
    lock.write_text("битый", encoding="utf-8")
    assert main.already_running(lock) is False
    lock.write_text(json.dumps({"bridge": "http://127.0.0.1:9", "token": "t"}), encoding="utf-8")
    assert main.already_running(lock) is False, "прошлый запуск упал — окно не отвечает"


def test_only_one_copy_holds_the_claim(tmp_path):
    first = main.claim_single_instance(tmp_path)

    assert first is not None
    assert main.claim_single_instance(tmp_path) is None
    assert main.claim_single_instance(tmp_path / "другая") is not None


def test_the_engine_is_told_how_to_reach_the_window(bridge):
    env = main.engine_env(bridge=bridge, cdp_port=9223, base={"CDP_PORT": "9222", "X": "1"})

    assert env["CDP_PORT"] == "9223" and env["X"] == "1"
    assert env[embedded.BRIDGE_ENV] == bridge.url and env[embedded.TOKEN_ENV] == bridge.token
    assert env[embedded.PARENT_ENV].isdigit()


def test_the_engine_is_told_where_the_settings_are(tmp_path):
    """Exe одним файлом на рабочем столе: движок не ищет папку сам, а берёт папку окна."""
    from navisphere.app import main
    from navisphere.app.bridge import Bridge

    bridge = Bridge()
    env = main.engine_env(bridge=bridge, cdp_port=9223, base={}, root=tmp_path)

    assert env["NAVISPHERE_HOME"] == str(tmp_path)


def test_a_busy_port_is_skipped():
    import socket

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]

        assert main.free_port(port) != port


def test_the_panel_address_uses_the_stored_key(tmp_path, monkeypatch):
    monkeypatch.setenv("MENU_PORT", "8765")
    (tmp_path / "menu_key.txt").write_text("постоянный-ключ-меню", encoding="utf-8")

    assert main.panel_address(tmp_path) == "http://127.0.0.1:8765/panel?key=постоянный-ключ-меню"


# ------------------------------------------------------------------ первый запуск

def test_the_first_run_dialog_goes_through_the_window():
    dialog = Dialog()
    answers = []

    class Wizard:
        def write(self, _root):
            dialog.say("Привет")
            answers.append(dialog.ask("Токен?"))
            return "готово"

    done = []
    thread = threading.Thread(target=lambda: done.append(walk_through("папка", dialog,
                                                                      wizard=Wizard())))
    thread.start()
    assert dialog.to_window.get(timeout=2) == ("say", "Привет")
    assert dialog.to_window.get(timeout=2) == ("ask", "Токен?")
    dialog.answers.put("123:abc")
    thread.join(2)

    assert answers == ["123:abc"] and done == [True]


def test_closing_the_first_run_window_ends_the_dialog():
    dialog = Dialog()
    dialog.close()

    assert dialog.ask("Токен?") == ""


def test_a_failing_first_run_says_so():
    dialog = Dialog()

    class Wizard:
        def write(self, _root):
            raise RuntimeError("нет сети")

    assert walk_through("папка", dialog, wizard=Wizard()) is False
    assert "нет сети" in dialog.to_window.get(timeout=1)[1]


def test_a_new_computer_gets_its_settings_folder_before_the_start(tmp_path, monkeypatch):
    """На новом компьютере папки бота ещё нет: окно создаёт её, а не падает молча
    (exe без консоли — ошибку никто бы не увидел)."""
    from pathlib import Path

    from navisphere.app import main

    home = tmp_path / "Local" / "NavisphereBot" / "home"
    monkeypatch.chdir(tmp_path)

    main.enter(home)

    assert home.is_dir() and Path.cwd() == home

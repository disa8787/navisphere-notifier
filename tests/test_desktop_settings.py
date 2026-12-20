"""Программа настроек на компьютере: подключения (.env), проверка Telegram, управление ботом.

Всё это — только в окне на этом компьютере (`admin`): через туннель и Vercel меню видно из
интернета, и менять оттуда токен бота нельзя.
"""

import json
import urllib.error
from pathlib import Path

import pytest

from navisphere import bot_control, env_settings
from navisphere.errors import ConfigError
from navisphere.webapi import Api

TOKEN = "1234567890:AAH" + "x" * 32
ENV = ("# Токен Telegram\nTELEGRAM_BOT_TOKEN=" + TOKEN + "\nTELEGRAM_CHAT_ID=-100500\n"
       "POLL_INTERVAL_SECONDS=0.3\n# прочее\nCHROME_PROFILE_DIR=chrome-profile\n")


@pytest.fixture
def root(tmp_path):
    (tmp_path / ".env").write_text(ENV, encoding="utf-8")
    (tmp_path / "search.json").write_text(json.dumps({"sources": []}), encoding="utf-8")
    return tmp_path


def field(view, key):
    return next(item for group in view for item in group["fields"] if item["key"] == key)


# ------------------------------------------------------------------ .env

def test_secrets_are_never_shown_in_full(root):
    view = env_settings.view(root)

    token = field(view, "TELEGRAM_BOT_TOKEN")
    assert token["set"] and TOKEN not in json.dumps(view, ensure_ascii=False)
    assert token["value"].endswith(TOKEN[-4:]) and token["value"].startswith("•")
    assert field(view, "TELEGRAM_CHAT_ID")["value"] == "-100500"
    assert field(view, "CLOUDFLARE_API_TOKEN")["set"] is False


def test_a_change_keeps_the_rest_of_the_file_and_a_backup(root):
    changed = env_settings.update(root, {"TELEGRAM_CHAT_ID": "-100777", "VERCEL_TOKEN": "vcp_abc123"})

    text = (root / ".env").read_text(encoding="utf-8")
    assert changed == ["TELEGRAM_CHAT_ID", "VERCEL_TOKEN"]
    assert "TELEGRAM_CHAT_ID=-100777" in text and "VERCEL_TOKEN=vcp_abc123" in text
    assert "# Токен Telegram" in text and "CHROME_PROFILE_DIR=chrome-profile" in text
    assert "TELEGRAM_CHAT_ID=-100500" in (root / ".env.bak").read_text(encoding="utf-8")


def test_an_empty_secret_means_keep_it(root):
    assert env_settings.update(root, {"TELEGRAM_BOT_TOKEN": ""}) == []
    assert TOKEN in (root / ".env").read_text(encoding="utf-8")


def test_an_optional_secret_can_be_cleared(root):
    env_settings.update(root, {"VERCEL_TOKEN": "vcp_abc123"})
    env_settings.update(root, {"VERCEL_TOKEN": None})

    assert field(env_settings.view(root), "VERCEL_TOKEN")["set"] is False


@pytest.mark.parametrize("changes, words", [
    ({"TELEGRAM_BOT_TOKEN": "не токен"}, "токен"),
    ({"TELEGRAM_CHAT_ID": "чат"}, "чат"),
    ({"POLL_INTERVAL_SECONDS": "0.05"}, "0.2"),
    ({"VERCEL_TOKEN": "abc\nTELEGRAM_CHAT_ID=1"}, "строк"),
    ({"MENU_PORT": "1"}, "нельзя"),
    ({"USE_TUNNEL": "может быть"}, "да или нет"),
])
def test_bad_values_are_refused_and_nothing_is_written(root, changes, words):
    with pytest.raises(ConfigError, match=words):
        env_settings.update(root, changes)
    assert (root / ".env").read_text(encoding="utf-8") == ENV


def test_a_switch_is_written_as_one_or_zero(root):
    env_settings.update(root, {"USE_TUNNEL": False})

    assert "USE_TUNNEL=0" in (root / ".env").read_text(encoding="utf-8")
    assert field(env_settings.view(root), "USE_TUNNEL")["value"] is False


def test_without_an_env_file_one_is_created(tmp_path):
    env_settings.update(tmp_path, {"TELEGRAM_CHAT_ID": "-1"})

    assert (tmp_path / ".env").read_text(encoding="utf-8") == "TELEGRAM_CHAT_ID=-1\n"


# ------------------------------------------------------------------ проверка Telegram

class Answer:
    def __init__(self, body):
        self.body = json.dumps(body).encode("utf-8")

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def test_telegram_check_names_the_bot_and_the_chat(root):
    asked = []

    def opener(url, timeout=0):
        asked.append(url.split("/")[-1].split("?")[0])
        if "getMe" in url:
            return Answer({"ok": True, "result": {"username": "tnv_bot"}})
        return Answer({"ok": True, "result": {"title": "Грузы"}})

    answer = env_settings.check_telegram(root, opener=opener)

    assert answer == {"ok": True, "bot": "@tnv_bot", "chat": "Грузы"}
    assert asked == ["getMe", "getChat"]


def test_a_wrong_token_is_explained(root):
    def opener(url, timeout=0):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)

    answer = env_settings.check_telegram(root, token=TOKEN, opener=opener)

    assert answer["ok"] is False and "токен" in answer["error"]
    assert TOKEN not in answer["error"]


# ------------------------------------------------------------------ управление ботом

class Process:
    def __init__(self, pid, cmdline, cwd, children=()):
        self.pid = pid
        self._cmdline = cmdline
        self._cwd = cwd
        self._children = list(children)
        self.stopped = False

    def cmdline(self):
        return self._cmdline

    def cwd(self):
        return self._cwd

    def children(self, recursive=False):
        return self._children

    def terminate(self):
        self.stopped = True

    def kill(self):
        self.stopped = True


def test_only_this_folders_bot_is_found(root, tmp_path_factory):
    other = tmp_path_factory.mktemp("другая")
    driver = Process(9, ["node.exe", "cli.js"], str(root))
    ours = Process(1, ["py", "-3.11", "run_bot.py"], str(root), children=[driver])
    worker = Process(2, ["python.exe", "-c", "from navisphere.launcher import main", "--worker"],
                     str(root))
    stranger = Process(3, ["py", "run_bot.py"], str(other))
    settings_app = Process(4, ["pythonw.exe", str(root / "Navisphere Настройки.pyw")], str(root))

    found = bot_control.bot_processes(root, processes=[ours, worker, stranger, settings_app])

    assert [process.pid for process in found] == [1, 2]


def test_the_engine_of_the_program_counts_as_a_bot_but_its_window_does_not(root):
    engine = Process(5, [str(root / "Navisphere.exe"), "--worker"], str(root))
    window = Process(6, [str(root / "Navisphere.exe")], str(root))

    assert [process.pid for process in
            bot_control.bot_processes(root, processes=[engine, window])] == [5]


def test_the_engine_of_the_single_exe_counts_as_a_bot(root, tmp_path_factory):
    """Exe одним файлом лежит на рабочем столе, а его движок работает в папке бота."""
    desktop = tmp_path_factory.mktemp("Desktop")
    engine = Process(7, [str(desktop / "109 Bot.exe"), "--worker"], str(root))
    window = Process(8, [str(desktop / "109 Bot.exe")], str(root))

    assert [process.pid for process in
            bot_control.bot_processes(root, processes=[engine, window])] == [7]


def test_the_bots_own_folder_name_is_not_a_sign_of_a_bot(tmp_path_factory):
    """На новом компьютере папка бота — ...\\NavisphereBot\\home: консоль, открытая в ней,
    ботом не считается (её не остановить по ошибке), а движок — считается."""
    home = tmp_path_factory.mktemp("Local") / "NavisphereBot" / "home"
    home.mkdir(parents=True)
    console = Process(11, ["cmd.exe", "/k", "cd", "/d", str(home)], str(home))
    engine = Process(12, [r"C:\Users\x\Desktop\109 Bot.exe", "--worker"], str(home))

    assert [process.pid for process in
            bot_control.bot_processes(home, processes=[console, engine])] == [12]


def test_the_scan_opens_only_processes_that_can_be_a_bot(root, monkeypatch):
    """При запуске окно ищет другие копии бота. Открывать каждую программу Windows долго
    (около секунды на 400 процессов), поэтому сначала список имён одним снимком."""
    import psutil

    running = {1: ("chrome.exe", ["chrome.exe"]),
               2: ("py.exe", ["py", "-3.11", "run_bot.py"]),
               3: ("Code.exe", ["Code.exe", "run_bot.py"]),
               4: ("109 Bot.exe", [str(root / "109 Bot.exe"), "--worker"]),
               5: ("python3.11.exe", ["python3.11.exe", "-m", "navisphere.launcher"]),
               6: ("cmd.exe", ["cmd.exe", "/c", str(root / "NavisphereBot.cmd")])}
    opened = []

    def open_process(pid):
        opened.append(pid)
        return Process(pid, running[pid][1], str(root))

    monkeypatch.setattr(bot_control, "running_names",
                        lambda: [(pid, name) for pid, (name, _line) in running.items()])
    monkeypatch.setattr(psutil, "Process", open_process)

    assert [process.pid for process in bot_control.bot_processes(root)] == [2, 4, 5, 6]
    assert opened == [2, 4, 5, 6], "chrome и Code не открывались"


def test_the_process_list_is_one_snapshot_with_names():
    import os
    import sys

    names = dict(bot_control.running_names())

    assert Path(names[os.getpid()]).stem.lower() == Path(sys.executable).stem.lower()


def test_stopping_takes_the_whole_tree(root, monkeypatch):
    driver = Process(9, ["node.exe"], str(root))
    ours = Process(1, ["py", "run_bot.py"], str(root), children=[driver])
    monkeypatch.setattr(bot_control, "_wait", lambda processes: [])

    assert bot_control.stop(root, processes=[ours]) == 2
    assert ours.stopped and driver.stopped


def test_starting_twice_is_refused(root):
    ours = Process(1, ["py", "run_bot.py"], str(root))

    with pytest.raises(ConfigError, match="уже работает"):
        bot_control.start(root, processes=[ours], launch=lambda *_a: None)


def test_starting_runs_the_bot_in_the_background(root):
    """Без чёрного окна: его закрывали по ошибке, и бот останавливался."""
    (root / "run_bot.py").write_text("", encoding="ascii")
    launched = []

    bot_control.start(root, processes=[], launch=launched.append)

    assert launched == [root]


def test_without_the_bot_files_start_says_so(root):
    with pytest.raises(ConfigError, match="run_bot.py"):
        bot_control.start(root, processes=[], launch=lambda _root: None)


def test_a_stopped_bot_tells_why(root, monkeypatch):
    monkeypatch.setattr(bot_control, "bot_processes", lambda _root: [])
    (root / "logs").mkdir()
    (root / "logs" / bot_control.CONSOLE_LOG).write_text(
        "[1/5] Проверяю настройки...\n      ОШИБКА: настройки неполные\n\n", encoding="utf-8")

    answer = bot_control.status(root, root / "status.json")

    assert answer["running"] is False and "настройки неполные" in answer["reason"]


def test_the_background_command_line_is_found_as_the_bot(root):
    hidden = Process(5, ["pythonw.exe", str(root / "run_bot.py")], str(root))

    assert bot_control.bot_processes(root, processes=[hidden]) == [hidden]


# ------------------------------------------------------------------ меню

def api(root, admin):
    return Api(search_path=root / "search.json", status_path=root / "status.json", key="k",
               admin=admin)


def test_the_phone_menu_has_no_settings_tab(root):
    assert api(root, False).handle("GET", "/api/admin", key="k").status == 404
    assert api(root, False).handle("GET", "/api/state", key="k").body["admin"] is False


def test_the_desktop_menu_shows_connections_and_the_bot(root, monkeypatch):
    monkeypatch.setattr(bot_control, "bot_processes", lambda _root: [])

    answer = api(root, True).handle("GET", "/api/admin", key="k")

    assert answer.status == 200
    assert answer.body["bot"]["running"] is False
    assert TOKEN not in json.dumps(answer.body, ensure_ascii=False)
    assert {group["id"] for group in answer.body["settings"]} >= {"telegram", "poll", "menu"}


def test_the_desktop_menu_saves_connections(root, monkeypatch):
    monkeypatch.setattr(bot_control, "bot_processes", lambda _root: [])

    answer = api(root, True).handle("POST", "/api/admin/settings", key="k",
                                    body={"changes": {"TELEGRAM_CHAT_ID": "-42"}})

    assert answer.status == 200 and answer.body["changed"] == ["TELEGRAM_CHAT_ID"]
    assert "TELEGRAM_CHAT_ID=-42" in (root / ".env").read_text(encoding="utf-8")


def test_only_known_folders_can_be_opened(root, monkeypatch):
    opened = []
    monkeypatch.setattr(bot_control, "open_folder", opened.append)

    assert api(root, True).handle("POST", "/api/admin/open", key="k",
                                  body={"what": "logs"}).status == 200
    assert api(root, True).handle("POST", "/api/admin/open", key="k",
                                  body={"what": "C:/Windows"}).status == 400
    assert opened == [root / "logs"]


# ------------------------------------------------------------------ окно на компьютере

def test_the_window_server_has_the_settings_tab_and_only_listens_here(root, monkeypatch):
    import urllib.request

    from navisphere import desktop

    monkeypatch.setattr(bot_control, "bot_processes", lambda _root: [])
    server = desktop.build_server(root)
    server.start()
    try:
        assert server.base_url.startswith("http://127.0.0.1:")
        page = urllib.request.urlopen(server.base_url + "/", timeout=5).read().decode("utf-8")
        state = json.loads(urllib.request.urlopen(server.menu_url.replace("/?", "/api/state?"),
                                                  timeout=5).read())
        admin = json.loads(urllib.request.urlopen(server.menu_url.replace("/?", "/api/admin?"),
                                                  timeout=5).read())
    finally:
        server.stop()

    assert 'id="tab-settings"' in page
    assert state["admin"] is True and admin["bot"]["running"] is False


# ------------------------------------------------------------------ один запуск

def test_opening_the_window_starts_the_bot(root, monkeypatch):
    from navisphere import desktop

    started = []
    monkeypatch.setattr(bot_control, "bot_processes", lambda _root, **_k: [])
    monkeypatch.setattr(bot_control, "start", lambda _root, **_k: started.append(1))

    assert desktop.ensure_bot(root) == "started" and started == [1]


def test_a_running_bot_is_not_started_twice(root, monkeypatch):
    from navisphere import desktop

    monkeypatch.setattr(bot_control, "bot_processes", lambda _root, **_k: [object()])
    monkeypatch.setattr(bot_control, "start", lambda *_a, **_k: pytest.fail("уже работает"))

    assert desktop.ensure_bot(root) == "running"


def test_without_telegram_the_bot_waits_for_settings(tmp_path, monkeypatch):
    from navisphere import desktop

    (tmp_path / ".env").write_text("POLL_INTERVAL_SECONDS=1\n", encoding="utf-8")
    monkeypatch.setattr(bot_control, "bot_processes", lambda _root, **_k: [])
    monkeypatch.setattr(bot_control, "start", lambda *_a, **_k: pytest.fail("без токена не запускать"))

    assert desktop.ensure_bot(tmp_path) == "needs-settings"


@pytest.mark.parametrize("answer, closes, stops", [(6, True, True), (7, True, False),
                                                   (2, False, False)])
def test_closing_the_window_asks_about_the_bot(root, monkeypatch, answer, closes, stops):
    from navisphere import desktop

    stopped = []
    monkeypatch.setattr(bot_control, "bot_processes", lambda _root, **_k: [object()])
    monkeypatch.setattr(bot_control, "stop", lambda _root, **_k: stopped.append(1))

    assert desktop.may_close(root, ask=lambda _text: answer) is closes
    assert bool(stopped) is stops


def test_closing_without_a_running_bot_asks_nothing(root, monkeypatch):
    from navisphere import desktop

    monkeypatch.setattr(bot_control, "bot_processes", lambda _root, **_k: [])

    assert desktop.may_close(root, ask=lambda _text: pytest.fail("спрашивать не о чем")) is True


def test_autostart_starts_only_the_bot(root, monkeypatch):
    """Вход в Windows: бот ищет грузы, окно не выскакивает."""
    from navisphere import desktop

    calls = []
    monkeypatch.setattr(desktop, "ensure_bot", lambda _root: calls.append("bot") or "started")
    monkeypatch.setattr(desktop, "_open_window", lambda _root, **_k: calls.append("window"))
    monkeypatch.setattr(desktop, "project_root", lambda: root)

    assert desktop.main(["--background"]) == 0
    assert calls == ["bot"]


def test_the_window_opens_after_the_bot(root, monkeypatch):
    from navisphere import desktop

    calls = []
    monkeypatch.setattr(desktop, "ensure_bot", lambda _root: calls.append("bot") or "started")
    monkeypatch.setattr(desktop, "_open_window", lambda _root, **_k: calls.append("window"))
    monkeypatch.setattr(desktop, "project_root", lambda: root)

    assert desktop.main([]) == 0
    assert calls == ["bot", "window"]

"""Подключение к Chrome пользователя: поиск браузера и состояние отладочного порта."""

import pytest

from navisphere import browser
from navisphere.browser import cdp_url, cdp_version, find_chrome, require_attached
from navisphere.errors import ConfigError, SessionExpired

# Настоящий запуск через Windows: conftest подменяет его во всех тестах.
REAL_LAUNCH_OUTSIDE = browser._launch_outside


def test_cdp_url_is_loopback_only():
    """Отладочный порт не должен смотреть наружу."""
    assert cdp_url(9222) == "http://127.0.0.1:9222"


def test_explicit_chrome_path_wins(tmp_path, monkeypatch):
    chrome = tmp_path / "chrome.exe"
    chrome.write_text("", encoding="utf-8")
    monkeypatch.setattr(browser, "WINDOWS_CHROME_PATHS", ())
    monkeypatch.setattr(browser, "POSIX_CHROME_PATHS", ())

    assert find_chrome(str(chrome)) == chrome


def test_missing_explicit_chrome_path_is_reported(tmp_path):
    with pytest.raises(ConfigError, match="CHROME_PATH"):
        find_chrome(str(tmp_path / "нет-такого.exe"))


def test_chrome_not_found_explains_how_to_fix(monkeypatch):
    monkeypatch.setattr(browser, "WINDOWS_CHROME_PATHS", ())
    monkeypatch.setattr(browser, "POSIX_CHROME_PATHS", ())
    monkeypatch.setattr(browser, "WINDOWS_EDGE_PATHS", ())
    monkeypatch.setattr(browser, "POSIX_EDGE_PATHS", ())

    with pytest.raises(ConfigError, match="CHROME_PATH="):
        find_chrome()


def test_edge_is_used_when_there_is_no_chrome(tmp_path, monkeypatch):
    """На чужом компьютере Chrome может не стоять, а Edge в Windows есть всегда."""
    edge = tmp_path / "msedge.exe"
    edge.write_text("", encoding="utf-8")
    monkeypatch.setattr(browser, "WINDOWS_CHROME_PATHS", (str(tmp_path / "chrome.exe"),))
    monkeypatch.setattr(browser, "POSIX_CHROME_PATHS", (str(tmp_path / "chrome"),))
    monkeypatch.setattr(browser, "WINDOWS_EDGE_PATHS", (str(edge),))
    monkeypatch.setattr(browser, "POSIX_EDGE_PATHS", (str(edge),))

    assert find_chrome() == edge


def test_cdp_version_returns_none_when_nothing_listens():
    # 9 — зарезервированный discard-порт, на нём заведомо нет отладчика.
    assert cdp_version(9) is None


def test_a_closed_chrome_is_not_a_reason_to_stop_the_bot(monkeypatch):
    """Раньше закрытый Chrome считался «нужен вход» — и бот останавливался насовсем."""
    from navisphere.errors import BrowserUnavailable

    monkeypatch.setattr(browser, "cdp_version", lambda _port: None)

    with pytest.raises(BrowserUnavailable, match="9222") as caught:
        require_attached(9222)
    assert not isinstance(caught.value, SessionExpired)


def test_require_attached_returns_version(monkeypatch):
    monkeypatch.setattr(browser, "cdp_version", lambda _port: {"Browser": "Chrome/152"})
    assert require_attached(9222)["Browser"] == "Chrome/152"


def test_launch_chrome_passes_port_and_profile(tmp_path, monkeypatch):
    captured = {}
    monkeypatch.setattr(browser.subprocess, "Popen",
                        lambda command, **_kw: captured.update(command=command))

    browser.launch_chrome(tmp_path / "chrome.exe", tmp_path / "profile", 9333,
                          "https://www.navispherecarrier.com/")
    command = captured["command"]

    assert "--remote-debugging-port=9333" in command
    assert any(arg.startswith("--user-data-dir=") for arg in command)
    assert command[-1].endswith("navispherecarrier.com/")
    assert (tmp_path / "profile").is_dir(), "профиль создаётся заранее"


def test_chrome_is_detached_from_the_bot_process(tmp_path, monkeypatch):
    """Остановка бота не должна закрывать браузер с настроенными вкладками."""
    captured = {}
    monkeypatch.setattr(browser.os, "name", "nt")
    monkeypatch.setattr(browser.subprocess, "Popen",
                        lambda command, **kwargs: captured.update(kwargs))

    browser.launch_chrome(tmp_path / "chrome.exe", tmp_path / "p", 9222, "https://x/")

    assert captured["creationflags"] != 0


def test_launch_falls_back_when_detaching_is_not_allowed(tmp_path, monkeypatch):
    attempts = []

    def popen(command, **kwargs):
        attempts.append(kwargs)
        if "creationflags" in kwargs and len(attempts) == 1:
            raise OSError("job object forbids breakaway")

    monkeypatch.setattr(browser.subprocess, "Popen", popen)
    # Запуск через Windows не вышел — остаётся обычный запуск.
    monkeypatch.setattr(browser, "_launch_outside", lambda _command: False)

    browser.launch_chrome(tmp_path / "chrome.exe", tmp_path / "p", 9222, "https://x/")

    assert len(attempts) == 2, "должен быть запасной запуск"


def test_the_bots_chrome_does_not_put_tabs_to_sleep(tmp_path, monkeypatch):
    """Усыплённая фоновая вкладка не отвечает — из-за неё виснет подключение."""
    captured = {}
    monkeypatch.setattr(browser.subprocess, "Popen",
                        lambda command, **_kw: captured.update(command=command))

    browser.launch_chrome(tmp_path / "chrome.exe", tmp_path / "profile", 9222, "https://x.test")

    flags = " ".join(captured["command"])
    assert "--disable-renderer-backgrounding" in flags
    assert "--disable-background-timer-throttling" in flags


# ------------------------------------------- живая вкладка или зависшая

def _fake_tab(answer: bool):
    """Канал отладки вкладки: отвечает на запрос или молчит, как зависшая."""
    import json
    import threading

    from websockets.sync.server import serve

    def handler(channel):
        for raw in channel:
            request = json.loads(raw)
            if answer:
                channel.send(json.dumps({"id": request["id"], "result": {"result": {"value": 1}}}))

    server = serve(handler, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.socket.getsockname()[1]
    return server, f"ws://127.0.0.1:{port}/devtools/page/X"


def test_a_live_tab_answers():
    server, address = _fake_tab(answer=True)
    try:
        assert browser.tab_answers({"webSocketDebuggerUrl": address}, timeout=2)
    finally:
        server.shutdown()


def test_a_frozen_tab_is_noticed_quickly():
    import time

    server, address = _fake_tab(answer=False)
    started = time.monotonic()
    try:
        assert not browser.tab_answers({"webSocketDebuggerUrl": address}, timeout=1)
    finally:
        server.shutdown()
    assert time.monotonic() - started < 5, "секунды, а не три минуты"


def test_only_frozen_tabs_are_reported(monkeypatch):
    tabs = [{"id": "A", "url": "https://a"}, {"id": "B", "url": "https://b"}]
    monkeypatch.setattr(browser, "list_tabs", lambda _port: tabs)

    frozen = browser.stuck_tabs(9222, answers=lambda tab: tab["id"] == "A")

    assert [tab["id"] for tab in frozen] == ["B"]


# ------------------------------------------------ куки переживают перезапуск

@pytest.mark.parametrize("existing", [True, False])
def test_chrome_always_keeps_its_session(tmp_path, monkeypatch, existing):
    """С этим флагом Chrome хранит сессионные куки — входы на биржи — между запусками.

    Даже для нового профиля: иначе вход, сделанный в первом сеансе, не сохранится.
    """
    captured = {}
    monkeypatch.setattr(browser.subprocess, "Popen",
                        lambda command, **_kw: captured.update(command=command))
    profile = tmp_path / "profile"
    if existing:
        (profile / "Default").mkdir(parents=True)

    browser.launch_chrome(tmp_path / "chrome.exe", profile, 9222, "https://x.test")

    assert "--restore-last-session" in captured["command"]
    assert not (profile / "Default" / "Preferences").exists() or existing,         "файл настроек Chrome не трогаем — он защищён и сбрасывается"


# ---------------------------------- Chrome не умирает вместе с окном бота

def test_on_windows_chrome_is_started_outside_the_bots_window(tmp_path, monkeypatch):
    """Иначе закрытие окна бота убивало его Chrome — жёстко, и свежие куки терялись."""
    outside = []
    monkeypatch.setattr(browser.os, "name", "nt")
    monkeypatch.setattr(browser.subprocess, "Popen",
                        lambda *_a, **_k: pytest.fail("потомком окна бота Chrome не запускаем"))
    monkeypatch.setattr(browser, "_launch_outside", lambda command: outside.append(command) or True)

    browser.launch_chrome(tmp_path / "chrome.exe", tmp_path / "profile", 9222, "https://x.test")

    assert outside and "--remote-debugging-port=9222" in outside[0]


def test_if_windows_refuses_the_old_way_still_works(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(browser.os, "name", "nt")
    monkeypatch.setattr(browser, "_launch_outside", lambda _command: False)
    monkeypatch.setattr(browser.subprocess, "Popen",
                        lambda command, **kwargs: started.append(kwargs))

    browser.launch_chrome(tmp_path / "chrome.exe", tmp_path / "profile", 9222, "https://x.test")

    assert started and started[0].get("creationflags")


def test_the_outside_launch_quotes_paths_with_spaces(monkeypatch):
    seen = {}

    class Done:
        returncode = 0
        stdout = "0"

    def run(command, **_kwargs):
        seen["command"] = command
        return Done()

    monkeypatch.setattr(browser.subprocess, "run", run)

    assert REAL_LAUNCH_OUTSIDE([r"C:\Program Files\Google\Chrome\chrome.exe",
                                    r"--user-data-dir=C:\Users\O'Neil\profile"])
    script = seen["command"][-1]
    assert '"C:\Program Files\Google\Chrome\chrome.exe"' in script
    assert "O''Neil" in script, "апостроф в пути не ломает команду PowerShell"

"""Расширение и вкладка, которой никто никогда не видел.

Playwright объявляет каждую вкладку видимой, поэтому здесь Chromium запущен обычным процессом и
управлять им некому: вкладки открывает только расширение, а что дошло до чата — говорит сам
поддельный Google Chat.
"""

import socket
import subprocess
import time

import pytest

import fake_gchat
from fake_gchat import chromium_args, fake_chat
from navisphere.gchat_extension import write_extension
from navisphere.gchat_relay import ExtensionRelay

KEY = "e2e-key-" + "x" * 24
UBER = "https://chat.google.com/room/UBERuber999"
SHY = "https://chat.google.com/room/SHYshy1"


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait(condition, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def relay(tmp_path):
    playwright_api = pytest.importorskip("playwright.sync_api")
    with playwright_api.sync_playwright() as play:
        chrome = play.chromium.executable_path
    fake_gchat.SENT.clear()
    relay = ExtensionRelay(port=free_port(), key=KEY, connect_wait=20, answer_wait=40).start()
    folder = write_extension(tmp_path, port=relay.port, key=KEY)
    with fake_chat() as chat_port:
        try:
            browser = subprocess.Popen(
                [chrome, "--headless=new", f"--user-data-dir={tmp_path / 'profile'}", "--no-first-run",
                 *chromium_args(folder, chat_port), "about:blank"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            relay.close()
            pytest.skip(f"Chromium от Playwright недоступен: {exc}")
        try:
            assert wait(lambda: relay.connected, 20), "расширение не подключилось"
            yield relay
        finally:
            browser.terminate()
            browser.wait(15)
            relay.close()


def sent():
    return [(item["chat"], item["text"]) for item in fake_gchat.SENT]


def ready(relay, key):
    return any(tab["key"] == key and tab["state"] == "ready" for tab in relay.tabs)


def test_a_number_leaves_from_a_tab_nobody_has_ever_seen(relay):
    relay.keep_ready([UBER])
    assert wait(lambda: ready(relay, "UBERuber999"), 15), relay.tabs

    relay(UBER, "1 - d")

    assert wait(lambda: sent() == [("UBERuber999", "1 - d")], 3), sent()


def test_a_page_that_draws_itself_only_when_seen_is_ready_too(relay):
    """Google Chat может не рисовать чат, пока вкладку не открыли: показываем её странице сами."""
    relay.keep_ready([SHY])
    assert wait(lambda: ready(relay, "SHYshy1"), 15), relay.tabs

    relay(SHY, "1 - d")
    relay(SHY, "2 - d")

    assert wait(lambda: sent() == [("SHYshy1", "1 - d"), ("SHYshy1", "2 - d")], 3), sent()


def test_a_press_does_not_wait_for_the_page_to_be_seen(relay):
    """То же, но вкладки ещё не было: номер уходит и без подготовки."""
    relay(SHY, "1 - d")

    assert wait(lambda: sent() == [("SHYshy1", "1 - d")], 3), sent()

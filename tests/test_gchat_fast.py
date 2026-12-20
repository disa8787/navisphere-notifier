"""Мост к расширению без ожиданий: номер уходит сразу, разные чаты — одновременно.

17.12: нажатие ждало до 0,3 с, пока мост «проснётся», а чаты разных брокеров стояли в
общей очереди друг за другом.
"""

import json
import socket
import threading
import time

import pytest
from websockets.sync.client import connect

from navisphere.gchat import GChatError
from navisphere.gchat_relay import ExtensionRelay

KEY = "k" * 32
EXTENSION = "chrome-extension://abcdefghijklmnop"
UBER_CHAT = "https://chat.google.com/room/UBERuber999"
ECHO_CHAT = "https://chat.google.com/dm/ECHOecho777"


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_for(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


class Extension:
    """Подставное расширение: что получило и когда; отвечает, когда велят."""

    def __init__(self, relay, *, version="1.4.0", tabs=None, answers=True):
        self.got, self.at = [], []
        self.answers = answers
        self.ws = connect(f"ws://127.0.0.1:{relay.port}/", origin=EXTENSION)
        self.send({"type": "hello", "key": KEY, "version": version})
        if tabs is not None:
            self.send({"type": "tabs", "items": tabs})
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def send(self, message):
        self.ws.send(json.dumps(message))

    def _read(self):
        try:
            while True:
                message = json.loads(self.ws.recv())
                self.at.append(time.perf_counter())
                self.got.append(message)
                if message["type"] == "post" and self.answers:
                    self.done(message)
        except Exception:  # noqa: BLE001 — закрыли
            return

    def done(self, job, **extra):
        self.send({"type": "done", "id": job["id"], "ok": True, **extra})

    def posts(self):
        return [message for message in self.got if message["type"] == "post"]

    def close(self):
        self.ws.close()


@pytest.fixture
def bridge():
    relays = []

    def make(**kwargs):
        relay = ExtensionRelay(port=free_port(), key=KEY,
                               **{"connect_wait": 3, "answer_wait": 5, **kwargs}).start()
        relays.append(relay)
        return relay

    yield make
    for relay in relays:
        relay.close()


def test_the_number_leaves_at_once(bridge):
    """Мост не ждёт своего «шага»: от вызова до расширения — миллисекунды."""
    relay = bridge()
    chrome = Extension(relay)
    assert wait_for(lambda: relay.connected)
    waits = []
    for number in range(6):
        time.sleep(0.07 * (number + 1))             # нажимают в любой момент
        started = time.perf_counter()
        relay(UBER_CHAT, f"{number} - d")
        waits.append(chrome.at[-1] - started)

    assert max(waits) < 0.1, f"ждали до {max(waits):.2f} с"


def test_two_brokers_are_written_at_the_same_time(bridge):
    relay = bridge()
    chrome = Extension(relay, answers=False)        # пока не велят — не отвечает
    assert wait_for(lambda: relay.connected)
    finished = []
    for url, text in ((UBER_CHAT, "1 - d"), (ECHO_CHAT, "2 - d")):
        threading.Thread(target=lambda u=url, t=text: finished.append((relay(u, t), t)),
                         daemon=True).start()

    assert wait_for(lambda: len(chrome.posts()) == 2), "второй чат не ждёт первого"
    first, second = chrome.posts()
    chrome.done(second)
    assert wait_for(lambda: finished == [(None, second["text"])])
    chrome.done(first)
    assert wait_for(lambda: len(finished) == 2)


def test_a_connection_lost_on_the_way_is_said_at_once(bridge):
    relay = bridge(answer_wait=30)
    chrome = Extension(relay, answers=False)
    assert wait_for(lambda: relay.connected)
    problems = []

    def press():
        try:
            relay(UBER_CHAT, "1 - d")
        except GChatError as exc:
            problems.append(str(exc))

    threading.Thread(target=press, daemon=True).start()
    assert wait_for(lambda: chrome.posts())
    chrome.close()

    assert wait_for(lambda: problems, 3), "30 секунд молчать незачем"
    assert "оборвалась" in problems[0] and "проверьте чат" in problems[0]


def test_open_chats_are_known_by_name(bridge):
    told = []
    relay = bridge(on_change=lambda: told.append(1))
    Extension(relay, tabs=[
        {"key": "UBERuber999", "url": UBER_CHAT, "title": "Mike — Uber Freight", "state": "ready"},
        {"key": "x", "url": "https://evil.test/room/AAAAAAAA", "title": "чужое"},
        "мусор"])

    assert wait_for(lambda: relay.tabs)
    assert relay.tabs == [{"key": "UBERuber999", "url": UBER_CHAT, "title": "Mike — Uber Freight",
                           "state": "ready"}]
    assert told, "меню узнаёт о переменах"


def test_the_browser_where_the_chat_is_open_gets_the_number(bridge):
    relay = bridge()
    first = Extension(relay, tabs=[{"key": "UBERuber999", "url": UBER_CHAT, "title": "Uber"}])
    second = Extension(relay, tabs=[{"key": "ECHOecho777", "url": ECHO_CHAT, "title": "Echo"}])
    assert wait_for(lambda: len(relay.tabs) == 2)

    relay(UBER_CHAT, "1 - d")
    relay(ECHO_CHAT, "2 - d")

    assert [job["text"] for job in first.posts()] == ["1 - d"]
    assert [job["text"] for job in second.posts()] == ["2 - d"]


def test_brokers_chats_are_kept_ready_from_the_start(bridge):
    """Вкладки чатов расширение открывает заранее — а не когда уже нажали."""
    relay = bridge()
    relay.keep_ready([UBER_CHAT, ECHO_CHAT])
    chrome = Extension(relay)

    assert wait_for(lambda: any(m["type"] == "chats" for m in chrome.got))
    asked = [m for m in chrome.got if m["type"] == "chats"]
    assert asked[0]["urls"] == [UBER_CHAT, ECHO_CHAT]

    relay.keep_ready([ECHO_CHAT])
    assert wait_for(lambda: [m["urls"] for m in chrome.got if m["type"] == "chats"][-1]
                    == [ECHO_CHAT])


def test_an_extension_that_left_is_forgotten(bridge):
    relay = bridge()
    chrome = Extension(relay, tabs=[{"key": "UBERuber999", "url": UBER_CHAT, "title": "Uber"}])
    assert wait_for(lambda: relay.tabs)

    chrome.close()

    assert wait_for(lambda: not relay.connected)
    assert relay.tabs == []


def test_a_browser_that_asks_to_sign_in_gives_way_to_the_signed_in_one(bridge):
    """Два браузера с расширением: во втором Google просит войти — пишет первый."""
    relay = bridge()
    signed_in = Extension(relay)
    relay.keep_ready([UBER_CHAT])
    assert wait_for(lambda: [m for m in signed_in.got if m["type"] == "chats"])
    signed_in.send({"type": "tabs", "items": [
        {"key": "UBERuber999", "url": UBER_CHAT, "title": "Uber", "state": "ready"}]})
    assert wait_for(lambda: relay.tabs)
    signed_out = Extension(relay, tabs=[
        {"key": "UBERuber999", "url": UBER_CHAT, "title": "", "state": "login"}])
    assert wait_for(lambda: len(relay._clients) == 2 and relay._clients[-1].tabs)

    relay(UBER_CHAT, "1 - d")

    assert [job["text"] for job in signed_in.posts()] == ["1 - d"]
    assert signed_out.posts() == []
    assert relay.tabs[0]["state"] == "ready", "меню видит чат, в который и пойдёт номер"


def test_only_one_browser_keeps_a_chat_open(bridge):
    """Второй браузер подключился — первый свой чат держать перестаёт, а не открывает оба."""
    relay = bridge()
    first = Extension(relay)
    relay.keep_ready([UBER_CHAT, ECHO_CHAT])
    assert wait_for(lambda: first.got and first.got[-1].get("urls") == [UBER_CHAT, ECHO_CHAT])
    first.send({"type": "tabs", "items": [
        {"key": "UBERuber999", "url": UBER_CHAT, "title": "Uber", "state": "ready"}]})
    assert wait_for(lambda: relay.tabs)

    second = Extension(relay)

    assert wait_for(lambda: any(m["type"] == "chats" for m in second.got))
    assert second.got[-1]["urls"] == [ECHO_CHAT], "чат Uber уже открыт в первом"
    assert wait_for(lambda: first.got[-1].get("urls") == [UBER_CHAT])

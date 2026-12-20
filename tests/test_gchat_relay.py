"""Кнопка «В G-chat» через расширение в обычном браузере человека.

Google Chat у человека открыт в своём браузере — туда и пишем. Бот держит мост на
127.0.0.1, расширение подключается к нему с ключом и печатает номер груза в чат.
"""

import json
import socket
import threading

import pytest
from websockets.sync.client import connect

from navisphere.gchat import GChatError
from navisphere.gchat_extension import MANIFEST, write_extension
from navisphere.gchat_relay import ExtensionRelay, relay_key

KEY = "k" * 32
EXTENSION = "chrome-extension://abcdefghijklmnop"


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def relay():
    joined = []
    bridge = ExtensionRelay(port=free_port(), key=KEY, connect_wait=3, answer_wait=3,
                            on_first_connect=lambda: joined.append(1)).start()
    bridge.joined = joined
    yield bridge
    bridge.close()


def extension(relay, *, key=KEY, origin=EXTENSION, answer=lambda job: {"ok": True}):
    """Расширение: подключается, здоровается и отвечает на задания."""
    seen = []
    ready = threading.Event()

    def run():
        try:
            with connect(f"ws://127.0.0.1:{relay.port}/", origin=origin) as ws:
                ws.send(json.dumps({"type": "hello", "key": key}))
                ready.set()
                while True:
                    message = json.loads(ws.recv(timeout=5))
                    if message["type"] == "post":
                        seen.append(message)
                        reply = answer(message)
                        if reply is not None:
                            ws.send(json.dumps({"type": "done", "id": message["id"], **reply}))
        except Exception:  # noqa: BLE001 — соединение закрыли — расширение «ушло»
            ready.set()

    threading.Thread(target=run, daemon=True).start()
    ready.wait(3)
    return seen


ROOM = "https://chat.google.com/room/AAAAbbbb123"


def test_the_extension_types_the_number_and_the_bot_hears_back(relay):
    seen = extension(relay)

    relay(ROOM, "514873219 - d")

    assert seen == [{"type": "post", "id": "1", "url": ROOM, "text": "514873219 - d"}]
    assert relay.joined == [1], "о подключении говорим один раз"


def test_the_extensions_reason_reaches_the_person(relay):
    extension(relay, answer=lambda _job: {"ok": False,
                                          "reason": "в поле ввода ваш черновик — не трогаю его"})

    with pytest.raises(GChatError, match="черновик"):
        relay(ROOM, "1 - d")


def test_a_wrong_key_is_not_let_in(relay):
    extension(relay, key="чужой" * 8)

    with pytest.raises(GChatError, match="не на связи"):
        relay(ROOM, "1 - d")


def test_a_web_page_cannot_connect_even_with_the_key(relay):
    """Сайты из браузера тоже умеют стучаться на 127.0.0.1 — их не пускаем."""
    seen = extension(relay, origin="https://evil.test")

    with pytest.raises(GChatError, match="не на связи"):
        relay(ROOM, "1 - d")
    assert seen == []


def test_silence_from_the_extension_is_reported(relay):
    extension(relay, answer=lambda _job: None)

    with pytest.raises(GChatError, match="не ответило"):
        relay(ROOM, "1 - d")


def test_before_the_first_connect_it_says_how_to_install(tmp_path):
    bridge = ExtensionRelay(port=free_port(), key=KEY, connect_wait=0.2,
                            folder=tmp_path / "gchat-extension").start()
    try:
        with pytest.raises(GChatError, match="Загрузить распакованное.*gchat-extension"):
            bridge(ROOM, "1 - d")
    finally:
        bridge.close()


def test_a_busy_port_is_explained():
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        bridge = ExtensionRelay(port=taken.getsockname()[1], key=KEY).start()

        with pytest.raises(GChatError, match="занят"):
            bridge(ROOM, "1 - d")


# ------------------------------------------------------------------ ключ и файлы расширения

def test_the_key_is_made_once_and_kept(tmp_path):
    first = relay_key(tmp_path / "gchat_key.txt")
    assert len(first) >= 20 and relay_key(tmp_path / "gchat_key.txt") == first


def test_the_extension_folder_carries_the_bridge_address_and_key(tmp_path):
    folder = write_extension(tmp_path, port=8766, key=KEY)

    config = (folder / "config.js").read_text(encoding="utf-8")
    assert '"port": 8766' in config and KEY in config
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert manifest == MANIFEST
    # Только нужное: ни кук, ни истории, ни всех сайтов подряд. debugger — чтобы
    # печатать настоящими нажатиями: «ненастоящие» Google Chat не принимает.
    assert set(manifest["permissions"]) == {"alarms", "scripting", "debugger"}
    assert all(host.startswith(("https://chat.google.com", "https://mail.google.com",
                                "http://127.0.0.1")) for host in manifest["host_permissions"])
    assert "importScripts('config.js'" in (folder / "background.js").read_text(encoding="utf-8")


def test_rewriting_the_same_files_does_not_touch_them(tmp_path):
    folder = write_extension(tmp_path, port=8766, key=KEY)
    stamp = (folder / "background.js").stat().st_mtime_ns

    write_extension(tmp_path, port=8766, key=KEY)

    assert (folder / "background.js").stat().st_mtime_ns == stamp


def test_an_old_extension_that_cannot_update_itself_is_reported_once():
    told = []
    bridge = ExtensionRelay(port=free_port(), key=KEY, connect_wait=3, answer_wait=3,
                            on_outdated=told.append).start()
    try:
        extension(bridge)                     # без версии в приветствии — как 1.0.0
        extension(bridge)
        bridge(ROOM, "1 - d")
        assert told == ["1.0.0"]
    finally:
        bridge.close()


def test_the_popup_switch_reaches_the_bot_and_gets_the_state_back():
    state = {"autosend": False}

    def control(message):
        if message["type"] == "autosend":
            state["autosend"] = message["on"]
        return {"autosend": state["autosend"], "chat": ROOM}

    bridge = ExtensionRelay(port=free_port(), key=KEY, on_control=control).start()
    try:
        with connect(f"ws://127.0.0.1:{bridge.port}/", origin=EXTENSION) as ws:
            ws.send(json.dumps({"type": "hello", "key": KEY, "version": "1.2.0"}))
            assert json.loads(ws.recv(timeout=3))["type"] == "welcome"
            ws.send(json.dumps({"type": "state", "id": "q1"}))
            first = json.loads(ws.recv(timeout=3))
            ws.send(json.dumps({"type": "autosend", "on": True, "id": "q2"}))
            second = json.loads(ws.recv(timeout=3))

        assert first == {"type": "state", "id": "q1", "autosend": False, "chat": ROOM}
        assert second["id"] == "q2" and second["autosend"] is True
        assert state == {"autosend": True}
    finally:
        bridge.close()

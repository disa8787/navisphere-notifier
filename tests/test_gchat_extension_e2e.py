"""Сквозная проверка расширения в настоящем Chromium.

Расширение загружается в отдельный Chromium от Playwright (не браузер человека и не
браузер бота). Имя chat.google.com в этом Chromium ведёт на локальный HTTPS-сервер
со страницей «чата» — поле ввода и кнопка «Send» (сертификат самоподписанный, из
tests/fixtures, и признаётся только этим тестовым Chromium). Проверяется вся
цепочка: бот → мост → расширение → вкладка → отправлено. Без Chromium от
Playwright тест пропускается.
"""

import http.server
import socket
import ssl
import threading
import time
from pathlib import Path

import pytest

from navisphere.gchat import GChatError
from navisphere.gchat_extension import write_extension
from navisphere.gchat_relay import ExtensionRelay

playwright_api = pytest.importorskip("playwright.sync_api")

KEY = "e2e-key-" + "x" * 24
CHAT = "https://chat.google.com/u/0/app/chat/AAAAbbbb123"
LINK = "https://chat.google.com/room/AAAAbbbb123"      # та же комната, ссылка старого вида

FAKE_CHAT = """<!doctype html><html><body>
<div id="list"></div>
<div class="composer">
  <div role="textbox" contenteditable="true" aria-label="Message Navisphere"
       style="width:600px;height:40px;border:1px solid #999"></div>
  <button aria-label="Send message">Send</button>
</div>
<script>
  // Как настоящий Google Chat: «ненастоящие» нажатия из скриптов не отправляют.
  const box = document.querySelector('[role=textbox]');
  const send = () => {
    const text = box.innerText.trim();
    if (!text) return;
    const item = document.createElement('div');
    item.className = 'msg';
    item.textContent = text;
    document.getElementById('list').appendChild(item);
    box.textContent = '';
  };
  document.querySelector('button').addEventListener('click', (event) => {
    if (event.isTrusted) send();
  });
  box.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && event.isTrusted) { event.preventDefault(); send(); }
  });
</script>
</body></html>"""


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


FIXTURES = Path(__file__).with_name("fixtures")


class FakeChat(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 — так зовёт http.server
        body = FAKE_CHAT.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        return None


@pytest.fixture
def fake_chat_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeChat)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(FIXTURES / "fake_chat_cert.pem", FIXTURES / "fake_chat_key.pem")
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()


@pytest.fixture
def browser_with_extension(tmp_path, fake_chat_server):
    port = free_port()
    names = {"ch_contact": "CH — Contact CHR", "ch_online": "CH — Online only", "echo": "Echo"}
    switch = {"on": set(), "asked": []}

    def control(message):
        switch["asked"].append(message["type"])
        if message["type"] == "autosend":
            (switch["on"].add if message["on"] else switch["on"].discard)(message["channel"])
        return {"channels": [{"id": key, "name": name, "on": key in switch["on"]}
                             for key, name in names.items()],
                "chat": LINK, "text": "номер - d",
                "recent": [{"at": "18:42", "text": "572884185 - d", "ok": True, "auto": True}]}

    relay = ExtensionRelay(port=port, key=KEY, connect_wait=20, answer_wait=40,
                           on_control=control).start()
    relay.switch = switch
    folder = write_extension(tmp_path, port=port, key=KEY)
    with playwright_api.sync_playwright() as p:
        try:
            context = p.chromium.launch_persistent_context(
                str(tmp_path / "profile"), channel="chromium", headless=True,
                ignore_https_errors=True,
                args=[f"--disable-extensions-except={folder}", f"--load-extension={folder}",
                      f"--host-resolver-rules=MAP chat.google.com 127.0.0.1:{fake_chat_server}",
                      "--ignore-certificate-errors"])
        except Exception as exc:  # noqa: BLE001 — нет Chromium от Playwright
            relay.close()
            pytest.skip(f"Chromium от Playwright недоступен: {exc}")
        try:
            yield context, relay
        finally:
            context.close()
            relay.close()


def wait_for(condition, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.2)
    return False


def press_button(context, relay, text):
    """Нажатие кнопки: бот ждёт ответа в своём потоке, а Playwright тем временем
    отвечает на запросы вкладок (подменённый chat.google.com) — в главном."""
    outcome = {}

    def run():
        try:
            relay(LINK, text)
            outcome["ok"] = True
        except GChatError as exc:
            outcome["error"] = exc

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    pump = context.pages[0]
    deadline = time.monotonic() + 45
    while worker.is_alive() and time.monotonic() < deadline:
        pump.wait_for_timeout(200)
    if "error" in outcome:
        raise outcome["error"]
    assert outcome.get("ok"), "бот не дождался ответа расширения"


def test_the_number_lands_in_the_open_chat_tab(browser_with_extension):
    context, relay = browser_with_extension
    tab = context.new_page()
    tab.goto(CHAT)
    assert wait_for(lambda: relay.connected), "расширение подключилось к боту"

    press_button(context, relay, "514873219 - d")

    assert tab.locator(".msg").all_inner_texts() == ["514873219 - d"]
    chats = [page for page in context.pages if "chat.google.com" in page.url]
    assert chats == [tab], "чат был открыт — новых вкладок не открывали"


def test_without_an_open_chat_the_extension_opens_it_in_the_background(browser_with_extension):
    context, relay = browser_with_extension
    assert wait_for(lambda: relay.connected)

    press_button(context, relay, "777 - d")

    chats = [page for page in context.pages if "chat.google.com" in page.url]
    assert len(chats) == 1
    assert chats[0].locator(".msg").all_inner_texts() == ["777 - d"]


def test_a_draft_in_the_box_is_left_alone(browser_with_extension):
    context, relay = browser_with_extension
    tab = context.new_page()
    tab.goto(CHAT)
    tab.locator("[role=textbox]").fill("пишу диспетчеру…")
    assert wait_for(lambda: relay.connected)

    press_button(context, relay, "1 - d")          # 17.12: раньше номер не уходил вовсе

    assert tab.locator("[role=textbox]").inner_text() == "пишу диспетчеру…"
    assert tab.locator(".msg").count() == 0
    others = [page for page in context.pages if "chat.google.com" in page.url and page != tab]
    assert [page.locator(".msg").all_inner_texts() for page in others] == [["1 - d"]]


def test_our_own_leftover_is_replaced_and_sent(browser_with_extension):
    """Прошлая попытка оставила «572859484 - d» в поле — это наш текст, а не черновик."""
    context, relay = browser_with_extension
    tab = context.new_page()
    tab.goto(CHAT)
    tab.locator("[role=textbox]").fill("572859484 - d")
    assert wait_for(lambda: relay.connected)

    press_button(context, relay, "572860001 - d")

    assert tab.locator(".msg").all_inner_texts() == ["572860001 - d"]
    assert tab.locator("[role=textbox]").inner_text() == ""


def test_the_popup_has_a_switch_per_kind_and_shows_recent_sends(browser_with_extension):
    """Окошко: «CH — Contact CHR», «CH — Online only», «Echo» и последние отправки."""
    context, relay = browser_with_extension
    assert wait_for(lambda: relay.connected)
    worker = context.service_workers[0] if context.service_workers else         context.wait_for_event("serviceworker")
    extension_id = worker.url.split("/")[2]

    popup = context.new_page()
    popup.goto(f"chrome-extension://{extension_id}/popup.html")
    popup.wait_for_function("() => !document.querySelector('#channel-ch_contact').disabled")
    for channel in ("ch_contact", "ch_online", "echo"):
        assert not popup.locator(f"#channel-{channel}").is_checked(), "по умолчанию всё выкл"
    assert "572884185 - d" in popup.locator("#recent").inner_text()

    popup.locator("#channel-ch_contact + .slider").click()
    popup.wait_for_function("() => document.querySelector('#channel-ch_contact').checked "
                            "&& !document.querySelector('#channel-ch_contact').disabled")

    assert relay.switch["on"] == {"ch_contact"}, "включилось только Contact CHR"
    assert not popup.locator("#channel-ch_online").is_checked()


def test_a_cut_off_leftover_of_ours_is_replaced_too(browser_with_extension):
    """23.10 в 23:06 в поле остался обрывок «572570412 -» — он тоже наш."""
    context, relay = browser_with_extension
    tab = context.new_page()
    tab.goto(CHAT)
    tab.locator("[role=textbox]").fill("572570412 -")
    assert wait_for(lambda: relay.connected)

    press_button(context, relay, "572884185 - d")

    assert tab.locator(".msg").all_inner_texts() == ["572884185 - d"]

"""Подставной Google Chat для проверок расширения в настоящем Chromium.

Имена chat.google.com и accounts.google.com в тестовом Chromium (не браузере человека и не
браузере бота) ведут на локальный HTTPS-сервер; сертификат самоподписанный, из
tests/fixtures, и признаётся только этим Chromium. Каким будет чат, решает его номер:

* обычный — Enter отправляет, поле пустеет;
* `SLOW…` — кнопка отправки оживает через 200 мс после текста, до этого Enter не работает;
* `DEAF…` — первый Enter пропадает;
* `SWALLOW…` — первый текст из поля пропадает: страница перерисовала его;
* `WALL…` — текст в поле не остаётся никогда;
* `BLINK…` — после отправки поле исчезает на 300 мс и возвращается;
* `VANISH…` — после отправки поле исчезает насовсем;
* `LOGIN…` — вместо чата страница входа Google;
* `OTHER…` — вместо чата главная страница (не та учётная запись);
* `BOUNCE…` — чат начал открываться, и страница сама ушла на вход Google;
* `STRAY…` — то же, но ушла на главную;
* `FLIP…` — чат открылся и заработал, а через две секунды страница ушла из него сама;
* `DRAFT…` — в поле сразу лежит черновик: он общий для всех вкладок;
* `SHY…` — поле ввода рисуется, только пока страница видна (requestAnimationFrame).

Адрес меняется раньше страницы: ещё 400 мс после перехода открыт прежний чат. В какой чат
сообщение попало на самом деле, помнит `data-chat`. О каждом сообщении страница говорит и
серверу (`SENT`) — для тестов, где в браузер заглянуть нельзя.
"""

import contextlib
import http.server
import json
import ssl
import threading
import time
from pathlib import Path

import pytest

from navisphere.gchat_extension import write_extension

FIXTURES = Path(__file__).with_name("fixtures")

PAGE = """<!doctype html><html><head><title>__TITLE__</title></head><body>
<div id="list"></div>
<div class="composer">
  <div role="textbox" contenteditable="true" aria-label="Message Navisphere"
       style="width:600px;height:40px;border:1px solid #999"></div>
  <button aria-label="Send message">Send</button>
</div>
<script>
  // Как настоящий Google Chat: «ненастоящие» нажатия из скриптов не отправляют.
  const slow = location.pathname.includes('SLOW');
  let deaf = location.pathname.includes('DEAF');
  let swallow = location.pathname.includes('SWALLOW') ? 1 : location.pathname.includes('WALL') ? 99 : 0;
  const box = document.querySelector('[role=textbox]');
  const button = document.querySelector('button');
  const composer = document.querySelector('.composer');
  button.disabled = slow;
  let view = location.pathname, going = null;
  setInterval(() => {
    if (location.pathname === view || going) return;
    going = setTimeout(() => { view = location.pathname; going = null; }, 400);
  }, 10);
  if (location.pathname.includes('DRAFT')) box.textContent = 'hi Mike';
  if (location.pathname.includes('SHY')) {
    composer.remove();
    requestAnimationFrame(() => document.body.appendChild(composer));
  }
  box.addEventListener('input', () => { if (swallow-- > 0) box.textContent = ''; });
  if (slow) box.addEventListener('input', () => setTimeout(
    () => { button.disabled = !box.innerText.trim(); }, 200));
  const send = () => {
    const text = box.innerText.trim();
    if (!text || button.disabled) return;
    if (deaf) { deaf = false; return; }
    const item = document.createElement('div');
    item.className = 'msg';
    item.textContent = text;
    item.dataset.at = performance.timeOrigin + performance.now();
    item.dataset.chat = view.split('/').pop();
    document.getElementById('list').appendChild(item);
    box.textContent = '';
    button.disabled = slow;
    fetch('/sent', {method: 'POST', body: JSON.stringify({chat: item.dataset.chat, text, at: Number(item.dataset.at)})});
    if (location.pathname.includes('VANISH')) composer.remove();
    if (location.pathname.includes('BLINK')) {
      composer.style.display = 'none';
      setTimeout(() => { composer.style.display = ''; }, 300);
    }
  };
  button.addEventListener('click', (event) => { if (event.isTrusted) send(); });
  if (location.pathname.includes('FLIP')) {
    setTimeout(() => history.replaceState({}, '', '/u/0/app/home'), 2000);
  }
  box.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && event.isTrusted) { event.preventDefault(); send(); }
  });
</script>
</body></html>"""
# Страница открылась по адресу чата и сама уходит дальше: поля ввода в ней не было.
AWAY = """<!doctype html><title>Google Chat</title><script>
  setTimeout(() => location.replace("__WHERE__"), 700);
</script>"""
NAMES = {"UBERuber999": "(2) Mike Uber - Chat", "ECHOecho777": "Echo reps - Chat"}


SENT = []


class FakeChat(http.server.BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        SENT.append(json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0))))
        self._page("")

    def do_GET(self):  # noqa: N802 — так зовёт http.server
        host, path = self.headers.get("Host", ""), self.path
        if "accounts.google.com" in host:
            return self._page("<!doctype html><title>Sign in</title><input type=email>")
        if "LOGIN" in path:
            return self._go("https://accounts.google.com/signin")
        if "OTHER" in path:
            return self._go("https://chat.google.com/u/0/app/home")
        if "BOUNCE" in path:
            return self._page(AWAY.replace("__WHERE__", "https://accounts.google.com/signin"))
        if "STRAY" in path:
            return self._page(AWAY.replace("__WHERE__", "https://chat.google.com/u/0/app/home"))
        if path.endswith("/home"):
            return self._page("<!doctype html><title>Home - Chat</title><p>Home</p>")
        title = next((name for key, name in NAMES.items() if key in path), "Google Chat")
        return self._page(PAGE.replace("__TITLE__", title))

    def _go(self, where):
        self.send_response(302)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _page(self, body):
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_args):
        return None


@contextlib.contextmanager
def fake_chat():
    """Порт подставного Google Chat."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeChat)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(FIXTURES / "fake_chat_cert.pem", FIXTURES / "fake_chat_key.pem")
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()


def chromium_args(folder, chat_port):
    hosts = ",".join(f"MAP {name} 127.0.0.1:{chat_port}"
                     for name in ("chat.google.com", "accounts.google.com"))
    return [f"--disable-extensions-except={folder}", f"--load-extension={folder}",
            f"--host-resolver-rules={hosts}", "--ignore-certificate-errors"]


@contextlib.contextmanager
def browser_with(relay, tmp_path, key):
    """Chromium с расширением, которое знает только этот мост."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    folder = write_extension(tmp_path, port=relay.port, key=key)
    with fake_chat() as chat_port, playwright_api.sync_playwright() as p:
        try:
            context = p.chromium.launch_persistent_context(
                str(tmp_path / "profile"), channel="chromium", headless=True,
                ignore_https_errors=True, args=chromium_args(folder, chat_port))
        except Exception as exc:  # noqa: BLE001 — нет Chromium от Playwright
            pytest.skip(f"Chromium от Playwright недоступен: {exc}")
        try:
            yield context
        finally:
            context.close()


def wait_in(context, condition, seconds=20):
    """Ждёт, отдавая Playwright его события: страницы он видит только из этого потока."""
    pump = context.pages[0]
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        pump.wait_for_timeout(50)
    return False

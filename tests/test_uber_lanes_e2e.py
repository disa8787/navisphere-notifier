"""Ответы Uber по одному — в настоящем браузере: быстрые не ждут зависшего."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from navisphere import uber_tab
from navisphere.uber_tab import SlowLane, page_post_many
from tests.test_menu_feed_e2e import _launch


@pytest.fixture
def server():
    """Сервер «Uber»: отвечает через столько миллисекунд, сколько попросили; None — молчит."""
    release = threading.Event()
    seen = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, body):
            data = body.encode()
            self.send_response(200)
            self.send_header("content-type", "application/json" if body[0] == "{" else "text/html")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._send("<title>Uber Freight</title>")

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append(self.headers.get("x-csrf-token"))
            if body["ms"] is None:
                release.wait(20)
                return
            time.sleep(body["ms"] / 1000)
            self._send(json.dumps({"status": "success", "data": {"ms": body["ms"]}}))

        def log_message(self, *_args):
            return None

    running = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    running.daemon_threads = True
    threading.Thread(target=running.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{running.server_port}/uber.com/freight/", seen
    release.set()
    running.shutdown()


def test_fast_lanes_do_not_wait_for_a_stuck_one(server, monkeypatch):
    sync_api = pytest.importorskip("playwright.sync_api")
    url, seen = server
    monkeypatch.setattr(uber_tab, "SILENCE_SECONDS", 1.0)
    uber_tab.PATIENCE.clear()
    came = []
    with sync_api.sync_playwright() as playwright:
        browser = _launch(playwright)
        page = browser.new_context().new_page()
        page.goto(url)
        started = time.monotonic()
        answers = page_post_many(
            page, url + "api", "search", [{"ms": 600}, {"ms": None}, {"ms": 50}, {"ms": 300}],
            names=["A", "B", "C", "D"],
            on_answer=lambda index, _answer, _more: came.append((index, time.monotonic() - started)))
        took = time.monotonic() - started
        again = page_post_many(page, url + "api", "search", [{"ms": 10}])
        browser.close()
    uber_tab.PATIENCE.clear()

    assert [index for index, _at in came] == [2, 3, 0]
    assert came[0][1] < 0.3, "первый ответ отдан сразу, а не вместе с последним"
    assert isinstance(answers[1], SlowLane) and answers[0]["data"] == {"ms": 600}
    assert took < 2.5, "зависшее направление не держит остальные"
    assert again[0]["data"] == {"ms": 10}, "вкладка после этого работает как обычно"
    assert seen == ["x"] * 5

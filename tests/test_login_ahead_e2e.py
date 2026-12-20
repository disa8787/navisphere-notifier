"""Свежий вход заранее — в настоящем браузере: вкладка «Echo» перезагружается, а вкладка «Uber»
в это время отвечает на запросы как обычно."""

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from navisphere import headers as logins
from navisphere import login_ahead
from navisphere.headers import cached_headers, cached_side_headers, headers_for_site
from navisphere.search_config import ApiSettings, DomSettings, GraphQLSettings, Lane, SearchConfig
from tests.test_menu_feed_e2e import _launch

PAGE_WAIT_MS = 1500
ECHO = """<!doctype html><title>Echo</title><script>
fetch('/count').then((r) => r.text()).then((n) => setTimeout(() => {
  for (const path of ['/api/search', '/prices/v1/quote'])
    fetch(path, {method: 'POST', headers: {authorization: 'Bearer login-' + n, 'x-api-key': path}});
}, %d));
</script>""" % PAGE_WAIT_MS


@pytest.fixture
def site():
    """Сайт: каждая загрузка страницы «Echo» получает новый вход и ходит на сервер не сразу."""
    loads = []

    class Handler(BaseHTTPRequestHandler):
        def _send(self, body):
            data = body.encode()
            self.send_response(200)
            self.send_header("content-type", "text/html")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/count":
                loads.append(time.monotonic())
                return self._send(str(len(loads)))
            return self._send(ECHO if self.path == "/echo" else "<title>Uber</title>")

        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length") or 0))
            self._send("{}")

        def log_message(self, *_args):
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield SimpleNamespace(url=f"http://127.0.0.1:{server.server_port}", loads=loads)
    server.shutdown()
    server.server_close()


def test_the_login_is_renewed_while_another_tab_is_being_read(site, monkeypatch):
    sync_api = pytest.importorskip("playwright.sync_api")
    source = SearchConfig(
        mode="graphql", find_loads_url=site.url + "/echo", lanes=(Lane(name="Л", saved_search="X"),),
        api=ApiSettings(), dom=DomSettings(),
        graphql=GraphQLSettings(url=site.url + "/api/search", kind="echo", capture="/api/search",
                                capture_also=("/prices/v",)),
        name="Echo", slug="echo", url_match="/echo")
    with sync_api.sync_playwright() as playwright:
        browser = _launch(playwright)
        context = browser.new_context()
        echo, uber = context.new_page(), context.new_page()
        echo.goto(source.find_loads_url)
        uber.goto(site.url + "/uber")
        first = headers_for_site(context, source)
        assert first["authorization"].startswith("Bearer login-")

        # «До конца входа осталось меньше минуты.»
        monkeypatch.setattr(login_ahead, "LEAD_SECONDS", logins.TOKEN_TTL_SECONDS + 1.0)
        started, reads, longest = time.monotonic(), 0, 0.0
        while cached_headers(source)["authorization"] == first["authorization"]:
            assert time.monotonic() - started < 14, "вход так и не обновился"
            moment = time.monotonic()
            login_ahead.renew_ahead(context, [source])
            assert uber.evaluate("() => new Promise((done) => setTimeout(() => done(7), 100))") == 7
            longest = max(longest, time.monotonic() - moment)
            reads += 1
        browser.close()

    assert reads >= 8, "пока вкладка ходила за входом, соседняя читалась"
    assert longest < PAGE_WAIT_MS / 1000, f"ни одно чтение не ждало страницу (самое долгое {longest:.2f} с)"
    side = cached_side_headers(source)["/prices/v"]
    assert side["authorization"] == cached_headers(source)["authorization"]
    assert side["x-api-key"] == "/prices/v1/quote"
    assert len(site.loads) == 3, "открытие, первый вход и одна перезагрузка заранее"

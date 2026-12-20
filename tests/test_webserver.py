"""Живой сервер меню: поднимается в фоне и не мешает опросу."""

import json
import urllib.error
import urllib.request

import pytest

from navisphere.webapi import Api
from navisphere.webserver import MenuServer


@pytest.fixture
def server(tmp_path):
    search = tmp_path / "search.json"
    search.write_text(json.dumps({"sources": [
        {"name": "C.H. Robinson", "slug": "ch", "url_match": "navispherecarrier.com",
         "mode": "dom", "find_loads_url": "https://www.navispherecarrier.com/find-loads",
         "dom": {"row_selector": "tr", "field_selectors": {"origin": ".o"}},
         "lanes": [{"name": "Mundelein → Dallas", "url": "https://x/?originCity=Mundelein"}]},
    ]}, ensure_ascii=False), encoding="utf-8")

    api = Api(search_path=search, status_path=tmp_path / "status.json", key="test-key")
    running = MenuServer(api=api, host="127.0.0.1", port=0)
    running.start()
    yield running
    running.stop()


def fetch(server, path, data=None, key="test-key"):
    url = f"{server.base_url}{path}"
    if key:
        url += ("&" if "?" in url else "?") + f"key={key}"
    body = json.dumps(data).encode() if data is not None else None
    request = urllib.request.Request(url, data=body, method="POST" if data is not None else "GET")
    if body:
        request.add_header("content-type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_the_page_opens(server):
    with urllib.request.urlopen(f"{server.base_url}/?key=test-key", timeout=10) as response:
        page = response.read().decode("utf-8")

    assert response.status == 200
    assert "<html" in page.lower()
    assert "telegram-web-app.js" in page, "внутри Telegram страница должна знать про тему"


def test_state_comes_as_json(server):
    status, body = fetch(server, "/api/state")

    assert status == 200
    assert body["sources"][0]["slug"] == "ch"


def test_a_wrong_key_is_refused(server):
    status, _ = fetch(server, "/api/state", key="someone-else")

    assert status == 403


def test_a_lane_can_be_added_through_the_server(server):
    status, body = fetch(server, "/api/lane", data={
        "url": "https://www.navispherecarrier.com/find-loads?originCity=Joliet",
        "name": "Joliet → Dallas"})

    assert status == 200 and body["added"]["name"] == "Joliet → Dallas"


def test_bad_json_does_not_kill_the_server(server):
    url = f"{server.base_url}/api/lane?key=test-key"
    request = urllib.request.Request(url, data="{ сломано".encode("utf-8"),
                                     method="POST")
    request.add_header("content-type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            status = response.status
    except urllib.error.HTTPError as exc:
        status = exc.code

    assert status == 400
    assert fetch(server, "/api/state")[0] == 200, "сервер должен остаться живым"


def test_stopping_is_quiet(server):
    server.stop()
    server.stop()   # повторная остановка не должна ничего ломать


# ------------------------------------------- вход по подписи Telegram

TOKEN = "123456:ABC-test-token"


def _signed(user_id):
    import hashlib
    import hmac
    import time
    from urllib.parse import urlencode

    fields = {"auth_date": str(int(time.time()) - 60),
              "user": json.dumps({"id": user_id}, separators=(",", ":"))}
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    return urlencode({**fields,
                      "hash": hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()})


@pytest.fixture
def signed_server(tmp_path):
    search = tmp_path / "search.json"
    search.write_text(json.dumps({"sources": [
        {"name": "CH", "slug": "ch", "url_match": "x", "mode": "dom",
         "find_loads_url": "https://x/f", "dom": {"row_selector": "tr",
                                                   "field_selectors": {"o": ".o"}},
         "lanes": [{"name": "A", "url": "https://x/?a=1"}]}]}), encoding="utf-8")
    api = Api(search_path=search, status_path=tmp_path / "status.json", key="test-key",
              bot_token=TOKEN, chat_id="5550001234")
    running = MenuServer(api=api, host="127.0.0.1", port=0)
    running.start()
    yield running
    running.stop()


def ask_signed(server, init_data):
    request = urllib.request.Request(f"{server.base_url}/api/state")
    request.add_header("X-Telegram-Init-Data", init_data)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def test_the_owner_gets_in_without_a_key(signed_server):
    """Меню из старой кнопки: ключ устарел, но Telegram подтверждает, кто открыл."""
    assert ask_signed(signed_server, _signed(5550001234)) == 200


def test_someone_else_is_refused_even_with_a_genuine_signature(signed_server):
    assert ask_signed(signed_server, _signed(555)) == 403


def test_the_key_survives_restarts(tmp_path):
    from navisphere.webserver import stored_key

    first = stored_key(tmp_path / "menu_key.txt")
    second = stored_key(tmp_path / "menu_key.txt")

    assert first == second and len(first) >= 16

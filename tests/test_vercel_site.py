"""Страница мини-приложения на Vercel, данные — от бота через постоянный адрес."""

import json

import pytest

from navisphere.vercel_site import VercelError, VercelSite, site_files

PAGE = "<!doctype html><title>Грузы</title><script>fetch('/api/state')</script>"
DOOR = "https://navisphere-1.dan.workers.dev"


class Response:
    def __init__(self, status, body=None):
        self.status_code = status
        self.ok = 200 <= status < 300
        self._body = body if body is not None else {}

    def json(self):
        return self._body


class Vercel:
    """API Vercel: выкладка, её готовность и настройки проекта."""

    def __init__(self, protected=False, fail=False):
        self.calls = []
        self.deployed = []
        self.protected = protected
        self.fail = fail
        self.checks = 0

    def request(self, method, url, timeout=0, headers=None, json=None, params=None):
        self.calls.append((method, url, headers.get("authorization") if headers else None))
        if url.endswith("/v13/deployments") and method == "POST":
            if self.fail:
                return Response(400, {"error": {"message": "плохой токен"}})
            self.deployed.append(json)
            return Response(200, {"id": "dpl_1", "readyState": "QUEUED"})
        if "/v13/deployments/dpl_1" in url:
            self.checks += 1
            state = "READY" if self.checks > 1 else "BUILDING"
            return Response(200, {"id": "dpl_1", "readyState": state, "projectId": "prj_1",
                                  "alias": ["navisphere-1-dan.vercel.app",
                                            "navisphere-1.vercel.app"]})
        if url.endswith("/v9/projects/prj_1") and method == "PATCH":
            self.protected = False
            return Response(200, {})
        return Response(404, {"error": {"message": url}})

    def get(self, url, timeout=0, allow_redirects=False):
        return Response(401 if self.protected else 200)


def site(api, tmp_path):
    return VercelSite(token="vc-token", name="navisphere-1", session=api,
                      state_path=tmp_path / "vercel_site.json", pause=lambda _s: None)


def test_the_page_and_the_api_route_are_shipped():
    files = {item["file"]: item["data"] for item in site_files(PAGE, DOOR)}

    assert files["index.html"] == PAGE
    config = json.loads(files["vercel.json"])
    assert config["rewrites"] == [{"source": "/api/:path*",
                                   "destination": f"{DOOR}/api/:path*"}]


def test_publishing_gives_the_short_address(tmp_path):
    api = Vercel()

    url = site(api, tmp_path).publish(PAGE, DOOR)

    assert url == "https://navisphere-1.vercel.app"
    sent = api.deployed[0]
    assert sent["name"] == "navisphere-1" and sent["target"] == "production"
    assert sent["projectSettings"]["framework"] is None
    assert all(auth == "Bearer vc-token" for _m, _u, auth in api.calls)


def test_an_unchanged_page_is_not_redeployed(tmp_path):
    api = Vercel()
    site(api, tmp_path).publish(PAGE, DOOR)

    again = site(api, tmp_path).publish(PAGE, DOOR)

    assert again == "https://navisphere-1.vercel.app"
    assert len(api.deployed) == 1, "при каждом запуске бота выкладывать заново незачем"


def test_a_new_page_is_redeployed(tmp_path):
    api = Vercel()
    site(api, tmp_path).publish(PAGE, DOOR)

    site(api, tmp_path).publish(PAGE + "<!-- новая версия -->", DOOR)

    assert len(api.deployed) == 2


def test_a_locked_page_is_opened_for_telegram(tmp_path):
    """Vercel может закрыть сайт входом в Vercel — Telegram такую страницу не откроет."""
    api = Vercel(protected=True)

    site(api, tmp_path).publish(PAGE, DOOR)

    assert any(method == "PATCH" for method, _u, _a in api.calls)
    assert api.protected is False


def test_a_refusal_is_explained(tmp_path):
    with pytest.raises(VercelError, match="плохой токен"):
        site(Vercel(fail=True), tmp_path).publish(PAGE, DOOR)


# ------------------------------------------------------------ внутри бота

def test_with_a_vercel_token_the_menu_button_leads_to_vercel(tmp_path, telegram_env, monkeypatch):
    from navisphere import runner
    from navisphere.config import Config

    monkeypatch.setenv("VERCEL_TOKEN", "vc-token")
    config = Config.load(tmp_path)

    class Door:
        url = DOOR

    class Keeper:
        door = Door()

    published = []

    class FakeSite:
        def __init__(self, **kwargs):
            published.append(kwargs["name"])

        def publish(self, page, api_origin):
            assert api_origin == DOOR and "<html" in page.lower()
            return "https://navisphere-123.vercel.app"

    monkeypatch.setattr(runner, "VercelSite", FakeSite)

    assert runner._vercel_page(config, Keeper(), notifier=None,
                               status_path=tmp_path / "status.json") == \
        "https://navisphere-123.vercel.app"
    assert published == ["navisphere-123"]


def test_without_a_lasting_address_vercel_is_skipped(tmp_path, telegram_env, monkeypatch):
    """Без постоянного адреса Cloudflare Vercel пришлось бы перевыкладывать каждый запуск."""
    from navisphere import runner
    from navisphere.config import Config

    monkeypatch.setenv("VERCEL_TOKEN", "vc-token")
    monkeypatch.setattr(runner, "VercelSite", lambda **_k: pytest.fail("не выкладываем"))

    assert runner._vercel_page(Config.load(tmp_path), object(), notifier=None,
                               status_path=tmp_path / "status.json") == ""


def test_a_vercel_failure_falls_back_and_is_told_once(tmp_path, telegram_env, monkeypatch):
    from navisphere import runner
    from navisphere.config import Config

    monkeypatch.setenv("VERCEL_TOKEN", "vc-token")

    class Door:
        url = DOOR

    class Keeper:
        door = Door()

    class Broken:
        def __init__(self, **_kwargs):
            pass

        def publish(self, *_a):
            raise VercelError("Vercel не принял токен — проверьте VERCEL_TOKEN")

    said = []

    class Notifier:
        def send(self, text, **_kwargs):
            said.append(text)

    monkeypatch.setattr(runner, "VercelSite", Broken)

    assert runner._vercel_page(Config.load(tmp_path), Keeper(), notifier=Notifier(),
                               status_path=tmp_path / "status.json") == ""
    assert any("VERCEL_TOKEN" in text for text in said)

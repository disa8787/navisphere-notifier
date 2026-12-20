"""C.H. Robinson как источник, читаемый запросом: вход, поиск, карточки, вкладки."""

import json
from contextlib import contextmanager

import pytest

from navisphere import runner
from navisphere.config import Config
from navisphere.details import DetailSettings
from navisphere.graphql import get_json, post_json
from navisphere.loads import Load
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig, Sites, TabSettings)
from navisphere.tabs import keep_url_tabs

URL = "https://www.navispherecarrier.com/find-loads/single?originCity=Dallas&mode=V"


class FakeResponse:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode()

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


# --------------------------------------------------------- простые запросы

def test_post_json_sends_body_and_headers():
    seen = {}

    def opener(request, timeout=0):
        seen["body"] = json.loads(request.data)
        seen["auth"] = request.headers.get("Authorization")
        seen["method"] = request.get_method()
        return FakeResponse({"results": []})

    answer = post_json("https://x.test/search", {"authorization": "Bearer t"},
                       {"originCity": "Dallas"}, opener=opener)

    assert answer == {"results": []}
    assert seen == {"body": {"originCity": "Dallas"}, "auth": "Bearer t", "method": "POST"}


def test_get_json_reads_an_answer():
    answer = get_json("https://x.test/detail", {}, opener=lambda _r, timeout=0:
                      FakeResponse({"commodityDescription": "Paper"}))

    assert answer["commodityDescription"] == "Paper"


def test_unauthorized_is_a_lost_session():
    import urllib.error

    from navisphere.errors import SessionExpired

    def opener(_request, timeout=0):
        raise urllib.error.HTTPError("https://x.test", 401, "no", {}, None)

    with pytest.raises(SessionExpired):
        post_json("https://x.test/search", {}, {}, opener=opener)


# ------------------------------------------------------------- источник CH

def _source(**extra):
    base = dict(
        mode="graphql", find_loads_url="https://www.navispherecarrier.com/find-loads",
        lanes=(Lane(name="Dallas → Mundelein", url=URL),),
        api=ApiSettings(), dom=DomSettings(),
        graphql=GraphQLSettings(url="https://api.test/search/v1/shipments/search",
                                kind="ch", capture="/search/v1/"),
        detail=DetailSettings(url_template="https://api.test/detail/{load_id}",
                              field_map={"commodity": ("commodityDescription",)}),
        name="C.H. Robinson", slug="ch", url_match="navispherecarrier.com",
    )
    base.update(extra)
    return SearchConfig(**base)


@pytest.fixture
def config(tmp_path, telegram_env):
    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    return config


@pytest.fixture(autouse=True)
def clean_tokens():
    from navisphere.headers import forget_headers

    forget_headers()
    yield
    forget_headers()


def test_ch_is_read_through_its_search(config, monkeypatch):
    sent = {}

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [])

    def fake_post(url, headers, body, **_kwargs):
        sent["url"], sent["headers"], sent["body"] = url, headers, body
        return {"results": [{"number": 1, "originCity": "Dallas",
                             "originStateProvinceCode": "TX", "isWebExclusive": False}]}

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "headers_for_site",
                        lambda _ctx, _src: {"authorization": "Bearer t", "apikey": "k"})
    monkeypatch.setattr(runner, "post_json", fake_post)
    monkeypatch.setattr(runner, "get_json", lambda *_a, **_k: {})

    result = runner.poll_once(config, Sites(sources=(_source(),)), object(), dry_run=True)

    assert result.total == 1
    assert sent["url"] == "https://api.test/search/v1/shipments/search"
    assert sent["headers"]["apikey"] == "k"
    assert sent["body"]["originCity"] == "Dallas"


def test_new_ch_loads_get_their_commodity(config, monkeypatch):
    asked = []

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [])

    def fake_get(url, headers, **_kwargs):
        asked.append(url)
        return {"commodityDescription": "Paper Rolls"}

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {"authorization": "t"})
    monkeypatch.setattr(runner, "post_json", lambda *_a, **_k: {"results": [
        {"number": 7, "originCity": "Dallas", "originStateProvinceCode": "TX"}]})
    monkeypatch.setattr(runner, "get_json", fake_get)

    loads = runner._read_source(config, object(), [], _source(), None, frozenset(),
                                __import__("navisphere.seen_store", fromlist=["x"])
                                .SeenStore.empty())

    assert asked == ["https://api.test/detail/7"]
    assert loads[0].commodity == "Paper Rolls"


def test_known_ch_loads_skip_the_card(config, monkeypatch):
    from navisphere.seen_store import SeenStore

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [])

    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {"authorization": "t"})
    monkeypatch.setattr(runner, "post_json", lambda *_a, **_k: {"results": [
        {"number": 7, "originCity": "Dallas", "originStateProvinceCode": "TX"}]})
    monkeypatch.setattr(runner, "get_json",
                        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("уже знаем")))

    store = SeenStore.empty().remember(["ch:id:7"])
    loads = runner._read_source(config, object(), [], _source(), None, frozenset(), store)

    assert loads[0].commodity == ""


# ------------------------------------------- вкладки с адресом для человека

def test_missing_url_tabs_are_opened():
    opened = []
    lanes = (Lane(name="А", url="https://x.test/s?originCity=Dallas"),
             Lane(name="Б", url="https://x.test/s?originCity=Houston"))

    keep_url_tabs(lanes, open_tab=opened.append,
                  open_urls=lambda: ["https://x.test/s?originCity=Dallas&page=2"],
                  keys=None)

    assert opened == ["https://x.test/s?originCity=Houston"], "открыта только недостающая"


def test_sleeping_tabs_still_count_as_open():
    """Браузер видит и усыплённые вкладки — их не надо открывать заново."""
    opened = []
    lanes = (Lane(name="А", url="https://x.test/s?originCity=Dallas"),)

    keep_url_tabs(lanes, open_tab=opened.append,
                  open_urls=lambda: ["https://x.test/s?originCity=Dallas"],
                  keys=None)

    assert opened == []


def test_a_load_that_changed_its_booking_gets_its_commodity_again(config, monkeypatch):
    """Был Online only, стал Contact CHR: груз уходит снова — и с тем, что в нём везут."""
    from navisphere.seen_store import SeenStore

    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {"authorization": "t"})
    monkeypatch.setattr(runner, "post_json", lambda *_a, **_k: {"results": [
        {"number": 8, "originCity": "Dallas", "originStateProvinceCode": "TX",
         "isWebExclusive": False}]})
    monkeypatch.setattr(runner, "get_json",
                        lambda *_a, **_k: {"commodityDescription": "Steel Coils"})

    store = SeenStore.empty().remember([("ch:id:8", "online")])
    loads = runner._read_source(config, object(), [], _source(), None, frozenset(), store)

    assert loads[0].commodity == "Steel Coils"

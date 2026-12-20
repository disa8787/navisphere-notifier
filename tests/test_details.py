"""Карточка груза: подслушанный токен, дозагрузка commodity, устойчивость к сбоям."""

import pytest

from navisphere.details import AuthCapture, DetailSettings, enrich, first_value
from navisphere.loads import Load

DETAIL_URL = "https://api.example.com/search/v1/shipments/{load_id}/detail"


class FakeRequest:
    def __init__(self, url, headers):
        self.url = url
        self.headers = headers


class FakePage:
    """Страница, которая умеет только раздавать запросы подписчикам."""

    def __init__(self):
        self.handlers = []

    def on(self, event, handler):
        assert event == "request"
        self.handlers.append(handler)

    def fire(self, request):
        for handler in self.handlers:
            handler(request)


class FakeResponse:
    def __init__(self, status=200, payload=None, raise_json=False):
        self.status = status
        self._payload = payload or {}
        self._raise_json = raise_json

    @property
    def ok(self):
        return self.status < 400

    def json(self):
        if self._raise_json:
            raise ValueError("не json")
        return self._payload


class FakeRequestApi:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append({"url": url, "headers": headers})
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class FakeContext:
    def __init__(self, response):
        self.request = FakeRequestApi(response)


def settings(**overrides):
    base = {
        "url_template": DETAIL_URL,
        "auth_host": "api.example.com",
        "field_map": {"commodity": ["commodityDescription", "commodityNames.0"]},
    }
    base.update(overrides)
    return DetailSettings.parse(base)


# ----------------------------------------------------------------- токен

def test_authorization_header_is_captured_from_page_requests():
    auth = AuthCapture("api.example.com")
    page = FakePage()
    auth.watch(page)

    assert not auth.ready
    page.fire(FakeRequest("https://api.example.com/users/1", {"authorization": "Bearer xyz"}))

    assert auth.ready
    assert auth.headers["authorization"] == "Bearer xyz"


def test_requests_to_other_hosts_are_ignored():
    auth = AuthCapture("api.example.com")
    page = FakePage()
    auth.watch(page)

    page.fire(FakeRequest("https://tracking.other.com/x", {"authorization": "Bearer nope"}))

    assert not auth.ready


def test_newer_token_replaces_the_old_one():
    """Токен живёт недолго: берём последний, а не первый увиденный."""
    auth = AuthCapture("api.example.com")
    page = FakePage()
    auth.watch(page)

    page.fire(FakeRequest("https://api.example.com/a", {"authorization": "Bearer old"}))
    page.fire(FakeRequest("https://api.example.com/b", {"authorization": "Bearer new"}))

    assert auth.headers["authorization"] == "Bearer new"


def test_watch_without_a_host_subscribes_to_nothing():
    page = FakePage()
    AuthCapture("").watch(page)

    assert page.handlers == []


# ----------------------------------------------------------------- выбор значения

def test_first_value_prefers_the_earlier_path():
    payload = {"commodityDescription": "Стулья", "commodityNames": ["CHAIRS"]}

    assert first_value(payload, ["commodityDescription", "commodityNames.0"]) == "Стулья"


def test_first_value_falls_back_to_the_next_path():
    payload = {"commodityDescription": "", "commodityNames": ["CHAIRS"]}

    assert first_value(payload, ["commodityDescription", "commodityNames.0"]) == "CHAIRS"


def test_first_value_returns_empty_when_nothing_matches():
    assert first_value({}, ["a", "b.c"]) == ""


# ----------------------------------------------------------------- дозагрузка

def ready_auth():
    auth = AuthCapture("api.example.com")
    page = FakePage()
    auth.watch(page)
    page.fire(FakeRequest("https://api.example.com/x", {"authorization": "Bearer t"}))
    return auth


def test_commodity_is_added_to_the_load():
    context = FakeContext(FakeResponse(payload={"commodityDescription": "Стулья"}))

    result = enrich(context, [Load(load_id="77")], settings(), ready_auth())

    assert result[0].commodity == "Стулья"
    assert context.request.calls[0]["url"].endswith("/shipments/77/detail")
    assert context.request.calls[0]["headers"]["authorization"] == "Bearer t"


def test_other_fields_of_the_load_survive():
    context = FakeContext(FakeResponse(payload={"commodityDescription": "Стулья"}))

    result = enrich(context, [Load(load_id="77", origin="Dallas", rate="$2000")],
                    settings(), ready_auth())

    assert result[0].origin == "Dallas"
    assert result[0].rate == "$2000"


def test_load_without_number_is_left_alone():
    context = FakeContext(FakeResponse(payload={"commodityDescription": "Стулья"}))

    result = enrich(context, [Load(origin="Dallas")], settings(), ready_auth())

    assert result[0].commodity == ""
    assert context.request.calls == []


@pytest.mark.parametrize("response", [
    FakeResponse(status=401),
    FakeResponse(status=500),
    FakeResponse(raise_json=True),
    RuntimeError("сеть отвалилась"),
])
def test_a_broken_card_does_not_lose_the_load(response):
    """Уведомление важнее commodity: груз уходит даже без карточки."""
    result = enrich(FakeContext(response), [Load(load_id="77", origin="Dallas")],
                    settings(), ready_auth())

    assert len(result) == 1
    assert result[0].origin == "Dallas"
    assert result[0].commodity == ""


def test_without_a_token_loads_pass_through(caplog):
    context = FakeContext(FakeResponse(payload={"commodityDescription": "Стулья"}))

    with caplog.at_level("WARNING"):
        result = enrich(context, [Load(load_id="77")], settings(), AuthCapture("api.example.com"))

    assert result[0].commodity == ""
    assert context.request.calls == []
    assert any("Токен" in record.message for record in caplog.records)


def test_inactive_settings_skip_the_whole_step():
    context = FakeContext(FakeResponse(payload={"commodityDescription": "Стулья"}))

    result = enrich(context, [Load(load_id="77")], DetailSettings(), ready_auth())

    assert result[0].commodity == ""
    assert context.request.calls == []


def test_unknown_fields_in_the_map_are_ignored():
    """Опечатка в конфиге не должна ронять цикл."""
    context = FakeContext(FakeResponse(payload={"whatever": "x"}))

    result = enrich(context, [Load(load_id="77")],
                    settings(field_map={"нет_такого_поля": "whatever"}), ready_auth())

    assert result[0].load_id == "77"


# ----------------------------------------------------------------- разбор конфига

def test_string_path_is_accepted_as_a_single_path():
    parsed = DetailSettings.parse({"url_template": DETAIL_URL,
                                   "field_map": {"commodity": "commodityDescription"}})

    assert parsed.field_map["commodity"] == ("commodityDescription",)
    assert parsed.active


def test_settings_without_url_are_inactive():
    assert not DetailSettings.parse({"field_map": {"commodity": "x"}}).active


def test_settings_without_field_map_are_inactive():
    assert not DetailSettings.parse({"url_template": DETAIL_URL}).active

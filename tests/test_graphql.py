"""Тонкий клиент GraphQL: ошибки сети и сервера должны быть понятными."""

import json

import pytest

from navisphere.errors import FetchError, SessionExpired
from navisphere.graphql import GraphQL


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = json.dumps(payload).encode()
        self.status = status

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def client(opener):
    return GraphQL(url="https://site.test/graphql",
                   headers={"authorization": "Bearer x"}, opener=opener)


def test_data_comes_back():
    sent = {}

    def opener(request, timeout=0):
        sent["body"] = json.loads(request.data)
        sent["headers"] = dict(request.headers)
        return FakeResponse({"data": {"getLoads": {"totalRecords": 2}}})

    answer = client(opener).ask("query getLoads { x }", {"a": 1}, name="getLoads")

    assert answer["getLoads"]["totalRecords"] == 2
    assert sent["body"]["variables"] == {"a": 1}
    assert sent["body"]["operationName"] == "getLoads"


def test_graphql_errors_become_fetch_error():
    def opener(_request, timeout=0):
        return FakeResponse({"errors": [{"message": "Unknown argument \"loadId\""}]})

    with pytest.raises(FetchError, match="Unknown argument"):
        client(opener).ask("query q { x }")


def test_unauthorized_means_the_session_died():
    import urllib.error

    def opener(_request, timeout=0):
        raise urllib.error.HTTPError("https://site.test/graphql", 401, "Unauthorized", {}, None)

    with pytest.raises(SessionExpired):
        client(opener).ask("query q { x }")


def test_other_http_errors_are_fetch_errors():
    import io
    import urllib.error

    def opener(_request, timeout=0):
        raise urllib.error.HTTPError("https://site.test/graphql", 400, "Bad Request", {},
                                     io.BytesIO(b'{"errors":[{"message":"bad field"}]}'))

    with pytest.raises(FetchError, match="bad field"):
        client(opener).ask("query q { x }")


def test_headers_are_sent():
    seen = {}

    def opener(request, timeout=0):
        seen.update({k.lower(): v for k, v in request.headers.items()})
        return FakeResponse({"data": {}})

    client(opener).ask("query q { x }")

    assert seen["authorization"] == "Bearer x"
    assert "application/json" in seen["content-type"]


@pytest.mark.parametrize("error", [
    {"message": "Authentication required"},
    {"message": "Context creation failed", "extensions": {"code": "UNAUTHENTICATED"}},
    {"message": "jwt expired"},
])
def test_a_graphql_sign_out_means_a_fresh_sign_in(error):
    """Emerge отвечает «Authentication required» с кодом 200: это кончился вход, а не
    поломка — бот берёт свежий вход со вкладки (раньше 17 минут слал старый)."""
    def opener(_request, timeout=0):
        return FakeResponse({"errors": [error]})

    with pytest.raises(SessionExpired):
        client(opener).ask("query SpotLoads { x }", name="SpotLoads")

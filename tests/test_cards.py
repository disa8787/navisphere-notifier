"""Карточка груза запрашивается один раз, а не каждый цикл.

Грузы, отсеянные правилами (например, тяжелее 30 000 lb), бот не запоминает — и
раньше каждый цикл заново тянул их карточки: по секунде на штуку, до 18 секунд
на один Arrive.
"""

from navisphere import arrive, cards, runner
from navisphere.details import DetailSettings
from navisphere.errors import FetchError
from navisphere.loads import Load


def setup_function():
    cards.CACHE.clear()


def test_an_arrive_card_is_asked_once():
    asked = []

    class Client:
        def ask(self, query, variables=None, name=""):
            asked.append(variables["loadNumber"])
            return {"getLoadById": {"Commodities": [{"Description": "Paper"}]}}

    first = arrive._read_detail(Client(), Load(load_id="123"))
    second = arrive._read_detail(Client(), Load(load_id="123"))

    assert asked == [123], "вторая карточка — из памяти"
    assert first.commodity == second.commodity


def test_a_failed_arrive_card_is_tried_again_later():
    calls = []

    class Flaky:
        def ask(self, query, variables=None, name=""):
            calls.append(1)
            if len(calls) == 1:
                raise FetchError("502")
            return {"getLoadById": {"Commodities": [{"Description": "Paper"}]}}

    arrive._read_detail(Flaky(), Load(load_id="9"))
    arrive._read_detail(Flaky(), Load(load_id="9"))

    assert len(calls) == 2, "сбой не запоминаем — в следующий раз спросим снова"


def test_a_ch_card_is_asked_once(monkeypatch):
    asked = []

    def get_json(url, headers, **_kwargs):
        asked.append(url)
        return {"commodityDescription": "Paper Rolls"}

    monkeypatch.setattr(runner, "get_json", get_json)
    settings = DetailSettings(url_template="https://ch.test/detail/{load_id}",
                              field_map={"commodity": ("commodityDescription",)})

    first = runner._card_of(Load(load_id="7", source="ch"), settings, {})
    second = runner._card_of(Load(load_id="7", source="ch"), settings, {})

    assert asked == ["https://ch.test/detail/7"]
    assert first.commodity == second.commodity == "Paper Rolls"


def test_old_cards_are_forgotten():
    cache = cards.CardCache(ttl_seconds=10)
    cache.put("a", {"x": 1}, now=0)

    assert cache.get("a", now=5) == {"x": 1}
    assert cache.get("a", now=11) is None

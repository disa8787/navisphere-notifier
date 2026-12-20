"""Arrive через GraphQL: фильтры сохранённых поисков и разбор грузов."""

import json

import pytest

from navisphere.arrive import (fetch_arrive_loads, load_filter_from_search,
                               load_from_record, with_details)
from navisphere.errors import FetchError
from navisphere.search_config import Lane

SAVED = {
    "PickupLocation": [{"CityName": "Dallas", "CityState": "TX",
                        "Geolocation": "POINT (-96.8 32.79)", "Value": "CITY_2350", "Zone": "Z7",
                        "icon": {"content": "<svg/>"}, "className": "listItem",
                        "label": "dallas, TX"}],
    "DropoffLocation": [{"CityName": "Mundelein", "CityState": "IL",
                         "Geolocation": "POINT (-88 42.26)", "Value": "CITY_13104", "Zone": "Z6"}],
    "Weight": {"min": 0, "max": 35043},
    "EquipmentTypes": ["V"],
    "PickupRadius": 6,
    "DropoffRadius": 4,
    "Miles": None,
}

ROW = {
    "LoadBoardId": 9706287,
    "PickupEarlyCity": "Lincolnshire", "PickupEarlyStateCode": "IL",
    "PickupApptEarliest": "2026-10-09T18:00:00Z", "PickupLocationIANACode": "America/Chicago",
    "PickupDeadheadInMiles": 7,
    "DeliveryLateCity": "Fort Worth", "DeliveryLateStateCode": "TX",
    "DeliveryApptEarliest": "2026-10-12T06:00:00Z", "DeliveryLocationIANACode": "America/Chicago",
    "DeliveryDeadheadInMiles": 30,
    "EquipmentType": "V", "Miles": 980, "Weight": 16358, "NumberOfStops": 2,
    "CargoValue": 140000, "TopSpend": None, "IsBookItNow": False,
}

DETAIL = {
    "LoadBoardId": 9706287, "LoadType": "FTL", "Length": 53, "EquipmentSize": "53'",
    "Commodities": [{"Description": "GROCERY ITEMS ", "PieceCount": 60,
                     "PieceTypeDescription": "PALLETS", "Weight": 12960}],
    "SealRequired": True, "FoodGradeRequired": True, "TarpsRequired": None,
    "TwicNeeded": False, "DropTrailer": None, "IsTeam": None, "IsHazmat": False,
    "Comments": "  TEMP ON BOL PREVAILS \n ONLY CDL  ",
}


# ------------------------------------------------ фильтр из сохранённого поиска

def test_filter_keeps_only_what_the_server_wants():
    """В сохранённом поиске лежит мусор интерфейса — иконки и классы."""
    result = load_filter_from_search(SAVED)

    assert result["PickupLocation"] == {"Geolocation": "POINT (-96.8 32.79)",
                                        "LocationKey": "CITY_2350", "Zone": "Z7"}
    assert result["DropoffLocation"]["LocationKey"] == "CITY_13104"
    assert result["Weight"] == {"min": 0, "max": 35043}
    assert result["PickupRadius"] == 6 and result["DropoffRadius"] == 4
    assert "icon" not in str(result) and "className" not in str(result)


def test_search_without_places_is_rejected():
    with pytest.raises(FetchError, match="без города"):
        load_filter_from_search({"Weight": {"min": 0, "max": 100}})


# ---------------------------------------------------------------- разбор груза

def test_row_becomes_a_load():
    load = load_from_record(ROW, Lane(name="Mundelein → Dallas"))

    assert load.load_id == "9706287"
    assert load.origin == "Lincolnshire, IL (7 mi)"
    assert load.destination == "Fort Worth, TX (30 mi)"
    assert load.equipment == "V"
    assert load.miles == "980"
    assert load.weight == "16,358"
    assert load.stops == "2"
    assert load.cargo_value == "$140,000"
    assert load.lane == "Mundelein → Dallas"
    assert load.url == "https://carrier.arrivelogistics.com/load/9706287"


def test_dates_are_shown_in_the_local_time_of_the_stop():
    load = load_from_record(ROW, Lane(name="Лейн"))

    # 18:00 UTC 9 октября — это 13:00 того же дня в Чикаго
    assert load.pickup_date == "Fri Oct 9, 13:00"
    # 06:00 UTC 12 октября — это 01:00 того же дня в Чикаго
    assert load.delivery_date == "Mon Oct 12, 01:00"


def test_rate_falls_back_to_contact():
    assert load_from_record(ROW, Lane(name="л")).rate == "Contact Rep"
    assert load_from_record({**ROW, "TopSpend": 2500}, Lane(name="л")).rate == "$2,500"


def test_book_it_now_is_marked():
    load = load_from_record({**ROW, "IsBookItNow": True, "TopSpend": 2500}, Lane(name="л"))

    assert "Book It Now" in load.booking


# ---------------------------------------------------------------- детали груза

def test_details_fill_commodity_and_pallets():
    load = with_details(load_from_record(ROW, Lane(name="л")), DETAIL)

    assert load.commodity == "Grocery Items"
    assert load.pallets == "60 Pallets"
    assert load.load_type == "FTL"
    assert load.eq_length == "53'"
    assert "Seal Required" in load.requirements
    assert "Food Grade" in load.requirements
    assert "Hazmat" not in load.requirements, "выключенные флаги не перечисляем"


def test_details_without_commodities_do_not_break():
    load = with_details(load_from_record(ROW, Lane(name="л")),
                        {"LoadBoardId": 1, "Commodities": []})

    assert load.commodity == ""


# ----------------------------------------------------------------- сбор лейнов

class FakeClient:
    def __init__(self, searches, pages, details=None):
        self.searches = searches
        self.pages = pages
        self.details = details or {}
        self.calls = []

    def ask(self, query, variables=None, name=""):
        self.calls.append((name, variables))
        if name == "getCurrentUser":
            return {"getCurrentUser": {"UserId": 1}}
        if name == "getSavedSearchesByUserId":
            return {"getSavedSearchesByUserId": self.searches}
        if name == "getLoadById":
            return {"getLoadById": self.details.get(variables["loadNumber"], {})}
        page = variables["pagination"]["pageNumber"]
        return {"getLoads": self.pages[page - 1]}


def _saved(name):
    return {"Name": name, "SearchParametersJson": json.dumps(SAVED)}


def test_lane_is_read_by_the_name_of_the_saved_search():
    client = FakeClient([_saved("DAL-MUN"), _saved("MUN-DAL")],
                        [{"totalRecords": 1, "data": [ROW]}])

    loads = fetch_arrive_loads(client, (Lane(name="Dallas → Mundelein", saved_search="DAL-MUN"),))

    assert [load.load_id for load in loads] == ["9706287"]
    assert loads[0].lane == "Dallas → Mundelein"


def test_missing_saved_search_is_an_error():
    client = FakeClient([_saved("MUN-DAL")], [{"totalRecords": 0, "data": []}])

    with pytest.raises(FetchError, match="DAL-MUN"):
        fetch_arrive_loads(client, (Lane(name="л", saved_search="DAL-MUN"),))


def test_all_pages_are_read():
    rows_one = [{**ROW, "LoadBoardId": index} for index in range(100)]
    rows_two = [{**ROW, "LoadBoardId": 100 + index} for index in range(20)]
    client = FakeClient([_saved("MUN-DAL")],
                        [{"totalRecords": 120, "data": rows_one},
                         {"totalRecords": 120, "data": rows_two}])

    loads = fetch_arrive_loads(client, (Lane(name="л", saved_search="MUN-DAL"),), page_size=100)

    assert len(loads) == 120, "вторая страница тоже должна прочитаться"


def test_details_are_read_only_for_new_loads():
    client = FakeClient([_saved("MUN-DAL")], [{"totalRecords": 1, "data": [ROW]}],
                        details={9706287: DETAIL})

    old = fetch_arrive_loads(client, (Lane(name="л", saved_search="MUN-DAL"),),
                             needs_detail=lambda load: False)
    assert old[0].commodity == "", "старым грузам карточка не нужна"

    new = fetch_arrive_loads(client, (Lane(name="л", saved_search="MUN-DAL"),),
                             needs_detail=lambda load: True)
    assert new[0].commodity == "Grocery Items"


def test_a_broken_detail_does_not_lose_the_load():
    class Grumpy(FakeClient):
        def ask(self, query, variables=None, name=""):
            if name == "getLoadById":
                raise FetchError("деталь не отдалась")
            return super().ask(query, variables, name)

    client = Grumpy([_saved("MUN-DAL")], [{"totalRecords": 1, "data": [ROW]}])

    loads = fetch_arrive_loads(client, (Lane(name="л", saved_search="MUN-DAL"),),
                               needs_detail=lambda load: True)

    assert len(loads) == 1 and loads[0].commodity == ""


# ------------------------------------------- направление, заданное городами

FILTER = {
    "PickupLocation": {"Geolocation": "POINT (-88.18 41.51)",
                       "LocationKey": "CITY_45043", "Zone": "Z6"},
    "DropoffLocation": {"Geolocation": "POINT (-99.5 27.51)",
                        "LocationKey": "CITY_13956", "Zone": "Z7"},
    "PickupRadius": 6, "DropoffRadius": 4, "EquipmentTypes": ["V"],
}


def test_a_lane_with_its_own_filter_skips_saved_searches():
    """Направление по городам не ищут среди сохранённых поисков."""
    class Strict(FakeClient):
        def ask(self, query, variables=None, name=""):
            if name == "getSavedSearchesByUserId":
                raise AssertionError("сохранённые поиски тут ни при чём")
            return super().ask(query, variables, name)

    client = Strict([], [{"totalRecords": 1, "data": [ROW]}])

    loads = fetch_arrive_loads(client, (Lane(name="Joliet → Laredo", lane_filter=FILTER),))

    assert [load.load_id for load in loads] == ["9706287"]
    sent = [variables for name, variables in client.calls if name == "getLoads"]
    assert sent[0]["loadFilter"]["PickupLocation"]["LocationKey"] == "CITY_45043"


def test_a_lane_without_a_filter_still_uses_saved_searches():
    client = FakeClient([_saved("MUN-DAL")], [{"totalRecords": 1, "data": [ROW]}])

    loads = fetch_arrive_loads(client, (Lane(name="л", saved_search="MUN-DAL"),))

    assert len(loads) == 1


def test_arrive_cards_are_asked_in_real_runs(tmp_path, telegram_env, monkeypatch):
    """Признак «нужна карточка» должен доезжать до источников, читаемых запросом.

    Раньше он включался только для чтения через разметку, и у Arrive в работе
    не было ни commodity, ни паллет.
    """
    from navisphere import runner
    from navisphere.config import Config
    from navisphere.search_config import ApiSettings, DomSettings, GraphQLSettings, SearchConfig
    from navisphere.seen_store import SeenStore

    seen = {}

    def fake_api(_config, _context, _source, needs_detail, **_kwargs):
        seen["needs_detail"] = needs_detail
        return []

    monkeypatch.setattr(runner, "_read_through_api", fake_api)
    source = SearchConfig(mode="graphql", find_loads_url="https://a.test/f",
                          lanes=(Lane(name="л", saved_search="X"),), api=ApiSettings(),
                          dom=DomSettings(), graphql=GraphQLSettings(url="https://a.test/g"),
                          name="Arrive", slug="arrive", url_match="a.test")

    runner._read_source(Config.load(tmp_path), object(), [], source, None, frozenset(),
                        SeenStore.empty())

    assert seen["needs_detail"] is not None

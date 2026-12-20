"""Emerge через его же запрос (SpotLoads), а не через разметку вкладок."""

import pytest

from navisphere.emerge import fetch_emerge_loads, load_from_item, place_of
from navisphere.places import Place
from navisphere.search_config import Lane

ITEM = {
    "id": 4002819, "origin": "Evansville, IN", "destination": "Brownsville, TX",
    "originDeadhead": 237, "destinationDeadhead": 171,
    "equipmentTypeName": "Van", "lowestCapacityProviderTotalRate": 1111.74,
    "reference": "Q114316115", "loadModeName": "VPTL",
    "standardizedPickupDate": "2026-10-14T00:00:00",
    "publishedDate": "2026-10-13T14:06:32.430173+00:00",
    "typeName": "Marketplace", "bookItNowRate": None,
    "originStandardizedAppointmentType": "FCFS",
    "originStandardizedLoadingType": "Live",
    "destinationStandardizedAppointmentType": "AppointmentRequired",
    "stopsCount": 2, "lengthOfHaul": 1245, "weight": 1200,
    "shipmentProvider": "Emerge Shipper",
}

LANE_FILTER = {
    "origins": [{"latitude": 42.26, "longitude": -88.0, "country": "US", "state": "IL",
                 "cities": ["Mundelein"], "description": "Mundelein, IL, USA"}],
    "destinations": [{"latitude": 32.78, "longitude": -96.8, "country": "US", "state": "TX",
                      "cities": ["Dallas"], "description": "Dallas, TX, USA"}],
    "originDeadhead": 250, "destinationDeadhead": 250, "equipmentTypes": [6, 9],
}


# ----------------------------------------------------------- разбор груза

def test_item_becomes_a_load():
    load = load_from_item(ITEM, Lane(name="Mundelein → Dallas"))

    assert load.load_id == "Q114316115", "номер тот же, что видел человек на сайте"
    assert load.origin == "Evansville, IN (237 mi)"
    assert load.destination == "Brownsville, TX (171 mi)"
    assert load.equipment == "Van"
    assert load.miles == "1,245"
    assert load.weight == "1,200"
    assert load.stops == "2"
    assert load.shipper == "Emerge Shipper"
    assert load.lane == "Mundelein → Dallas"


def test_the_link_opens_this_very_load():
    """Так ссылку строит сам сайт: номер без первых трёх знаков (Q11…)."""
    load = load_from_item(ITEM, Lane(name="л"))

    assert load.url == "https://app.emergemarket.io/cp/source/spot/open/4316115"


@pytest.mark.parametrize("reference", ["", "Q11", "Q11ABC"])
def test_an_odd_number_leaves_the_link_on_the_board(reference):
    load = load_from_item({**ITEM, "reference": reference, "id": None}, Lane(name="л"))

    assert load.url == "https://app.emergemarket.io/cp/source/spot/open"


def test_a_load_without_a_reference_links_to_the_board():
    """Номер тогда — внутренний id, из него ссылку не построить."""
    load = load_from_item({**ITEM, "reference": None}, Lane(name="л"))

    assert load.load_id == "4002819"
    assert load.url == "https://app.emergemarket.io/cp/source/spot/open"


def test_the_pickup_day_is_readable():
    assert load_from_item(ITEM, Lane(name="л")).pickup_date == "Wed Oct 14"


def test_publication_time_is_kept():
    """По нему уведомление скажет, как давно груз выложен."""
    assert load_from_item(ITEM, Lane(name="л")).posted == "2026-10-13T14:06:32.430173+00:00"


def test_book_it_now_is_the_rate_when_there_is_one():
    load = load_from_item({**ITEM, "bookItNowRate": 2450.0}, Lane(name="л"))

    assert load.rate == "$2,450"
    assert "Book It Now" in load.booking


def test_otherwise_the_lowest_bid_is_shown():
    load = load_from_item(ITEM, Lane(name="л"))

    assert "1,112" in load.rate
    assert "ставк" in load.rate.lower()


def test_appointments_go_to_requirements():
    assert "FCFS" in load_from_item(ITEM, Lane(name="л")).requirements


# ------------------------------------------------------------ сбор лейнов

class FakeClient:
    def __init__(self, pages):
        self.pages = list(pages)
        self.calls = []

    def ask(self, query, variables=None, name=""):
        self.calls.append(variables)
        page = variables["page"]["currentPage"]
        return {"spotLoads": self.pages[page] if page < len(self.pages) else
                {"items": [], "total": 0, "cursor": ""}}


def test_a_lane_is_read_with_its_own_filter():
    client = FakeClient([{"items": [ITEM], "total": 1, "cursor": ""}])

    loads = fetch_emerge_loads(client, (Lane(name="Mundelein → Dallas", lane_filter=LANE_FILTER),))

    assert [load.load_id for load in loads] == ["Q114316115"]
    sent = client.calls[0]["filters"]
    assert sent["loadStatus"] == "Open"
    assert sent["origins"][0]["cities"] == ["Mundelein"]
    assert sent["equipmentTypes"] == [6, 9]


def test_every_page_is_read():
    first = [{**ITEM, "reference": f"Q{i}"} for i in range(50)]
    second = [{**ITEM, "reference": f"Q{50 + i}"} for i in range(7)]
    client = FakeClient([{"items": first, "total": 57, "cursor": "a"},
                         {"items": second, "total": 57, "cursor": "b"}])

    loads = fetch_emerge_loads(client, (Lane(name="л", lane_filter=LANE_FILTER),), page_size=50)

    assert len(loads) == 57
    assert client.calls[1]["page"]["cursor"] == "a", "курсор передаётся дальше"


def test_a_lane_without_a_filter_is_skipped_loudly(caplog):
    client = FakeClient([{"items": [ITEM], "total": 1, "cursor": ""}])

    with caplog.at_level("WARNING"):
        loads = fetch_emerge_loads(client, (Lane(name="Без фильтра"),))

    assert loads == []
    assert any("Без фильтра" in record.getMessage() for record in caplog.records)


# -------------------------------------------- город — в виде, понятном Emerge

def test_a_place_becomes_an_emerge_location():
    place = Place(city="Joliet", state="IL", latitude=41.51, longitude=-88.18)

    assert place_of(place) == {"latitude": 41.51, "longitude": -88.18, "country": "US",
                               "state": "IL", "cities": ["Joliet"],
                               "description": "Joliet, IL, USA"}


def test_appointment_codes_are_human():
    load = load_from_item({**ITEM, "originStandardizedAppointmentType": "AppointmentScheduled",
                           "originStandardizedLoadingType": "Live",
                           "destinationStandardizedAppointmentType": "AppointmentRequired",
                           "destinationStandardizedLoadingType": "Drop"}, Lane(name="л"))

    assert "AppointmentScheduled" not in load.requirements
    assert "по записи" in load.requirements
    assert "живая погрузка" in load.requirements
    assert "дроп" in load.requirements

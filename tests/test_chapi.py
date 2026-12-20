"""C.H. Robinson через его же поисковый запрос, а не через разметку вкладок."""

import pytest

from navisphere.chapi import body_from_url, fetch_ch_loads, load_from_result
from navisphere.search_config import Lane

LANE_URL = ("https://www.navispherecarrier.com/find-loads/single?"
            "destinationCity=Mundelein&destinationCountryCode=US"
            "&destinationCountryName=United+States&destinationExampleZipCode=60060"
            "&destinationLatitude=42.2696495056152&destinationLongitude=-87.9973373413086"
            "&destinationRadiusMiles=209&destinationStateProvinceCode=IL&mode=V"
            "&originCity=Dallas&originCountryCode=US&originCountryName=United+States"
            "&originExampleZipCode=75206&originLatitude=32.778148651123"
            "&originLongitude=-96.7954025268555&originRadiusMiles=222"
            "&originStateProvinceCode=TX&weightMax=29999&carrierTierAvailable=true")

RESULT = {
    "number": 571619310, "originCity": "Grand Prairie", "originStateProvinceCode": "TX",
    "destinationCity": "MOORESVILLE", "destinationStateProvinceCode": "IN",
    "deadheadDistance": 17.82, "destinationDeadheadDistance": 233.67,
    "weight": 25200.0, "distance": 867, "stopCount": 2,
    "pickupDateRange": {"startDateTime": "2026-10-16T15:00:00"},
    "dropoffDateRange": {"startDateTime": "2026-10-19T19:30:00"},
    "equipmentCode": "V", "equipmentLength": 53.0, "binRateCost": None,
    "isWebExclusive": False, "bookingContactPhoneNumber": "855-222-2931",
    "activityDate": "2026-10-16T00:00:00", "hasDropTrailer": True, "isTeamFlag": False,
    "isHazMat": False,
    "stops": [{"warehouse": {"name": "Steris"}},
              {"warehouse": {"name": "Stryker US CDC Warehouse II"}}],
}


# ---------------------------------------------------- тело запроса из ссылки

def test_the_body_is_built_from_the_lane_link():
    body = body_from_url(LANE_URL)

    assert body["originCity"] == "Dallas"
    assert body["originLatitude"] == pytest.approx(32.778148651123)
    assert body["originRadiusMiles"] == 222
    assert body["weightMax"] == 29999
    assert body["mode"] == "V"
    assert body["preferredCurrencyCode"] == "USD"
    assert body["hazmatLoad"] is False


def test_page_only_parameters_are_dropped():
    """Флаги самой страницы серверу поиска не нужны."""
    assert "carrierTierAvailable" not in body_from_url(LANE_URL)


# --------------------------------------------------------------- разбор груза

def test_result_becomes_a_load():
    load = load_from_result(RESULT, Lane(name="Dallas → Mundelein", url=LANE_URL))

    assert load.load_id == "571619310", "номер тот же, что у прежних грузов CH"
    assert load.origin == "Grand Prairie, TX (18 mi)"
    assert load.destination == "Mooresville, IN (234 mi)"
    assert load.pickup_date == "Fri Oct 16, 15:00"
    assert load.delivery_date == "Mon Oct 19, 19:30"
    assert load.equipment == "Van"
    assert load.eq_length == "53'"
    assert load.miles == "867"
    assert load.weight == "25,200"
    assert load.shipper == "Steris"
    assert load.contact == "855-222-2931"


def test_a_phone_only_load_is_contact_chr():
    assert load_from_result(RESULT, Lane(name="л")).kind == "contact"


def test_a_web_exclusive_load_is_online_only():
    load = load_from_result({**RESULT, "isWebExclusive": True}, Lane(name="л"))

    assert load.kind == "online"


def test_book_now_rate_is_shown():
    load = load_from_result({**RESULT, "binRateCost": 2450.0}, Lane(name="л"))

    assert load.rate == "$2,450"


def test_flags_become_requirements():
    requirements = load_from_result(RESULT, Lane(name="л")).requirements

    assert "Drop Trailer" in requirements
    assert "Team" not in requirements, "выключенные флаги не перечисляем"


def test_the_link_opens_this_very_load():
    """Сайт ищет груз по номеру сам (`?loadNumber=`) — в выдаче ровно этот груз."""
    load = load_from_result(RESULT, Lane(name="л", url=LANE_URL))

    assert load.url == "https://www.navispherecarrier.com/find-loads/single?loadNumber=571619310"


def test_without_a_number_the_link_opens_the_lane_search():
    load = load_from_result({**RESULT, "number": None}, Lane(name="л", url=LANE_URL))

    assert load.url == LANE_URL


# ------------------------------------------------------------- сбор лейнов

def test_every_lane_is_asked_and_labelled():
    sent = []

    def post(body):
        sent.append(body)
        return {"results": [RESULT]}

    lanes = (Lane(name="Первый", url=LANE_URL), Lane(name="Второй", url=LANE_URL))
    loads = fetch_ch_loads(post, lanes)

    assert [load.lane for load in loads] == ["Первый", "Второй"]
    assert len(sent) == 2


def test_a_lane_without_a_link_is_skipped(caplog):
    with caplog.at_level("WARNING"):
        loads = fetch_ch_loads(lambda _body: {"results": [RESULT]}, (Lane(name="Пустой"),))

    assert loads == []
    assert any("Пустой" in record.getMessage() for record in caplog.records)

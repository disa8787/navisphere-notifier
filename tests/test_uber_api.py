"""Uber Freight запросом самого сайта, а не разбором таблицы."""

import json
from pathlib import Path

import pytest

from navisphere.errors import FetchError, SessionExpired
from navisphere.search_config import Lane
from navisphere.uber import (SEARCH_DAYS, body_from_url, fetch_uber_loads, load_from_offer,
                             page_post)

OFFER = json.loads((Path(__file__).parent / "fixtures" / "uber_offer.json")
                   .read_text(encoding="utf-8"))
NOW_MS = 1_792_056_014_056

CITY_TO_CITY = (
    "https://www.uber.com/freight/carriers/fleet/search-loads?alcohol=false"
    "&dropoffCity=Mundelein&dropoffCoord=42.27%2C-87.99646"
    "&dropoffLocation=Mundelein%2C+IL%2C+United+States&dropoffRadius=300&isOneWay=true"
    "&pickupCity=Dallas&pickupCoord=32.77823%2C-96.7951"
    "&pickupLocation=Dallas%2C+TX%2C+United+States&pickupRadius=150&searchView=loads"
    "&trailerType=VAN&weightMax=30000&weightMin=0")
CITY_TO_STATE = (
    "https://www.uber.com/freight/carriers/fleet/search-loads?dropoffCoord=30.26759%2C-97.743"
    "&dropoffLocation=TX%2C+United+States&dropoffRadius=300&isOneWay=true"
    "&pickupCity=Mundelein%2C+IL%2C+United+States&pickupCoord=42.27%2C-87.99646"
    "&pickupLocation=Mundelein%2C+IL%2C+United+States&pickupRadius=300"
    "&trailerType=VAN&weightMax=30000&weightMin=0")


# ------------------------------------------------------------ тело запроса

def test_a_city_lane_becomes_radius_filters():
    body = body_from_url(CITY_TO_CITY, carrier="c-1", now_ms=NOW_MS)
    found = body["searchJobFilter"]

    source = found["sourceFilter"]["locationRadiusFilter"]
    assert source["centerLocation"] == {"latitude": 32.77823, "longitude": -96.7951}
    assert source["radius"] == 150
    assert source["locationRadius"] == {"distance": 150, "unit": "MILES"}
    assert source["locationText"] == "Dallas, TX, United States"
    assert found["destinationFilter"]["locationRadiusFilter"]["radius"] == 300
    assert body["carrierUUID"] == "c-1"


def test_a_whole_state_is_a_state_filter():
    """«Mundelein → TX»: весь штат, а не круг вокруг его центра."""
    found = body_from_url(CITY_TO_STATE, carrier="c", now_ms=NOW_MS)["searchJobFilter"]

    assert found["destinationFilter"]["type"] == "locationStateFilter"
    assert found["destinationFilter"]["locationStateFilter"]["locationText"] == \
        "TX, United States"


def test_the_lane_filters_carry_over():
    found = body_from_url(CITY_TO_CITY, carrier="c", now_ms=NOW_MS)["searchJobFilter"]

    assert found["equipmentFilter"] == {"equipmentTypes": ["VAN"]}
    assert found["commodityFilter"]["maxWeight"] == 30000
    assert found["jobTypeFilter"] == {"jobTypes": ["SINGLE_LOAD"]}
    dates = found["dateRangeFilter"]
    assert dates["dateStart"] == NOW_MS
    assert dates["dateEnd"] == NOW_MS + SEARCH_DAYS * 86_400_000


def test_a_lane_without_coordinates_is_refused():
    with pytest.raises(FetchError, match="pickupCoord"):
        body_from_url("https://www.uber.com/freight/carriers/fleet/search-loads?x=1",
                      carrier="c", now_ms=NOW_MS)


# ------------------------------------------------------------- разбор груза

def test_an_offer_becomes_a_load():
    load = load_from_offer(OFFER, Lane(name="Mundelein, IL → TX"))

    assert load.load_id == "1159279176", "тот же номер, что был в таблице — повторов не будет"
    assert load.origin == "De Witt, IA (176 mi)"
    assert load.destination == "Terrell, TX (223 mi)"
    assert load.rate == "$2,670"
    assert load.rate_per_mile == "$2.96/mi"
    assert load.miles == "902"
    assert load.weight == "6,506"
    assert load.equipment == "Van"
    assert load.load_type == "FTL"
    assert load.lane == "Mundelein, IL → TX"


def test_the_cargo_and_the_shipper_are_known():
    load = load_from_offer(OFFER, Lane(name="л"))

    assert load.commodity == "AUTO PARTS"
    assert load.pallets == "1,912 мест"
    assert load.shipper == "Custom-Pak, Inc."


def test_times_are_local_to_the_stop():
    """16:00 UTC в Чикаго — это 11:00 утра."""
    load = load_from_offer(OFFER, Lane(name="л"))

    assert load.pickup_date == "Thu Oct 15, 11:00"
    assert load.delivery_date.startswith("Sat Oct 17")


def test_appointments_are_human():
    assert "по записи" in load_from_offer(OFFER, Lane(name="л")).requirements


def test_the_link_opens_the_offer():
    load = load_from_offer(OFFER, Lane(name="л"))

    assert load.url == ("https://www.uber.com/freight/carriers/fleet/offer-details/"
                        "be61f21d-ac7b-4fb6-a5c3-057994851a88")


def test_a_biddable_offer_says_so():
    assert "ставк" in load_from_offer(OFFER, Lane(name="л")).booking.lower()
    fixed = load_from_offer({**OFFER, "isBiddable": False}, Lane(name="л"))
    assert fixed.booking == "Book Now"


def test_pallets_are_counted_as_pallets():
    offer = json.loads(json.dumps(OFFER))
    order = offer["segments"][0]["waypoints"][0]["tasks"][0]["purchaseOrderTaskV2"]
    order["purchaseOrder"]["packaging"] = "PALLET"
    order["purchaseOrder"]["packageCount"] = 26

    assert load_from_offer(offer, Lane(name="л")).pallets == "26 паллет"


# ---------------------------------------------------------------- сбор лейнов

def test_every_lane_is_asked_with_the_carrier_id():
    calls = []

    def post(path, body):
        calls.append((path, body))
        if path.startswith("getCarrierInfo"):
            return {"status": "success", "data": {"carrierInfo": {"carrierUUID": "c-9"}}}
        return {"status": "success", "data": {"offers": [OFFER]}}

    lanes = (Lane(name="A", url=CITY_TO_CITY), Lane(name="B", url=CITY_TO_STATE))
    loads = fetch_uber_loads(post, lanes, now_ms=NOW_MS)

    assert [load.lane for load in loads] == ["A", "B"]
    assert [path.split("?")[0] for path, _ in calls] == [
        "getCarrierInfo", "getSearchOnDemandOffersPage", "getSearchOnDemandOffersPage"]
    assert calls[1][1]["carrierUUID"] == "c-9"


def test_without_a_carrier_the_site_is_not_signed_in():
    def post(path, body):
        return {"status": "success", "data": {"carrierInfo": {}}}

    with pytest.raises(SessionExpired):
        fetch_uber_loads(post, (Lane(name="A", url=CITY_TO_CITY),), now_ms=NOW_MS)


def test_a_lane_without_a_link_is_skipped_loudly(caplog):
    def post(path, body):
        if path.startswith("getCarrierInfo"):
            return {"status": "success", "data": {"carrierInfo": {"carrierUUID": "c"}}}
        pytest.fail("без ссылки искать нечего")

    with caplog.at_level("WARNING"):
        assert fetch_uber_loads(post, (Lane(name="Пустой"),), now_ms=NOW_MS) == []
    assert any("Пустой" in record.getMessage() for record in caplog.records)


# ---------------------------------------------------- запрос из вкладки сайта

class Page:
    def __init__(self, status, text, url="https://www.uber.com/freight/carriers/fleet/x"):
        self.answer = [status, text]
        self.url = url
        self.sent = None

    def evaluate(self, script, args):
        self.sent = args
        return self.answer


def test_the_request_goes_from_the_site_tab_with_its_csrf_mark():
    page = Page(200, '{"status": "success", "data": {"offers": []}}')

    answer = page_post(page, "https://www.uber.com/freight/carriers/fleet/api/",
                       "getSearchOnDemandOffersPage", {"a": 1})

    assert answer["data"] == {"offers": []}
    url, body, csrf, timeout_ms = page.sent
    assert url.endswith("/api/getSearchOnDemandOffersPage?localeCode=en-US")
    assert body == {"a": 1} and csrf == "x"
    assert 0 < timeout_ms <= 60_000, "запрос ограничен по времени"


@pytest.mark.parametrize("status", [401, 403])
def test_a_refusal_means_sign_in(status):
    with pytest.raises(SessionExpired):
        page_post(Page(status, "nope"), "https://www.uber.com/freight/carriers/fleet/api/",
                  "getCarrierInfo", {})


def test_a_tab_on_the_sign_in_page_means_sign_in():
    page = Page(200, "{}", url="https://auth.uber.com/v2/?next=freight")

    with pytest.raises(SessionExpired):
        page_post(page, "https://www.uber.com/freight/carriers/fleet/api/", "getCarrierInfo", {})


def test_a_server_failure_is_a_fetch_error():
    with pytest.raises(FetchError):
        page_post(Page(500, "oops"), "https://www.uber.com/freight/carriers/fleet/api/",
                  "getCarrierInfo", {})


# ----------------------------------------- запрос из вкладки не висит вечно

NODE_HANG = r"""
const run = eval("(" + process.argv[2] + ")");
globalThis.fetch = (url, init) => new Promise((resolve, reject) => {
  init.signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
});
const started = Date.now();
run(["https://x.test/api", {}, "x", 300]).then((answer) => {
  console.log(JSON.stringify({answer, ms: Date.now() - started}));
});
"""


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="нет Node.js")
def test_a_silent_uber_server_does_not_hang_the_bot(tmp_path):
    import subprocess

    from navisphere.uber import FETCH_JS

    script = tmp_path / "hang.js"
    script.write_text(NODE_HANG, encoding="utf-8")
    done = subprocess.run(["node", str(script), FETCH_JS], capture_output=True, text=True,
                          encoding="utf-8", timeout=30)

    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out["answer"][0] == 0, "вместо вечного ожидания — ответ «не дождались»"
    assert out["ms"] < 3000


def test_no_answer_from_uber_is_a_fetch_error():
    with pytest.raises(FetchError, match="не ответил"):
        page_post(Page(0, "timeout"), "https://www.uber.com/freight/carriers/fleet/api/",
                  "getSearchOnDemandOffersPage", {})


# ------------------------------- сбой Uber на одном направлении — не сбой биржи

HICCUP = {"status": "failure", "data": {"message": "An unknown error occurred.", "code": "500",
                                       "meta": {"_rpcId": "getSearchOnDemandOffersPage",
                                                "_requestBody": {"searchJobFilters": {}}}}}


def _many(script):
    """post_many по сценарию: на каждый заход — список ответов (или ошибок) по порядку."""
    rounds = list(script)
    asked = []

    def post_many(_method, bodies):
        asked.append(len(bodies))
        answers = rounds.pop(0)
        assert len(answers) == len(bodies)
        return [_answer_of(answer) for answer in answers]

    return post_many, asked


def _answer_of(answer):
    from navisphere.uber import _answer

    try:
        return _answer("getSearchOnDemandOffersPage", 200, json.dumps(answer))
    except Exception as exc:  # noqa: BLE001
        return exc


OK = {"status": "success", "data": {"offers": [OFFER]}}
LANES = (Lane(name="A", url=CITY_TO_CITY), Lane(name="B", url=CITY_TO_STATE))


def test_an_unknown_uber_error_is_asked_again_and_passes(monkeypatch):
    """«An unknown error occurred» (500) у Uber проходит со второго раза — переспрашиваем
    только это направление, а не роняем всю биржу."""
    monkeypatch.setattr("navisphere.uber.time.sleep", lambda _s: None)
    post_many, asked = _many([[OK, HICCUP], [OK]])

    loads = fetch_uber_loads(None, LANES, now_ms=NOW_MS, carrier="c", post_many=post_many)

    assert [load.lane for load in loads] == ["A", "B"]
    assert asked == [2, 1], "повторно — только споткнувшееся направление"


def test_a_lane_that_keeps_failing_does_not_hide_the_others(monkeypatch):
    monkeypatch.setattr("navisphere.uber.time.sleep", lambda _s: None)
    post_many, _asked = _many([[OK, HICCUP], [HICCUP]])
    broken = set()

    loads = fetch_uber_loads(None, LANES, now_ms=NOW_MS, carrier="c", post_many=post_many,
                             broken=broken)

    assert [load.lane for load in loads] == ["A"], "грузы прочитанного направления дошли"
    assert broken == {"B"}, "про грузы непрочитанного «пропали» не судим"


def test_when_every_lane_fails_the_board_is_unread(monkeypatch):
    monkeypatch.setattr("navisphere.uber.time.sleep", lambda _s: None)
    post_many, _asked = _many([[HICCUP, HICCUP], [HICCUP, HICCUP]])

    with pytest.raises(FetchError) as caught:
        fetch_uber_loads(None, LANES, now_ms=NOW_MS, carrier="c", post_many=post_many)

    reason = str(caught.value)
    assert "An unknown error occurred" in reason and "500" in reason
    assert "_requestBody" not in reason, "в причине — суть, а не тело запроса"


def test_a_sign_in_problem_on_one_lane_is_still_a_sign_in_problem():
    def post_many(_method, bodies):
        return [OK, SessionExpired("войдите")]

    with pytest.raises(SessionExpired):
        fetch_uber_loads(None, LANES, now_ms=NOW_MS, carrier="c", post_many=post_many)

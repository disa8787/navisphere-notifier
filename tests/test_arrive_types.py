"""Arrive и несколько типов трейлера: отказ одного типа не прячет грузы остальных.

25.11 у «Mundelein → Dallas» выбрали Dry Van + Reefer, и Arrive стал отвечать на запрос
с `EquipmentTypes: ["V", "R"]` ошибкой «Cannot return null … getLoads» — шесть часов
направление не искалось вовсе, фургоны тоже. Теперь каждый тип — своим запросом.
"""

import pytest

from navisphere import arrive
from navisphere.arrive import fetch_arrive_loads
from navisphere.errors import FetchError, SessionExpired
from navisphere.search_config import Lane

ROUTE = "Mundelein, IL → Dallas, TX"


def row(number, kind="V"):
    return {"LoadBoardId": number, "PickupEarlyCity": "Mundelein", "PickupEarlyStateCode": "IL",
            "DeliveryLateCity": "Dallas", "DeliveryLateStateCode": "TX", "EquipmentType": kind}


class Client:
    """Arrive: на каждый тип — свои грузы; на некоторые типы — ошибка."""

    def __init__(self, by_kind, broken=(), expired=False):
        self.by_kind = by_kind
        self.broken = set(broken)
        self.expired = expired
        self.asked = []

    def ask(self, query, variables=None, name=""):
        kinds = tuple(variables["loadFilter"]["EquipmentTypes"])
        self.asked.append(kinds)
        if self.expired:
            raise SessionExpired("Okta просит войти")
        if set(kinds) & self.broken or len(kinds) > 1 and "together" in self.broken:
            raise FetchError("getLoads: Cannot return null for non-nullable field Query.getLoads.")
        rows = [item for kind in kinds for item in self.by_kind.get(kind, [])]
        return {"getLoads": {"totalRecords": len(rows), "data": rows}}


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(arrive, "RETRY_PAUSE_SECONDS", 0)


def lane(kinds):
    return Lane(name=ROUTE, lane_filter={"EquipmentTypes": list(kinds), "PickupRadius": 4})


def test_each_trailer_type_is_its_own_request():
    client = Client({"V": [row(1), row(2)], "R": [row(2, "R"), row(3, "R")]})

    loads = fetch_arrive_loads(client, (lane(["V", "R"]),))

    assert ("V",) in client.asked and ("R",) in client.asked
    assert ("V", "R") not in client.asked, "вместе Arrive их не принимает"
    assert sorted(load.load_id for load in loads) == ["1", "2", "3"], "один груз — один раз"


def test_a_failing_type_does_not_hide_the_others_and_is_named():
    told = []
    client = Client({"V": [row(1)]}, broken={"R"})

    loads = fetch_arrive_loads(client, (lane(["V", "R"]),),
                               on_type=lambda name, kind, error: told.append((name, kind, error)))

    assert [load.load_id for load in loads] == ["1"], "фургоны ищутся, хоть Reefer и падает"
    assert (ROUTE, "Reefer", "getLoads: Cannot return null for non-nullable field "
                             "Query.getLoads.") in told
    assert (ROUTE, "Dry Van", None) in told, "про работающий тип тоже сказано — он ищется"


def test_when_every_type_fails_the_lane_fails():
    client = Client({}, broken={"V", "R"})

    with pytest.raises(FetchError):
        fetch_arrive_loads(client, (lane(["V", "R"]),))


def test_an_expired_sign_in_is_not_swallowed():
    with pytest.raises(SessionExpired):
        fetch_arrive_loads(Client({}, expired=True), (lane(["V", "R"]),))


def test_one_type_stays_one_request():
    client = Client({"V": [row(1)]})

    loads = fetch_arrive_loads(client, (lane(["V"]),))

    assert client.asked == [("V",)] and [load.load_id for load in loads] == ["1"]

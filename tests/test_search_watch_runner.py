"""Сторож поиска в движке: что не ищет — в чат сразу, с напоминанием и «снова ищет»."""

import pytest

from navisphere import runner
from navisphere.runner import PollResult
from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig
from navisphere.search_watch import SearchWatch


class Chat:
    def __init__(self):
        self.sent = []

    def send(self, text, **_kwargs):
        self.sent.append(text)


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    tick = Clock()
    monkeypatch.setattr(runner, "SEARCH_WATCH",
                        SearchWatch(first_after=120, remind_minutes=15, clock=tick))
    return tick


def cycle(failed=(), reasons=None, idle=()):
    return PollResult(total=0, new=0, sent=0, seeded=False, failed=tuple(failed),
                      by_source={"Arrive Logistics": 0, "C.H. Robinson": 50},
                      reasons=reasons or {}, idle=tuple(idle))


def test_a_board_without_sign_in_is_told_reminded_and_welcomed_back(clock):
    chat = Chat()
    down = cycle(failed=["Arrive Logistics"],
                 reasons={"Arrive Logistics": "сайт не пускает: войдите в него"})

    runner._watch_boards(chat, down, 15)
    assert chat.sent == [], "первые две минуты — молчим: короткие сбои проходят сами"
    clock.now += 130
    runner._watch_boards(chat, down, 15)
    assert len(chat.sent) == 1 and "Arrive Logistics не ищет" in chat.sent[0]
    assert "войдите" in chat.sent[0]

    clock.now += 15 * 60
    runner._watch_boards(chat, cycle(idle=["Arrive Logistics"]), 15)
    assert "всё ещё не ищет" in chat.sent[-1], "ждёт своего чтения — но всё ещё лежит"

    runner._watch_boards(chat, cycle(), 15)
    assert chat.sent[-1].startswith("🟢 Arrive Logistics снова ищет")


def test_the_reminder_interval_comes_from_the_settings(clock):
    chat = Chat()
    down = cycle(failed=["Arrive Logistics"])
    runner._watch_boards(chat, down, 0)
    clock.now += 130
    runner._watch_boards(chat, down, 0)
    clock.now += 5 * 3600

    runner._watch_boards(chat, down, 0)

    assert len(chat.sent) == 1, "0 — только первое сообщение"


def source(*names):
    return SearchConfig(mode="graphql", find_loads_url="https://a.test", api=ApiSettings(),
                        dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
                        lanes=tuple(Lane(name=name, url="https://a.test/" + name)
                                    for name in names),
                        name="Arrive Logistics", slug="arrive", url_match="a.test")


def test_a_failing_lane_of_a_background_board_is_watched_by_name(clock):
    board = source("Mundelein, IL → Dallas, TX", "Dallas, TX → Mundelein, IL")

    runner._note_lanes(board, [RuntimeError("getLoads: Cannot return null"), []])

    lanes = runner.SEARCH_WATCH.snapshot()["lanes"]["Arrive Logistics"]
    assert list(lanes) == ["Mundelein, IL → Dallas, TX"]
    assert "Cannot return null" in lanes["Mundelein, IL → Dallas, TX"]["reason"]
    clock.now += 130
    chat = Chat()
    runner._watch_boards(chat, cycle(), 15)
    assert "Mundelein, IL → Dallas, TX не ищется" in chat.sent[0]


def test_a_lane_from_the_main_thread_is_watched(clock):
    board = source("Laredo, TX → Chicago, IL", "Dallas, TX → Mundelein, IL")

    runner._watch_lanes(board, {"Laredo, TX → Chicago, IL"})

    assert list(runner.SEARCH_WATCH.snapshot()["lanes"]["Arrive Logistics"]) == [
        "Laredo, TX → Chicago, IL"]


def test_an_arrive_trailer_type_is_watched_separately(clock):
    told = runner._type_watch(source("Mundelein, IL → Dallas, TX"))

    told("Mundelein, IL → Dallas, TX", "Reefer", "getLoads: Cannot return null")
    told("Mundelein, IL → Dallas, TX", "Dry Van", None)

    assert list(runner.SEARCH_WATCH.snapshot()["lanes"]["Arrive Logistics"]) == [
        "Mundelein, IL → Dallas, TX · Reefer"]

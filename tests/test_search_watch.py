"""Сторож поиска: обо всём, что не ищет, — сразу, с напоминаниями и «снова ищет».

25.11 направление Arrive «Mundelein → Dallas» не искалось шесть часов, а в Telegram о
нём не было ни слова (только журнал); про сам Arrive без входа бот писал раз в час.
"""

import pytest

from navisphere.search_watch import SearchWatch

BOARD = "Arrive Logistics"
LANE = "Mundelein, IL → Dallas, TX"


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def watch(clock):
    return SearchWatch(first_after=120, remind_minutes=15, clock=clock)


def test_a_short_hiccup_says_nothing(watch, clock):
    watch.board_failed(BOARD, "сайт перегружен")
    clock.now += 60
    watch.board_fine(BOARD)
    clock.now += 600

    assert watch.messages() == []


def test_a_board_down_for_two_minutes_is_told_once_then_reminded(watch, clock):
    watch.board_failed(BOARD, "сайт не пускает: войдите в него")
    assert watch.messages() == [], "две минуты не прошли"

    clock.now += 121
    first = watch.messages()
    assert len(first) == 1 and first[0].startswith("🔴 Arrive Logistics не ищет")
    assert "войдите" in first[0]
    clock.now += 60
    assert watch.messages() == [], "только что сказали"

    clock.now += 15 * 60
    again = watch.messages()
    assert len(again) == 1 and "всё ещё не ищет" in again[0] and "18 мин" in again[0]


def test_recovery_is_told_only_after_a_told_outage(watch, clock):
    watch.board_failed(BOARD, "сайт не пускает")
    clock.now += 200
    watch.messages()
    clock.now += 3 * 3600

    watch.board_fine(BOARD)

    assert watch.messages() == ["🟢 Arrive Logistics снова ищет (не искала 3 ч 3 мин)."]
    assert watch.snapshot()["boards"] == {}


def test_a_lane_is_told_by_name(watch, clock):
    watch.lane_failed(BOARD, LANE, "getLoads: Cannot return null")
    clock.now += 150

    told = watch.messages()

    assert len(told) == 1
    assert "Arrive Logistics · Mundelein, IL → Dallas, TX не ищется" in told[0]
    assert "Cannot return null" in told[0] and "Остальные направления ищутся" in told[0]


def test_while_the_board_is_down_its_lanes_are_not_repeated(watch, clock):
    watch.lane_failed(BOARD, LANE, "ошибка сервера")
    watch.board_failed(BOARD, "сайт не пускает")
    clock.now += 200

    told = watch.messages()

    assert len(told) == 1 and "Arrive Logistics не ищет" in told[0]


def test_a_lane_comes_back(watch, clock):
    watch.lane_failed(BOARD, LANE, "ошибка")
    clock.now += 200
    watch.messages()
    clock.now += 600

    watch.lane_fine(BOARD, LANE)

    assert watch.messages() == ["🟢 Arrive Logistics · Mundelein, IL → Dallas, TX снова "
                                "ищется (не искалось 13 мин)."]


def test_a_removed_lane_is_forgotten_quietly(watch, clock):
    watch.lane_failed(BOARD, LANE, "ошибка")
    watch.lane_failed(BOARD, "Другое", "ошибка")
    clock.now += 200

    watch.keep_lanes(BOARD, ["Другое"])

    told = watch.messages()
    assert len(told) == 1 and "Другое" in told[0]
    assert list(watch.snapshot()["lanes"][BOARD]) == ["Другое"]


def test_a_trailer_type_of_a_kept_lane_is_kept(watch, clock):
    """Arrive: «Mundelein → Dallas · Reefer» — часть направления, а не убранное направление."""
    watch.lane_failed(BOARD, f"{LANE} · Reefer", "ошибка")

    watch.keep_lanes(BOARD, [LANE])

    assert f"{LANE} · Reefer" in watch.snapshot()["lanes"][BOARD]


def test_no_reminders_when_switched_off(clock):
    watch = SearchWatch(first_after=120, remind_minutes=0, clock=clock)
    watch.board_failed(BOARD, "x")
    clock.now += 200
    assert len(watch.messages()) == 1

    clock.now += 5 * 3600

    assert watch.messages() == []


def test_the_reason_follows_the_latest_failure(watch, clock):
    watch.board_failed(BOARD, "сайт перегружен")
    clock.now += 30
    watch.board_failed(BOARD, "сайт не пускает: войдите")
    clock.now += 100

    assert "войдите" in watch.messages()[0]
    assert watch.snapshot()["boards"][BOARD]["since"] == 1_000_000.0, "отсчёт с первого сбоя"


def test_the_snapshot_is_what_the_menu_shows(watch, clock):
    watch.board_failed(BOARD, "сайт не пускает")
    watch.lane_failed("C.H. Robinson", LANE, "ошибка")

    snap = watch.snapshot()

    assert snap["boards"][BOARD] == {"since": 1_000_000.0, "reason": "сайт не пускает"}
    assert snap["lanes"]["C.H. Robinson"][LANE]["reason"] == "ошибка"
    snap["boards"].clear()
    assert watch.snapshot()["boards"], "снимок — копия"

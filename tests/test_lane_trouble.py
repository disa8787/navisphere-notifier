"""Сбойное направление видно по имени, а журнал не тонет в повторах."""

from __future__ import annotations

from navisphere.lane_trouble import LaneTrouble

LANE = "Dallas, TX → Ft Myers Bch, FL"


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def test_the_first_failure_names_the_lane():
    trouble = LaneTrouble(clock=Clock())
    line = trouble.failed("Arrive Logistics", LANE, "getLoads: Cannot return null")
    assert line == f"Arrive Logistics: направление «{LANE}» не прочиталось: getLoads: Cannot return null"


def test_repeats_are_written_once_in_ten_minutes_with_a_count():
    clock = Clock()
    trouble = LaneTrouble(clock=clock)
    trouble.failed("Arrive Logistics", LANE, "x")
    for _ in range(199):
        clock.now += 3
        assert trouble.failed("Arrive Logistics", LANE, "x") is None
    clock.now += 3
    line = trouble.failed("Arrive Logistics", LANE, "x")
    assert "уже 10 мин" in line and "ошибок подряд: 201" in line


def test_a_lane_that_reads_again_is_reported_and_forgotten():
    trouble = LaneTrouble(clock=Clock())
    trouble.failed("Arrive Logistics", LANE, "x")
    assert trouble.broken("Arrive Logistics") == [LANE]
    assert trouble.recovered("Arrive Logistics", [LANE, "другое"]) == [
        f"Arrive Logistics: направление «{LANE}» снова читается"]
    assert trouble.broken("Arrive Logistics") == []
    assert trouble.failed("Arrive Logistics", LANE, "x").endswith("не прочиталось: x")


def test_boards_do_not_mix():
    trouble = LaneTrouble(clock=Clock())
    trouble.failed("Arrive Logistics", "A", "x")
    assert trouble.failed("Emerge", "A", "x") is not None
    assert trouble.broken("Emerge") == ["A"]

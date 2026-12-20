"""Видно, сколько раз за минуту читается каждая биржа."""

from __future__ import annotations

from navisphere.board_reads import BoardReads


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_reads_are_counted_per_board_for_the_last_minute():
    clock = Clock()
    reads = BoardReads(clock=clock)
    for _ in range(20):
        reads.read("C.H. Robinson")
        clock.now += 3
    reads.read("Emerge")

    snapshot = reads.snapshot()
    assert snapshot["C.H. Robinson"]["per_min"] == 20
    assert snapshot["Emerge"] == {"at": clock.now, "per_min": 1}


def test_a_board_that_stopped_keeps_its_last_read_time():
    clock = Clock()
    reads = BoardReads(clock=clock)
    reads.read("Echo")
    clock.now += 600
    assert reads.snapshot()["Echo"] == {"at": 1000.0, "per_min": 0}


def test_the_minute_line_lists_every_board_even_silent_ones():
    reads = BoardReads(clock=Clock())
    reads.read("Uber Freight")
    assert reads.line(["C.H. Robinson", "Uber Freight"]) == \
        "За минуту прочитано: C.H. Robinson 0, Uber Freight 1"

"""Сторож цикла: зависший цикл не держит бота бесконечно."""

import time

from navisphere.watchdog import CycleWatchdog


def test_a_stuck_cycle_is_noticed_once():
    fired = []
    dog = CycleWatchdog(limit_seconds=0.2, check_seconds=0.05, on_stuck=lambda: fired.append(1))
    dog.start()
    try:
        dog.cycle_started()
        time.sleep(0.6)
    finally:
        dog.stop()

    assert fired == [1], "один раз на зависание, а не каждые полсекунды"


def test_a_normal_cycle_is_left_alone():
    fired = []
    dog = CycleWatchdog(limit_seconds=0.5, check_seconds=0.05, on_stuck=lambda: fired.append(1))
    dog.start()
    try:
        for _ in range(3):
            dog.cycle_started()
            time.sleep(0.1)
            dog.cycle_finished()
            time.sleep(0.3)
    finally:
        dog.stop()

    assert fired == []


def test_a_failing_cure_does_not_kill_the_watchdog():
    calls = []

    def broken():
        calls.append(1)
        raise RuntimeError("не вышло")

    dog = CycleWatchdog(limit_seconds=0.1, check_seconds=0.05, on_stuck=broken)
    dog.start()
    try:
        dog.cycle_started()
        time.sleep(0.3)
        dog.cycle_finished()
        dog.cycle_started()
        time.sleep(0.3)
    finally:
        dog.stop()

    assert len(calls) == 2, "сбой лечения не остановил сторожа: второе зависание тоже замечено"

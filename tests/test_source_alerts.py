"""Сообщения о бирже, которая не ищет: у каждой биржи своё и с причиной.

Раньше сигнал «не читаются источники» был один на все биржи с кулдауном в час:
Arrive просил входа — и отвалившийся следом Echo молчал до часа. Так же было с
«биржа ничего не отдаёт», да ещё биржа считалась «сообщённой», даже если сигнал
подавили, — и про неё не писали больше никогда. С 25.11 «не ищет» ведёт сторож поиска
(`search_watch`): первое сообщение — через 2 минуты, напоминание — раз в 15 минут.
"""

import pytest

from navisphere import alerts, emptiness, runner, search_watch
from navisphere.config import Config
from navisphere.errors import ManualInterventionRequired
from navisphere.runner import PollResult, run_forever


class RecordingNotifier:
    def __init__(self):
        self.messages = []

    def send(self, text, **_kwargs):
        self.messages.append(text)

    def send_all(self, messages):
        collected = list(messages)
        self.messages.extend(collected)
        return len(collected)


@pytest.fixture
def config(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("EMPTY_SOURCE_MINUTES", "15")
    monkeypatch.setenv("ALERT_COOLDOWN_MINUTES", "60")
    return Config.load(tmp_path)


@pytest.fixture
def clock(monkeypatch):
    """Часы, которые двигает сценарий: каждый цикл — плюс 10 минут."""
    now = [1_000_000.0]
    monkeypatch.setattr(alerts.time, "time", lambda: now[0])
    monkeypatch.setattr(emptiness.time, "time", lambda: now[0])
    monkeypatch.setattr(search_watch.time, "time", lambda: now[0])
    monkeypatch.setattr(runner, "_wait_between_cycles", lambda *_a: None)
    monkeypatch.setattr(runner, "_start_menu", lambda *_a: (None, None, None))
    return now


def scripted(monkeypatch, clock, outcomes):
    queue = list(outcomes)

    def fake_poll(*_args, **_kwargs):
        if not queue:
            raise SystemExit("сценарий кончился")
        outcome = queue.pop(0)
        clock[0] += 10 * 60
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(runner, "poll_once", fake_poll)


def cycle(counts, failed=(), reasons=None):
    return PollResult(total=sum(counts.values()), new=0, sent=0, seeded=False,
                      failed=tuple(failed), by_source=dict(counts), reasons=dict(reasons or {}))


STOP = ManualInterventionRequired("стоп")


def about(messages, words):
    return [text for text in messages if all(word in text for word in words)]


def test_echo_failing_is_told_even_right_after_arrive(config, clock, monkeypatch):
    both = cycle({"Arrive": 0, "Echo": 0}, failed=["Arrive", "Echo"],
                 reasons={"Arrive": "сайт не дал войти", "Echo": "HTTP 500"})
    scripted(monkeypatch, clock, [
        cycle({"Arrive": 0, "Echo": 9}, failed=["Arrive"],
              reasons={"Arrive": "сайт не дал войти"}),
        both, both,
        STOP,
    ])
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert len(about(notifier.messages, ["Arrive", "не ищет"])) == 1
    echo = about(notifier.messages, ["Echo", "не ищет"])
    assert len(echo) == 1, notifier.messages
    assert "HTTP 500" in echo[0], "причина видна прямо в сообщении"


def test_the_same_board_failing_again_is_not_repeated_before_the_reminder(config, clock,
                                                                           monkeypatch):
    broken = cycle({"Echo": 0}, failed=["Echo"], reasons={"Echo": "HTTP 500"})
    scripted(monkeypatch, clock, [broken, broken, broken, STOP])
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert len(about(notifier.messages, ["Echo", "не ищет"])) == 1


def test_a_silent_echo_is_told_even_right_after_a_silent_arrive(config, clock, monkeypatch):
    scripted(monkeypatch, clock, [
        cycle({"Arrive": 0, "Echo": 5}),
        cycle({"Arrive": 0, "Echo": 5}),
        cycle({"Arrive": 0, "Echo": 0}),          # Arrive молчит 20 мин — сигнал
        cycle({"Arrive": 0, "Echo": 0}),
        cycle({"Arrive": 0, "Echo": 0}),          # Echo молчит 20 мин — свой сигнал
        STOP,
    ])
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert len(about(notifier.messages, ["ничего не отдаёт", "Arrive"])) == 1
    assert len(about(notifier.messages, ["ничего не отдаёт", "Echo"])) == 1


def test_a_held_back_silence_signal_comes_later_instead_of_never(config, clock, monkeypatch):
    quiet, alive = cycle({"Echo": 0}), cycle({"Echo": 5})
    scripted(monkeypatch, clock, [
        quiet, quiet, quiet,                      # сигнал №1
        alive,                                    # ожила
        quiet, quiet, quiet,                      # снова молчит, но кулдаун ещё идёт
        quiet, quiet, quiet,                      # кулдаун прошёл — сигнал №2
        STOP,
    ])
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert len(about(notifier.messages, ["ничего не отдаёт", "Echo"])) == 2


def quick_cycles(monkeypatch, outcomes, step):
    """Циклы по сценарию, между ними — `step` секунд."""
    now = [2_000_000.0]
    monkeypatch.setattr(alerts.time, "time", lambda: now[0])
    monkeypatch.setattr(emptiness.time, "time", lambda: now[0])
    monkeypatch.setattr(search_watch.time, "time", lambda: now[0])
    queue = list(outcomes)

    def fake_poll(*_args, **_kwargs):
        if not queue:
            raise SystemExit("сценарий кончился")
        outcome = queue.pop(0)
        now[0] += step
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(runner, "poll_once", fake_poll)


UBER_DOWN = cycle({"Uber": 0}, failed=["Uber"], reasons={"Uber": "An unknown error occurred"})
UBER_OK = cycle({"Uber": 12})


def test_a_single_failed_read_is_not_told(config, clock, monkeypatch):
    """Uber споткнулся на один цикл и снова читается — писать «не ищет» незачем."""
    quick_cycles(monkeypatch, [UBER_OK, UBER_DOWN, UBER_DOWN, UBER_OK] * 3 + [STOP], step=4)
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert about(notifier.messages, ["Uber", "не ищет"]) == []


def test_a_board_down_for_over_two_minutes_is_told(config, clock, monkeypatch):
    quick_cycles(monkeypatch, [UBER_DOWN] * 40 + [STOP], step=4)
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    told = about(notifier.messages, ["Uber", "не ищет"])
    assert len(told) == 1 and "An unknown error occurred" in told[0]


def test_cycles_where_a_board_just_waits_its_turn_do_not_reset_the_count(config, clock,
                                                                          monkeypatch):
    """Echo читается раз в 30 с: циклы между чтениями — не «наладилось»."""
    down = cycle({"Echo": 0}, failed=["Echo"], reasons={"Echo": "HTTP 502"})
    waiting = PollResult(total=0, new=0, sent=0, seeded=False, by_source={"Echo": 0},
                         idle=("Echo",))
    quick_cycles(monkeypatch, ([down] + [waiting] * 7) * 5 + [STOP], step=4)
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert len(about(notifier.messages, ["Echo", "не ищет"])) == 1


def test_a_board_still_down_is_reminded_and_its_return_is_told(config, clock, monkeypatch):
    """25.11: Arrive без входа три часа — человек должен это видеть, а не раз в час."""
    down = cycle({"Arrive": 0}, failed=["Arrive"], reasons={"Arrive": "сайт не пускает"})
    scripted(monkeypatch, clock, [down, down, down, down, cycle({"Arrive": 7}), STOP])
    notifier = RecordingNotifier()

    run_forever(config, None, notifier)

    assert len(about(notifier.messages, ["Arrive", "не ищет"])) == 2, notifier.messages
    assert about(notifier.messages, ["Arrive", "всё ещё не ищет"])
    assert about(notifier.messages, ["🟢", "Arrive", "снова ищет"])

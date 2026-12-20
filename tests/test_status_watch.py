"""Смена статуса груза уходит в чат, только если она настоящая."""

from __future__ import annotations

from dataclasses import dataclass

from navisphere.status_watch import StatusWatch


@dataclass(frozen=True)
class Load:
    key: str
    kind: str


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def read(watch, kind, was="online", key="ch:1"):
    load = Load(key, kind)
    changed = [(load, was)] if kind != was else []
    return watch.settle(changed, [key])


def test_a_change_is_told_once_it_holds_for_two_reads():
    watch = StatusWatch(clock=Clock())
    assert read(watch, "contact") == ([], [])
    tell, quiet = read(watch, "contact")
    assert [load.kind for load, _was in tell] == ["contact"] and quiet == []


def test_a_status_that_jumps_back_and_forth_is_never_told():
    """00:42 21.11: Contact ↔ Online на каждом чтении — пять сообщений подряд."""
    watch = StatusWatch(clock=Clock())
    for _ in range(5):
        assert read(watch, "contact") == ([], [])
        assert read(watch, "online") == ([], [])


def test_one_load_is_told_at_most_once_in_fifteen_minutes():
    clock = Clock()
    watch = StatusWatch(clock=clock)
    read(watch, "contact")
    assert read(watch, "contact")[0]
    # Через минуту снова сменился и держится — запоминаем молча, в чат не пишем.
    clock.now += 60
    read(watch, "online", was="contact")
    tell, quiet = read(watch, "online", was="contact")
    assert tell == [] and [load.kind for load in quiet] == ["online"]
    # Через 15 минут — снова можно сказать.
    clock.now += 15 * 60
    read(watch, "contact", was="online")
    assert read(watch, "contact", was="online")[0]


def test_other_loads_do_not_wait_for_each_other():
    watch = StatusWatch(clock=Clock())
    first, second = Load("ch:1", "contact"), Load("ch:2", "contact")
    watch.settle([(first, "online")], ["ch:1", "ch:2"])
    tell, _quiet = watch.settle([(first, "online"), (second, "online")], ["ch:1", "ch:2"])
    assert [load.key for load, _was in tell] == ["ch:1"]


def test_one_read_is_enough_when_asked():
    watch = StatusWatch(confirm_reads=1, clock=Clock())
    assert read(watch, "contact")[0]

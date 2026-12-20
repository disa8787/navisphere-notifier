"""Только что добавленный маршрут не заваливает чат."""

from navisphere.first_look import first_look
from navisphere.loads import Load

ROUTE = "Joliet, IL → Laredo, TX"


def loads(count, lane=ROUTE):
    return [Load(load_id=str(index), lane=lane, rate=f"${1000 + index * 100}", miles="1,000")
            for index in range(count)]


def test_the_best_loads_go_first_the_rest_are_remembered():
    to_send, quiet, notes = first_look(loads(25), [ROUTE], limit=10)

    assert [load.load_id for load in to_send] == [str(i) for i in range(24, 14, -1)], \
        "десять с лучшей ставкой за милю"
    assert len(quiet) == 15
    assert "25" in notes[0] and "10 лучших" in notes[0]


def test_a_small_route_is_sent_whole():
    to_send, quiet, notes = first_look(loads(3), [ROUTE], limit=10)

    assert len(to_send) == 3 and quiet == []
    assert "3" in notes[0]


def test_an_empty_route_says_so():
    to_send, quiet, notes = first_look([], [ROUTE])

    assert to_send == [] and quiet == []
    assert "грузов нет" in notes[0]


def test_old_routes_are_untouched():
    old = loads(30, lane="Mundelein → Dallas")

    to_send, quiet, notes = first_look(old + loads(2), [ROUTE], limit=10)

    assert len(to_send) == 32 and quiet == []
    assert len(notes) == 1


def test_no_new_routes_no_change():
    fresh = loads(5)

    assert first_look(fresh, []) == (fresh, [], [])

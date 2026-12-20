"""Один и тот же груз не должен приходить дважды.

Биржи снимают и заново выкладывают объявления: маршрут, даты и вес те же, а
номер новый. По номеру такой груз выглядит новым, поэтому сверяем ещё и суть.
"""

from navisphere.loads import Load
from navisphere.runner import select_new
from navisphere.seen_store import SeenStore


def load(**fields):
    base = dict(load_id="1", origin="Lincolnshire, IL (7 mi)", destination="Fort Worth, TX (30 mi)",
                pickup_date="Fri Oct 9, 13:00", delivery_date="Mon Oct 12, 01:00",
                equipment="V", miles="980", weight="16,358", source="arrive")
    base.update(fields)
    return Load(**base)


def test_the_same_load_under_a_new_number_is_not_sent_again():
    first = load(load_id="9706287")
    store = SeenStore.empty().remember(first.marks())

    again = load(load_id="9999999")

    assert select_new([again], store) == [], "это тот же груз, только перевыложенный"


def test_a_different_load_still_goes_through():
    store = SeenStore.empty().remember(load(load_id="9706287").marks())

    other = load(load_id="9999999", destination="Houston, TX (12 mi)")

    assert len(select_new([other], store)) == 1


def test_a_new_date_makes_it_a_new_load():
    """Тот же маршрут на другой день — это другая работа."""
    store = SeenStore.empty().remember(load(load_id="1").marks())

    later = load(load_id="2", pickup_date="Sat Oct 10, 13:00")

    assert len(select_new([later], store)) == 1


def test_repeats_inside_one_cycle_are_collapsed():
    """Один груз в двух лейнах — одно сообщение."""
    store = SeenStore.empty().remember(["что-то"])

    pair = [load(load_id="1", lane="туда"), load(load_id="2", lane="обратно")]

    assert len(select_new(pair, store)) == 1


def test_a_load_without_a_route_is_judged_by_its_number_only():
    """Если сути нет, сверять нечего — работает прежняя защита по номеру."""
    store = SeenStore.empty().remember(Load(load_id="5", source="uber").marks())

    assert select_new([Load(load_id="5", source="uber")], store) == []
    assert len(select_new([Load(load_id="6", source="uber")], store)) == 1


def test_marks_carry_both_the_number_and_the_essence():
    marks = load(load_id="77").marks(kind="contact")

    keys = [key for key, _kind in marks]
    assert "arrive:id:77" in keys
    assert any(key.startswith("arrive:same:") for key in keys), "отпечаток груза тоже помним"
    assert all(kind == "contact" for _key, kind in marks)


def test_the_essence_does_not_depend_on_the_deadhead_text():
    """«(7 mi)» — это расстояние до точки поиска, у разных лейнов оно разное."""
    one = load(load_id="1", origin="Lincolnshire, IL (7 mi)")
    two = load(load_id="2", origin="Lincolnshire, IL (120 mi)")

    assert one.fingerprint == two.fingerprint


def test_old_entries_get_their_fingerprint_quietly(tmp_path, telegram_env, monkeypatch):
    """Грузы, записанные до этой защиты, лежат без отпечатка — допишем молча."""
    from contextlib import contextmanager

    from navisphere import runner
    from navisphere.config import Config
    from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig, Sites

    known = load(load_id="555")
    config = Config.load(tmp_path)
    SeenStore.empty().remember([known.key]).save(config.seen_store_path)

    source = SearchConfig(
        mode="dom", find_loads_url="https://site.test/board",
        lanes=(Lane(name="Лейн", url="https://site.test/board?originCity=Dallas"),),
        api=ApiSettings(), dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
        name="Arrive", slug="arrive", url_match="site.test",
    )

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [])

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "ensure_lane_tabs", lambda _c, pages, *_a, **_k: pages)
    monkeypatch.setattr(runner, "_open_missing_plain_tabs", lambda *_a, **_k: [])
    monkeypatch.setattr(runner, "read_open_tabs", lambda *_a, **_k: [known])

    class Silent:
        def send(self, *_a, **_k):
            raise AssertionError("знакомый груз слать повторно нельзя")

    result = runner.poll_once(config, Sites(sources=(source,)), Silent())

    assert result.sent == 0
    assert known.fingerprint in SeenStore.load(config.seen_store_path), \
        "со следующего раза перевыложенный груз уже не пройдёт"


def test_two_different_loads_on_one_lane_and_day_are_both_new():
    """Тот же маршрут, день и фургон, но другой вес — это другой груз, а не перевыложенный."""
    light = load(load_id="A1", weight="12,000")
    heavy = load(load_id="B2", weight="40,000")

    assert select_new([light, heavy], SeenStore.empty()) == [light, heavy]
    store = SeenStore.empty().remember(light.marks())
    assert select_new([heavy], store) == [heavy]


def test_a_shown_load_still_on_the_board_gets_its_memory_extended():
    import time as clock

    from navisphere.runner import SEEN_REFRESH_SECONDS, _still_there

    old = load(load_id="7")
    store = SeenStore.empty().remember(old.marks(), now=clock.time() - SEEN_REFRESH_SECONDS - 60)

    assert {key for key, _kind in _still_there([old], store)} == set(old.keys())
    fresh = SeenStore.empty().remember(old.marks())
    assert _still_there([old], fresh) == [], "недавно отмеченный — без лишней записи"

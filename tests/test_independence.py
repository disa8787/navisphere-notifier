"""Независимость бортов и уведомления о смене статуса груза."""

from contextlib import contextmanager

import pytest

from navisphere import runner
from navisphere.config import Config
from navisphere.loads import Load
from navisphere.runner import poll_once, select_changed
from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig, Sites
from navisphere.seen_store import SeenStore


class RecordingNotifier:
    def __init__(self):
        self.messages = []

    def send(self, text, **_kwargs):
        self.messages.append(text)


@pytest.fixture
def config(tmp_path, telegram_env):
    config = Config.load(tmp_path)
    # Непустой стор: иначе цикл только «засеет» базовый уровень.
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    return config


def source(slug, name, host, use_kinds=False):
    return SearchConfig(
        mode="dom", find_loads_url=f"https://{host}/board",
        lanes=(Lane(name="Лейн", url=f"https://{host}/board?originCity=Dallas"),),
        api=ApiSettings(), dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
        name=name, slug=slug, url_match=host, use_kinds=use_kinds,
    )


class Tab:
    def __init__(self, url):
        self.url = url

    def goto(self, url, **_kwargs):
        self.url = url

    def reload(self, **_kwargs):
        pass


def wire(monkeypatch, tabs, fetch):
    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), tabs)

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "ensure_lane_tabs",
                        lambda _ctx, pages, *_a, **_k: pages)
    monkeypatch.setattr(runner, "fetch_loads", fetch)


# ----------------------------------------------------------- независимость бортов

def test_broken_source_does_not_stop_the_others(config, monkeypatch):
    """Arrive лёг — CH и Uber всё равно должны отработать."""
    sites = Sites(sources=(source("ch", "C.H. Robinson", "chr.test"),
                           source("arrive", "Arrive", "arrive.test"),
                           source("uber", "Uber", "uber.test")))
    tabs = [Tab("https://chr.test/board?originCity=Dallas"),
            Tab("https://arrive.test/board?originCity=Dallas"),
            Tab("https://uber.test/board?originCity=Dallas")]

    def fetch(page, _c, _s, **_k):
        if "arrive.test" in page.url:
            raise RuntimeError("сайт не отвечает")
        return [Load(load_id="1" if "chr" in page.url else "2")]

    wire(monkeypatch, tabs, fetch)
    notifier = RecordingNotifier()

    result = poll_once(config, sites, notifier)

    assert result.total == 2, "грузы с живых сайтов должны дойти"
    assert result.sent == 2
    assert result.failed == ("Arrive",)


def test_all_sources_broken_is_a_cycle_failure(config, monkeypatch):
    from navisphere.errors import FetchError

    sites = Sites(sources=(source("ch", "C.H. Robinson", "chr.test"),
                           source("arrive", "Arrive", "arrive.test")))
    tabs = [Tab("https://chr.test/board?originCity=Dallas"),
            Tab("https://arrive.test/board?originCity=Dallas")]

    def fetch(_page, _c, _s, **_k):
        raise RuntimeError("всё легло")

    wire(monkeypatch, tabs, fetch)

    with pytest.raises(FetchError, match="ни один источник"):
        poll_once(config, sites, RecordingNotifier())


def test_logout_on_one_site_does_not_block_the_rest(config, monkeypatch):
    """Разлогин на одном сайте — его личная беда, остальные продолжают."""
    from navisphere.errors import SessionExpired

    sites = Sites(sources=(source("ch", "C.H. Robinson", "chr.test"),
                           source("uber", "Uber", "uber.test")))
    tabs = [Tab("https://chr.test/board?originCity=Dallas"),
            Tab("https://uber.test/board?originCity=Dallas")]

    def fetch(page, _c, _s, **_k):
        if "chr.test" in page.url:
            raise SessionExpired("вы не залогинены")
        return [Load(load_id="7")]

    wire(monkeypatch, tabs, fetch)

    result = poll_once(config, sites, RecordingNotifier())

    assert result.failed == ("C.H. Robinson",)
    assert result.sent == 1


# ----------------------------------------------------------- смена статуса груза

def test_online_load_becoming_contact_is_reported(config, monkeypatch):
    """Главный случай: груз был биржевым, стал «Contact CHR»."""
    sites = Sites(sources=(source("ch", "C.H. Robinson", "chr.test", use_kinds=True),))
    tabs = [Tab("https://chr.test/board?originCity=Dallas")]

    SeenStore.empty().remember([("ch:id:555", "online")]).save(config.seen_store_path)
    wire(monkeypatch, tabs,
         lambda *_a, **_k: [Load(load_id="555", booking="Contact CHR")])
    notifier = RecordingNotifier()

    result = poll_once(config, sites, notifier)

    assert result.new == 0, "груз не новый — он уже был показан"
    assert result.changed == 1
    assert result.sent == 1
    assert "Статус изменился" in notifier.messages[0]
    assert "Online only" in notifier.messages[0]
    assert "Contact CHR" in notifier.messages[0]


def test_status_change_is_reported_once(config, monkeypatch):
    sites = Sites(sources=(source("ch", "C.H. Robinson", "chr.test", use_kinds=True),))
    tabs = [Tab("https://chr.test/board?originCity=Dallas")]

    SeenStore.empty().remember([("ch:id:555", "online")]).save(config.seen_store_path)
    wire(monkeypatch, tabs,
         lambda *_a, **_k: [Load(load_id="555", booking="Contact CHR")])
    notifier = RecordingNotifier()

    poll_once(config, sites, notifier)
    notifier.messages.clear()
    second = poll_once(config, sites, notifier)

    assert second.changed == 0
    assert notifier.messages == [], "повторно про то же изменение не пишем"


def test_unchanged_status_is_silent(config, monkeypatch):
    sites = Sites(sources=(source("ch", "C.H. Robinson", "chr.test", use_kinds=True),))
    tabs = [Tab("https://chr.test/board?originCity=Dallas")]

    SeenStore.empty().remember([("ch:id:555", "contact")]).save(config.seen_store_path)
    wire(monkeypatch, tabs,
         lambda *_a, **_k: [Load(load_id="555", booking="Contact CHR")])
    notifier = RecordingNotifier()

    result = poll_once(config, sites, notifier)

    assert result.changed == 0
    assert notifier.messages == []


def test_load_without_known_previous_kind_is_not_reported(config, monkeypatch):
    """Грузы, записанные до появления этой возможности, не должны «измениться» разом."""
    sites = Sites(sources=(source("ch", "C.H. Robinson", "chr.test", use_kinds=True),))
    tabs = [Tab("https://chr.test/board?originCity=Dallas")]

    SeenStore.empty().remember(["ch:id:555"]).save(config.seen_store_path)
    wire(monkeypatch, tabs,
         lambda *_a, **_k: [Load(load_id="555", booking="Contact CHR")])
    notifier = RecordingNotifier()

    result = poll_once(config, sites, notifier)

    assert result.changed == 0
    assert notifier.messages == []
    # но тип теперь записан — следующая смена уже будет замечена
    assert SeenStore.load(config.seen_store_path).kind_of("ch:id:555") == "contact"


def test_select_changed_ignores_loads_without_kind():
    store = SeenStore.empty().remember([("uber:id:1", "")])

    assert select_changed([Load(load_id="1", source="uber")], store) == []


# ----------------------------------------------------------- лишние вкладки

def test_extra_tabs_are_ignored(config, monkeypatch, caplog):
    """Человек открыл лишнюю вкладку с чужим направлением — её грузы не нужны."""
    from navisphere.runner import _tabs_for_lanes

    plain_source = SearchConfig(
        mode="dom", find_loads_url="https://site.test/board",
        lanes=(Lane(name="Первое"), Lane(name="Второе")),
        api=ApiSettings(), dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
        name="Сайт", slug="s", url_match="site.test",
    )
    pages = [Tab("https://site.test/board") for _ in range(5)]

    with caplog.at_level("WARNING"):
        kept = _tabs_for_lanes(pages, plain_source)

    assert len(kept) == 2
    assert any("лишние не читаю" in record.getMessage() for record in caplog.records)


def test_tabs_with_lane_urls_are_not_limited():
    """У сайтов с фильтрами в адресе вкладки и так отбираются по лейну."""
    from navisphere.runner import _tabs_for_lanes

    with_urls = source("ch", "C.H. Robinson", "chr.test")
    pages = [Tab("https://chr.test/board?originCity=Dallas") for _ in range(3)]

    assert len(_tabs_for_lanes(pages, with_urls)) == 3


def test_extra_tab_first_does_not_push_out_a_real_one():
    """Лишняя вкладка оказалась первой — направления всё равно разбираются по ней же."""
    from navisphere.runner import _tabs_for_lanes

    with_setup = SearchConfig(
        mode="dom", find_loads_url="https://site.test/board",
        lanes=(Lane(name="MUN→DAL", setup=({"action": "click", "selector": "#a"},),
                    expect={"origin": "Mundelein", "destination": "Dallas"}),
               Lane(name="DAL→MUN", setup=({"action": "click", "selector": "#b"},),
                    expect={"origin": "Dallas", "destination": "Mundelein"})),
        api=ApiSettings(), dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
        name="Сайт", slug="s", url_match="site.test",
        lane_name_selectors={"origin": "#o", "destination": "#d"},
    )

    class Showing(Tab):
        def __init__(self, origin, destination):
            super().__init__("https://site.test/board")
            self.places = (origin, destination)

    чужая = Showing("Mundelein, IL", "San Antonio, TX")
    прямая = Showing("Mundelein, IL", "Dallas, TX")
    обратная = Showing("Dallas, TX", "Mundelein, IL")

    import navisphere.runner as runner_module
    original = runner_module._page_places
    runner_module._page_places = lambda page, _s: page.places
    try:
        kept = _tabs_for_lanes([чужая, прямая, обратная], with_setup)
    finally:
        runner_module._page_places = original

    assert kept == [прямая, обратная], "читаем те вкладки, что уже на нужных направлениях"


def test_a_status_change_of_a_long_shown_load_is_reported_once(config, monkeypatch):
    """Груз показан давно (память продлевается) и сменил статус — продление не должно
    вернуть старый тип брони, иначе «статус изменился» приходил бы каждый цикл."""
    import time as clock

    sites = Sites(sources=(source("ch", "C.H. Robinson", "chr.test", use_kinds=True),))
    tabs = [Tab("https://chr.test/board?originCity=Dallas")]
    long_ago = clock.time() - 2 * 86_400
    SeenStore.empty().remember([("ch:id:555", "online")], now=long_ago) \
        .save(config.seen_store_path)
    wire(monkeypatch, tabs,
         lambda *_a, **_k: [Load(load_id="555", booking="Contact CHR")])
    notifier = RecordingNotifier()

    first = poll_once(config, sites, notifier)
    second = poll_once(config, sites, notifier)

    assert first.changed == 1 and second.changed == 0
    assert SeenStore.load(config.seen_store_path).kind_of("ch:id:555") == "contact"


def test_a_jumping_status_reaches_the_chat_only_once_it_holds(config, monkeypatch):
    """21.11 00:42: Contact ↔ Online на каждом чтении — пять сообщений за 16 секунд."""
    from navisphere.status_watch import StatusWatch

    monkeypatch.setattr(runner, "STATUS_WATCH", StatusWatch())
    sites = Sites(sources=(source("ch", "C.H. Robinson", "chr.test", use_kinds=True),))
    tabs = [Tab("https://chr.test/board?originCity=Dallas")]
    SeenStore.empty().remember([("ch:id:555", "online")]).save(config.seen_store_path)
    booking = {"now": "Contact CHR"}
    wire(monkeypatch, tabs, lambda *_a, **_k: [Load(load_id="555", booking=booking["now"])])
    notifier = RecordingNotifier()

    for now in ("Contact CHR", "Online only", "Contact CHR", "Online only"):
        booking["now"] = now
        poll_once(config, sites, notifier)
    assert notifier.messages == [], "статус скачет — в чат ничего"

    booking["now"] = "Contact CHR"
    poll_once(config, sites, notifier)
    poll_once(config, sites, notifier)
    assert len(notifier.messages) == 1 and "Contact CHR" in notifier.messages[0]
    assert SeenStore.load(config.seen_store_path).kind_of("ch:id:555") == "contact"


def test_status_changes_switched_off_in_the_menu_are_remembered_silently(config, monkeypatch):
    import json as _json

    sites = Sites(sources=(source("ch", "C.H. Robinson", "chr.test", use_kinds=True),))
    tabs = [Tab("https://chr.test/board?originCity=Dallas")]
    config.search_config_path.write_text(_json.dumps({"notify": {"send_changed": False}}),
                                         encoding="utf-8")
    SeenStore.empty().remember([("ch:id:555", "online")]).save(config.seen_store_path)
    wire(monkeypatch, tabs, lambda *_a, **_k: [Load(load_id="555", booking="Contact CHR")])
    notifier = RecordingNotifier()

    poll_once(config, sites, notifier)
    poll_once(config, sites, notifier)

    assert notifier.messages == []
    assert SeenStore.load(config.seen_store_path).kind_of("ch:id:555") == "contact"


# ----------------------------------------------------------- статистика по направлениям

def test_each_reading_is_counted_per_lane_for_the_menu(config, monkeypatch):
    """После опроса в счёте по направлениям — грузы живой биржи, упавшей там нет."""
    sites = Sites(sources=(source("ch", "C.H. Robinson", "chr.test"),
                           source("arrive", "Arrive", "arrive.test")))
    tabs = [Tab("https://chr.test/board?originCity=Dallas"),
            Tab("https://arrive.test/board?originCity=Dallas")]

    def fetch(page, _c, _s, **_k):
        if "arrive.test" in page.url:
            raise RuntimeError("сайт не отвечает")
        return [Load(load_id="1", rate="$2,000", miles="800", lane="Лейн"),
                Load(load_id="2", lane="Лейн")]

    wire(monkeypatch, tabs, fetch)

    poll_once(config, sites, RecordingNotifier())

    counted = runner.LANE_STATS.snapshot()
    assert counted["C.H. Robinson"]["lanes"]["Лейн"] == {"loads": 2, "best_rpm": 2.5}
    assert "Arrive" not in counted

from contextlib import contextmanager

import pytest

from navisphere.config import Config
from navisphere.loads import Load
from navisphere.runner import next_delay, poll_once, select_new
from navisphere.seen_store import SeenStore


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
def config(tmp_path, telegram_env):
    return Config.load(tmp_path)


@pytest.fixture
def fake_browser(monkeypatch):
    """Подменяет браузер: тестируем дедупликацию, а не Playwright."""
    state = {"loads": []}

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [_FakePage()])

    monkeypatch.setattr("navisphere.runner.open_session", fake_session)
    monkeypatch.setattr("navisphere.runner.ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr("navisphere.runner.fetch_loads",
                        lambda *_a, **_k: list(state["loads"]))
    return state


class _FakePage:
    url = "https://www.navispherecarrier.com/find-loads"

    def goto(self, *_args, **_kwargs):
        return None


def test_select_new_filters_out_seen_loads():
    store = SeenStore.empty().remember(["id:1"])
    fresh = select_new([Load(load_id="1"), Load(load_id="2")], store)

    assert [load.load_id for load in fresh] == ["2"]


def test_select_new_collapses_duplicates_inside_one_batch():
    fresh = select_new([Load(load_id="7"), Load(load_id="7")], SeenStore.empty())
    assert len(fresh) == 1


def test_select_new_preserves_order():
    loads = [Load(load_id=str(i)) for i in range(5)]
    assert [load.load_id for load in select_new(loads, SeenStore.empty())] == list("01234")


def test_first_run_seeds_without_per_load_messages(config, fake_browser):
    fake_browser["loads"] = [Load(load_id="1"), Load(load_id="2")]
    notifier = RecordingNotifier()

    result = poll_once(config, _search(), notifier)

    assert result.seeded is True
    assert result.sent == 0
    assert len(notifier.messages) == 1
    assert "базовый уровень" in notifier.messages[0]


def test_second_poll_notifies_only_about_new_loads(config, fake_browser):
    notifier = RecordingNotifier()
    fake_browser["loads"] = [Load(load_id="1")]
    poll_once(config, _search(), notifier)  # первый запуск: сеем

    notifier.messages.clear()
    fake_browser["loads"] = [Load(load_id="1"), Load(load_id="2", origin="Dallas")]
    result = poll_once(config, _search(), notifier)

    assert result.total == 2
    assert result.new == 1
    assert result.sent == 1
    assert "Dallas" in notifier.messages[0]


def test_repeated_poll_with_same_loads_sends_nothing(config, fake_browser):
    notifier = RecordingNotifier()
    fake_browser["loads"] = [Load(load_id="1")]
    poll_once(config, _search(), notifier)
    notifier.messages.clear()

    result = poll_once(config, _search(), notifier)

    assert result.new == 0
    assert notifier.messages == []


def test_dry_run_does_not_send_or_persist(config, fake_browser):
    fake_browser["loads"] = [Load(load_id="1")]
    notifier = RecordingNotifier()

    poll_once(config, _search(), notifier, dry_run=True)

    assert notifier.messages == []
    assert not config.seen_store_path.exists()


def test_notify_on_first_run_sends_every_load(tmp_path, telegram_env, monkeypatch, fake_browser):
    monkeypatch.setenv("NOTIFY_ON_FIRST_RUN", "1")
    config = Config.load(tmp_path)
    fake_browser["loads"] = [Load(load_id="1"), Load(load_id="2")]
    notifier = RecordingNotifier()

    result = poll_once(config, _search(), notifier)

    assert result.seeded is False
    assert result.sent == 2


def test_next_delay_uses_interval_without_failures(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("POLL_JITTER_SECONDS", "0")
    config = Config.load(tmp_path)
    assert next_delay(config, failures=0) == config.poll_interval_seconds


def test_next_delay_backs_off_on_failures(tmp_path, telegram_env, monkeypatch):
    monkeypatch.setenv("POLL_JITTER_SECONDS", "0")
    config = Config.load(tmp_path)

    assert next_delay(config, 1) > next_delay(config, 0)
    assert next_delay(config, 10) <= 1800


def test_next_delay_stays_within_jitter_bounds(config):
    base = config.poll_interval_seconds
    for _ in range(20):
        delay = next_delay(config, 0)
        assert base <= delay <= base + config.poll_jitter_seconds


def _search(lanes=1):
    from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig

    return SearchConfig(
        mode="dom",
        find_loads_url="https://www.navispherecarrier.com/find-loads",
        lanes=tuple(Lane(name=f"Лейн {i + 1}") for i in range(lanes)),
        api=ApiSettings(),
        dom=DomSettings(row_selector="tr", field_selectors={"origin": ".o"}),
    )


class HalfBrokenNotifier:
    """Падает на N-м сообщении — имитация обрыва связи посреди пачки."""

    def __init__(self, fail_at):
        self.fail_at = fail_at
        self.messages = []

    def send(self, text, **_kwargs):
        if len(self.messages) == self.fail_at:
            raise RuntimeError("Telegram недоступен")
        self.messages.append(text)


def test_partial_send_failure_keeps_delivered_loads_out_of_the_next_batch(
    config, fake_browser, monkeypatch
):
    monkeypatch.setattr("navisphere.runner.time.sleep", lambda _s: None)
    fake_browser["loads"] = [Load(load_id="1")]
    poll_once(config, _search(), RecordingNotifier())  # сеем первый груз

    fake_browser["loads"] = [Load(load_id=str(i)) for i in range(1, 5)]
    broken = HalfBrokenNotifier(fail_at=2)
    with pytest.raises(RuntimeError):
        poll_once(config, _search(), broken)

    # Доставленные два — запомнены, недоставленные вернутся в следующем цикле.
    retry = RecordingNotifier()
    result = poll_once(config, _search(), retry)

    assert broken.messages, "первые сообщения успели уйти"
    assert result.new == 1, "повторно уходит только то, что не доставилось"
    assert len(retry.messages) == 1
    assert not set(broken.messages) & set(retry.messages), "доставленное не должно дублироваться"


def test_failed_first_message_is_retried_next_cycle(config, fake_browser):
    fake_browser["loads"] = [Load(load_id="1")]
    poll_once(config, _search(), RecordingNotifier())

    fake_browser["loads"] = [Load(load_id="1"), Load(load_id="2")]
    with pytest.raises(RuntimeError):
        poll_once(config, _search(), HalfBrokenNotifier(fail_at=0))

    retry = RecordingNotifier()
    assert poll_once(config, _search(), retry).new == 1


def test_attached_mode_does_not_touch_the_users_tab(config, monkeypatch, tmp_path):
    """В браузере пользователя бот не навигирует и не перезагружает вкладку."""
    from contextlib import contextmanager

    actions = []

    class WatchfulPage:
        url = "https://www.navispherecarrier.com/find-loads"

        def goto(self, *_a, **_k):
            actions.append("goto")

        def reload(self, *_a, **_k):
            actions.append("reload")

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [WatchfulPage()])

    monkeypatch.setattr("navisphere.runner.open_session", fake_session)
    monkeypatch.setattr("navisphere.runner.ensure_session", lambda *_a, **_k: None)
    captured = {}

    def fake_fetch(_page, _context, _search, *, navigate=True, lane=None, kinds=None, needs_detail=None):
        captured["navigate"] = navigate
        captured["lane"] = lane.name if lane else None
        return []

    monkeypatch.setattr("navisphere.runner.fetch_loads", fake_fetch)

    poll_once(config, _search(), RecordingNotifier())

    assert actions == [], "никаких goto/reload по чужой вкладке"
    assert captured["navigate"] is False
    assert captured["lane"], "у вкладки должно быть имя лейна"


def test_reload_before_read_is_opt_in(tmp_path, telegram_env, monkeypatch):
    from contextlib import contextmanager

    monkeypatch.setenv("RELOAD_BEFORE_READ", "1")
    config = Config.load(tmp_path)
    actions = []

    class WatchfulPage:
        url = "https://www.navispherecarrier.com/find-loads"

        def reload(self, *_a, **_k):
            actions.append("reload")

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [WatchfulPage()])

    monkeypatch.setattr("navisphere.runner.open_session", fake_session)
    monkeypatch.setattr("navisphere.runner.ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr("navisphere.runner.fetch_loads", lambda *_a, **_k: [])

    poll_once(config, _search(), RecordingNotifier())

    assert actions == ["reload"]


def test_three_tabs_are_all_read_and_labelled(config, monkeypatch):
    """Каждая вкладка — свой лейн, имя берётся из её фильтров."""
    from contextlib import contextmanager

    class Tab:
        def __init__(self, url):
            self.url = url

        def reload(self, *_a, **_k):
            pass

    tabs = [
        Tab("https://x/find-loads/single?originCity=Dallas&originStateProvinceCode=TX"),
        Tab("https://x/find-loads/single?originCity=Houston&originStateProvinceCode=TX"),
        Tab("https://x/find-loads/single?originCity=Columbus&originStateProvinceCode=OH"),
    ]

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), tabs)

    seen_lanes = []

    def fake_fetch(page, _context, _search, *, navigate=True, lane=None, kinds=None, needs_detail=None):
        seen_lanes.append(lane.name)
        return [Load(load_id=f"{lane.name}-1")]

    monkeypatch.setattr("navisphere.runner.open_session", fake_session)
    monkeypatch.setattr("navisphere.runner.ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr("navisphere.runner.fetch_loads", fake_fetch)

    result = poll_once(config, _search(lanes=3), RecordingNotifier())

    assert seen_lanes == [
        "Dallas, TX → куда угодно",
        "Houston, TX → куда угодно",
        "Columbus, OH → куда угодно",
    ]
    assert result.total == 3


def test_one_broken_tab_does_not_stop_the_others(config, monkeypatch):
    from contextlib import contextmanager

    class Tab:
        def __init__(self, url):
            self.url = url

        def goto(self, url, **_kwargs):
            self.url = url

    tabs = [Tab("https://x/find-loads/single?originCity=A"),
            Tab("https://x/find-loads/single?originCity=B")]

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), tabs)

    def fake_fetch(page, _context, _search, *, navigate=True, lane=None, kinds=None, needs_detail=None):
        if "originCity=A" in page.url:
            raise RuntimeError("вкладка зависла")
        return [Load(load_id="ok")]

    monkeypatch.setattr("navisphere.runner.open_session", fake_session)
    monkeypatch.setattr("navisphere.runner.ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr("navisphere.runner.fetch_loads", fake_fetch)

    assert poll_once(config, _search(lanes=2), RecordingNotifier()).total == 1


def test_logout_in_the_only_source_fails_the_cycle(config, monkeypatch):
    """Если лёг единственный источник, читать больше нечего — это сбой цикла."""
    from contextlib import contextmanager

    from navisphere.errors import SessionExpired

    class Tab:
        url = "https://x/find-loads/single?originCity=A"

        def goto(self, url, **_kwargs):
            self.url = url

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [Tab(), Tab()])

    def boom(*_a, **_k):
        raise SessionExpired("вы не залогинены")

    monkeypatch.setattr("navisphere.runner.open_session", fake_session)
    monkeypatch.setattr("navisphere.runner.ensure_session", boom)

    from navisphere.errors import FetchError

    with pytest.raises(FetchError, match="ни один источник"):
        poll_once(config, _search(), RecordingNotifier())


def test_same_load_in_two_tabs_is_sent_once(config, monkeypatch):
    """Перекрывающиеся лейны не должны давать два уведомления об одном грузе."""
    from contextlib import contextmanager

    class Tab:
        def __init__(self, url):
            self.url = url

        def goto(self, url, **_kwargs):
            self.url = url

    tabs = [Tab("https://x/find-loads/single?originCity=A"),
            Tab("https://x/find-loads/single?originCity=B")]

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), tabs)

    monkeypatch.setattr("navisphere.runner.open_session", fake_session)
    monkeypatch.setattr("navisphere.runner.ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(
        "navisphere.runner.fetch_loads",
        lambda page, _c, _s, **_k: [Load(load_id="567712525")],
    )

    result = poll_once(config, _search(lanes=2), RecordingNotifier())

    assert result.total == 2
    assert result.new == 1, "один и тот же номер груза — одно уведомление"


def lane_with_url(name, city, state):
    from navisphere.search_config import Lane

    return Lane(
        name=name,
        url=f"https://x/find-loads/single?originCity={city}&originStateProvinceCode={state}",
    )


def search_with_lanes(*lanes):
    from navisphere.search_config import ApiSettings, DomSettings, SearchConfig

    return SearchConfig(
        mode="dom",
        find_loads_url="https://x/find-loads",
        lanes=tuple(lanes),
        api=ApiSettings(),
        dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
    )


def test_tabs_outside_the_configured_lanes_are_ignored(config, monkeypatch):
    """Случайный поиск, открытый в том же браузере, в чат попадать не должен."""
    from contextlib import contextmanager

    class Tab:
        def __init__(self, url):
            self.url = url

        def goto(self, url, **_kwargs):
            self.url = url

    tabs = [
        Tab("https://x/find-loads/single?originCity=Dallas&originStateProvinceCode=TX"),
        Tab("https://x/find-loads/single?originCity=Miami&originStateProvinceCode=FL"),
    ]

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), tabs)

    read = []

    def fake_fetch(page, _c, _s, *, navigate=True, lane=None, kinds=None, needs_detail=None):
        read.append(page.url)
        return [Load(load_id=lane.name)]

    monkeypatch.setattr("navisphere.runner.open_session", fake_session)
    monkeypatch.setattr("navisphere.runner.ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr("navisphere.runner.ensure_lane_tabs",
                        lambda _ctx, pages, _lanes, _timeout, _keys=None, _port=0, **_kw: pages)
    monkeypatch.setattr("navisphere.runner.fetch_loads", fake_fetch)

    search = search_with_lanes(lane_with_url("Dallas", "Dallas", "TX"))
    result = poll_once(config, search, RecordingNotifier())

    assert len(read) == 1
    assert "Dallas" in read[0]
    assert result.total == 1


def test_all_tabs_are_read_when_lanes_have_no_urls(config, monkeypatch):
    """Старый сценарий «читаю то, что открыто» должен продолжать работать."""
    from contextlib import contextmanager
    from navisphere.search_config import Lane

    class Tab:
        def __init__(self, url):
            self.url = url

        def goto(self, url, **_kwargs):
            self.url = url

    tabs = [Tab("https://x/find-loads/single?originCity=Dallas"),
            Tab("https://x/find-loads/single?originCity=Miami")]

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), tabs)

    monkeypatch.setattr("navisphere.runner.open_session", fake_session)
    monkeypatch.setattr("navisphere.runner.ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr("navisphere.runner.ensure_lane_tabs",
                        lambda _ctx, pages, _lanes, _timeout, _keys=None, _port=0, **_kw: pages)
    monkeypatch.setattr("navisphere.runner.fetch_loads",
                        lambda page, _c, _s, **_k: [Load(load_id=page.url[-6:])])

    search = search_with_lanes(Lane(name="первый"), Lane(name="второй"))

    assert poll_once(config, search, RecordingNotifier()).total == 2


def test_loads_are_stamped_with_their_source(config, monkeypatch):
    """В сообщении должно быть видно, с какого сайта груз, а ключи не должны пересекаться."""
    from contextlib import contextmanager

    from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig, Sites

    def source(slug, name, url_match):
        return SearchConfig(
            mode="dom", find_loads_url=f"https://{url_match}/search",
            lanes=(Lane(name="Лейн", url=f"https://{url_match}/search?originCity=Dallas"),),
            api=ApiSettings(),
            dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
            name=name, slug=slug, url_match=url_match,
        )

    sites = Sites(sources=(source("ch", "C.H. Robinson", "chr.test"),
                           source("uber", "Uber Freight", "uber.test")))

    class Tab:
        def __init__(self, url):
            self.url = url

        def goto(self, url, **_kwargs):
            self.url = url

    tabs = [Tab("https://chr.test/search?originCity=Dallas"),
            Tab("https://uber.test/search?originCity=Dallas")]

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), tabs)

    monkeypatch.setattr("navisphere.runner.open_session", fake_session)
    monkeypatch.setattr("navisphere.runner.ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr("navisphere.runner.ensure_lane_tabs",
                        lambda _ctx, pages, _lanes, _timeout, _keys=None, _port=0, **_kw: pages)
    # Одинаковый номер груза на обоих сайтах — грузы всё равно разные.
    monkeypatch.setattr("navisphere.runner.fetch_loads",
                        lambda page, _c, _s, **_k: [Load(load_id="100")])

    # Стор не должен быть пустым, иначе цикл только «засеет» базовый уровень.
    config.seen_store_path.write_text('{"entries": {"старый": 1}}', encoding="utf-8")

    notifier = RecordingNotifier()
    result = poll_once(config, sites, notifier)

    assert result.total == 2
    assert result.new == 2, "одинаковые номера с разных сайтов не должны схлопываться"
    assert any("C.H. Robinson" in message for message in notifier.messages)
    assert any("Uber Freight" in message for message in notifier.messages)


def test_mode_switch_does_not_touch_sites_without_kinds(config, monkeypatch):
    """У Uber нет «Online only» — режим Contact CHR не должен его отсекать."""
    from contextlib import contextmanager

    from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig, Sites

    uber = SearchConfig(
        mode="dom", find_loads_url="https://uber.test/search",
        lanes=(Lane(name="Лейн", url="https://uber.test/search?originCity=Dallas"),),
        api=ApiSettings(), dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
        name="Uber Freight", slug="uber", url_match="uber.test", use_kinds=False,
    )

    class Tab:
        url = "https://uber.test/search?originCity=Dallas"

        def goto(self, url, **_kwargs):
            self.url = url

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [Tab()])

    seen = {}

    def fake_fetch(_page, _c, _s, *, navigate=True, lane=None, kinds=None, needs_detail=None):
        seen["kinds"] = kinds
        return [Load(load_id="1")]

    monkeypatch.setattr("navisphere.runner.open_session", fake_session)
    monkeypatch.setattr("navisphere.runner.ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr("navisphere.runner.ensure_lane_tabs",
                        lambda _ctx, pages, _lanes, _timeout, _keys=None, _port=0, **_kw: pages)
    monkeypatch.setattr("navisphere.runner.fetch_loads", fake_fetch)

    # Стор не должен быть пустым, иначе цикл только «засеет» базовый уровень.
    config.seen_store_path.write_text('{"entries": {"старый": 1}}', encoding="utf-8")

    poll_once(config, Sites(sources=(uber,)), RecordingNotifier(),
              kinds=frozenset({"contact"}))

    assert seen["kinds"] is None, "фильтр типов к Uber не применяется"


def test_seed_records_everything_without_sending(config, fake_browser):
    """Так подключают новый сайт: его выдача запоминается, но в чат не летит."""
    fake_browser["loads"] = [Load(load_id="1"), Load(load_id="2")]
    config.seen_store_path.write_text('{"entries": {"старый": 1}}', encoding="utf-8")
    notifier = RecordingNotifier()

    result = poll_once(config, _search(), notifier, seed=True)

    assert result.new == 2
    assert result.sent == 0
    assert notifier.messages == []

    # Следующий обычный цикл уже ничего не шлёт: всё записано.
    assert poll_once(config, _search(), notifier).new == 0


def test_tab_is_navigated_to_the_configured_lane_url(config, monkeypatch):
    """Во вкладке могли остаться старые фильтры — адрес берём из конфига."""
    from contextlib import contextmanager

    from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig

    lane_url = "https://x/find-loads?originCity=Dallas&weightMax=30000&mode=V"
    source = SearchConfig(
        mode="dom", find_loads_url="https://x/find-loads",
        lanes=(Lane(name="Dallas", url=lane_url),),
        api=ApiSettings(), dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
        name="Сайт", slug="s", url_match="x",
    )

    visited = []

    class Tab:
        # Во вкладке старый фильтр: вес другой
        url = "https://x/find-loads?originCity=Dallas&weightMax=45000"

        def goto(self, url, **_kwargs):
            visited.append(url)

        def reload(self, **_kwargs):
            visited.append("reload")

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [Tab()])

    monkeypatch.setattr("navisphere.runner.open_session", fake_session)
    monkeypatch.setattr("navisphere.runner.ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr("navisphere.runner.ensure_lane_tabs",
                        lambda _ctx, pages, _lanes, _timeout, _keys=None, _port=0, **_kw: pages)
    monkeypatch.setattr("navisphere.runner.fetch_loads", lambda *_a, **_k: [])

    from navisphere.search_config import Sites
    poll_once(config, Sites(sources=(source,)), RecordingNotifier())

    assert visited == [lane_url], "должен открыться адрес лейна, а не reload вкладки"


def test_missing_plain_tabs_are_opened(config, monkeypatch):
    """Вкладки Emerge/Arrive пропали — бот должен их открыть, а не молчать."""
    from navisphere import runner as runner_module
    from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig

    source = SearchConfig(
        mode="dom", find_loads_url="https://site.test/board",
        lanes=(Lane(name="Первое"), Lane(name="Второе")),
        api=ApiSettings(), dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
        name="Сайт", slug="s", url_match="site.test",
    )
    opened = []
    monkeypatch.setattr(runner_module, "open_tab",
                        lambda port, url: opened.append(url) or True)

    class Tab:
        url = "https://site.test/board"

    result = runner_module._open_missing_plain_tabs(config, object(), [Tab()], source)

    assert opened == ["https://site.test/board"], "не хватало одной вкладки"
    assert len(result) == 1, "прочитаем их со следующего цикла"


def test_enough_plain_tabs_are_left_alone(config, monkeypatch):
    from navisphere import runner as runner_module
    from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig

    source = SearchConfig(
        mode="dom", find_loads_url="https://site.test/board",
        lanes=(Lane(name="Первое"), Lane(name="Второе")),
        api=ApiSettings(), dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
        name="Сайт", slug="s", url_match="site.test",
    )
    monkeypatch.setattr(runner_module, "open_tab",
                        lambda *_a: pytest.fail("вкладок хватает, открывать нечего"))

    class Tab:
        url = "https://site.test/board"

    runner_module._open_missing_plain_tabs(config, object(), [Tab(), Tab()], source)

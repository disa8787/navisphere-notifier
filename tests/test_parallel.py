"""Биржи, читаемые запросом, опрашиваются одновременно — цикл короче, грузы приходят раньше."""

import threading
import time
from contextlib import contextmanager

import pytest

from navisphere import runner
from navisphere.config import Config
from navisphere.errors import SessionExpired
from navisphere.loads import Load
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig, Sites)


def board(slug, kind):
    return SearchConfig(mode="graphql", find_loads_url=f"https://{slug}.test/find",
                        lanes=(Lane(name=f"{slug} лейн"),), api=ApiSettings(), dom=DomSettings(),
                        graphql=GraphQLSettings(url=f"https://{slug}.test/api", kind=kind),
                        name=slug.upper(), slug=slug, url_match=f"{slug}.test")


@pytest.fixture
def config(tmp_path, telegram_env):
    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    return config


@pytest.fixture
def browser(monkeypatch):
    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda _ctx, source: {"who": source.slug})
    monkeypatch.setattr(runner, "_keep_tabs_for", lambda *_a: None)


def test_boards_are_read_at_the_same_time(config, browser, monkeypatch):
    threads = set()

    def work(source, headers, _needs, **_kwargs):
        def run():
            threads.add(threading.current_thread().name)
            time.sleep(0.5)
            return [Load(load_id=f"{source.slug}-1", lane=source.lanes[0].name)]
        return run

    monkeypatch.setattr(runner, "_api_work", work)
    sites = Sites(sources=(board("ch", "ch"), board("emerge", "emerge"),
                           board("arrive", "arrive")))

    started = time.monotonic()
    result = runner.poll_once(config, sites, object(), dry_run=True)
    took = time.monotonic() - started

    assert result.total == 3
    assert took < 1.2, f"три биржи по 0.5 с должны идти одновременно, а заняли {took:.1f} с"
    assert len(threads) == 3


def test_the_order_of_boards_is_kept(config, browser, monkeypatch):
    def work(source, _headers, _needs, **_kwargs):
        delay = {"ch": 0.3, "emerge": 0.0}[source.slug]
        return lambda: time.sleep(delay) or [Load(load_id=source.slug)]

    seen = []
    monkeypatch.setattr(runner, "_api_work", work)
    monkeypatch.setattr(runner, "select_new",
                        lambda loads, _store: seen.extend(load.load_id for load in loads) or [])

    runner.poll_once(config, Sites(sources=(board("ch", "ch"), board("emerge", "emerge"))),
                     object(), dry_run=True)

    assert seen == ["ch", "emerge"]


def test_a_stale_login_is_refreshed_and_read_again(config, browser, monkeypatch):
    tries = []
    forgotten = []

    def work(source, headers, _needs, **_kwargs):
        def run():
            tries.append(dict(headers))
            if len(tries) == 1:
                raise SessionExpired("401")
            return [Load(load_id="7")]
        return run

    monkeypatch.setattr(runner, "_api_work", work)
    monkeypatch.setattr(runner, "login_expired", lambda slug: forgotten.append(slug))

    result = runner.poll_once(config, Sites(sources=(board("ch", "ch"),)), object(),
                              dry_run=True)

    assert result.total == 1 and result.failed == ()
    assert forgotten == ["ch"] and len(tries) == 2


def test_one_broken_board_does_not_stop_the_others(config, browser, monkeypatch):
    def work(source, _headers, _needs, **_kwargs):
        def run():
            if source.slug == "emerge":
                raise RuntimeError("Emerge 500")
            return [Load(load_id=source.slug)]
        return run

    monkeypatch.setattr(runner, "_api_work", work)

    result = runner.poll_once(config, Sites(sources=(board("ch", "ch"), board("emerge", "emerge"))),
                              object(), dry_run=True)

    assert result.total == 1 and result.failed == ("EMERGE",)


def test_uber_does_not_hold_up_the_other_boards(config, browser, monkeypatch):
    """Uber читается в основном потоке — остальные биржи к этому времени уже в пути."""
    order = []

    def work(source, _headers, _needs, **_kwargs):
        def run():
            order.append(("начал", source.slug))
            time.sleep(0.3)
            return [Load(load_id=source.slug)]
        return run

    def uber(*_args, **_kwargs):
        time.sleep(0.2)
        order.append(("uber", "прочитан"))
        return [Load(load_id="u")]

    monkeypatch.setattr(runner, "_api_work", work)
    monkeypatch.setattr(runner, "_read_source", uber)
    sites = Sites(sources=(board("ch", "ch"), board("uber", "uber"), board("arrive", "arrive")))

    runner.poll_once(config, sites, object(), dry_run=True)

    assert order.index(("начал", "arrive")) < order.index(("uber", "прочитан"))


def test_lanes_of_one_board_go_at_the_same_time(config, browser, monkeypatch):
    seen = []

    def work(source, _headers, _needs, **_kwargs):
        def run():
            seen.append(source.lanes[0].name)
            time.sleep(0.4)
            return [Load(load_id=source.lanes[0].name, lane=source.lanes[0].name)]
        return run

    monkeypatch.setattr(runner, "_api_work", work)
    many = SearchConfig(mode="graphql", find_loads_url="https://arrive.test/find",
                        lanes=tuple(Lane(name=f"лейн {i}") for i in range(4)),
                        api=ApiSettings(), dom=DomSettings(),
                        graphql=GraphQLSettings(url="https://arrive.test/api"),
                        name="ARRIVE", slug="arrive", url_match="arrive.test")

    started = time.monotonic()
    result = runner.poll_once(config, Sites(sources=(many,)), object(), dry_run=True)

    assert result.total == 4
    assert time.monotonic() - started < 1.2, "четыре направления по 0.4 с — одновременно"

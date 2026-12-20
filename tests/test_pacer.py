"""Опрос без пауз — но биржа, ответившая 429, отдыхает, а остальные читаются дальше."""

from contextlib import contextmanager

import pytest

from navisphere import runner
from navisphere.config import Config
from navisphere.errors import RateLimited
from navisphere.graphql import post_json
from navisphere.loads import Load
from navisphere.pacer import FIRST_PAUSE_SECONDS, MAX_PAUSE_SECONDS, PACER, BoardPacer
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig, Sites)


def board(slug, kind):
    return SearchConfig(mode="graphql", find_loads_url=f"https://{slug}.test/find",
                        lanes=(Lane(name=f"{slug} лейн"),), api=ApiSettings(), dom=DomSettings(),
                        graphql=GraphQLSettings(url=f"https://{slug}.test/api", kind=kind),
                        name=slug.upper(), slug=slug, url_match=f"{slug}.test")


@pytest.fixture(autouse=True)
def fresh_pacer():
    PACER.clear()
    yield
    PACER.clear()


@pytest.fixture
def config(tmp_path, telegram_env):
    return Config.load(tmp_path)


@pytest.fixture
def browser(monkeypatch):
    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda _ctx, source: {"who": source.slug})
    monkeypatch.setattr(runner, "_keep_tabs_for", lambda *_a: None)


# ------------------------------------------------------------------ сама пауза

def test_the_pause_grows_with_each_429_and_has_a_ceiling():
    pacer = BoardPacer()
    pauses = [pacer.slowed("ch", now=0) for _ in range(8)]

    assert pauses[0] == FIRST_PAUSE_SECONDS
    assert pauses[1] == 2 * FIRST_PAUSE_SECONDS
    assert max(pauses) == MAX_PAUSE_SECONDS


def test_a_good_read_starts_the_count_over():
    pacer = BoardPacer()
    pacer.slowed("ch", now=0)
    pacer.slowed("ch", now=0)
    pacer.fine("ch")

    assert pacer.resting("ch", now=0) == 0
    assert pacer.slowed("ch", now=0) == FIRST_PAUSE_SECONDS


def test_only_the_board_that_asked_rests():
    pacer = BoardPacer()
    pacer.slowed("ch", now=100)

    assert pacer.resting("ch", now=110) == 50
    assert pacer.resting("emerge", now=110) == 0
    assert pacer.resting("ch", now=200) == 0


# ------------------------------------------------------------------ откуда берётся 429

def test_http_429_is_its_own_error():
    import io
    import urllib.error

    def opener(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 429, "Too Many", {}, io.BytesIO(b""))

    with pytest.raises(RateLimited, match="реже"):
        post_json("https://ch.test/api", {}, {}, name="search", opener=opener)


# ------------------------------------------------------------------ в цикле

def test_a_board_that_said_429_rests_while_the_others_are_read(config, browser, monkeypatch):
    calls = []

    def work(source, _headers, _needs, **_kwargs):
        def run():
            calls.append(source.slug)
            if source.slug == "ch":
                raise RateLimited("search: сайт просит реже (HTTP 429)")
            return [Load(load_id=f"{source.slug}-1", lane=source.lanes[0].name)]
        return run

    monkeypatch.setattr(runner, "_api_work", work)
    sites = Sites(sources=(board("ch", "ch"), board("emerge", "emerge")))

    first = runner.poll_once(config, sites, object(), dry_run=True)
    second = runner.poll_once(config, sites, object(), dry_run=True)

    assert first.failed == ("CH",) and "отдохнуть 60 с" in first.reasons["CH"]
    assert calls == ["ch", "emerge", "emerge"], "во втором цикле CH не трогали"
    assert second.failed == ("CH",) and "пауза ещё" in second.reasons["CH"]
    assert second.total == 1, "Emerge читается как обычно"


@pytest.mark.parametrize("code", [502, 503, 504])
def test_an_overloaded_gateway_is_treated_like_429(code):
    import io
    import urllib.error

    def opener(request, timeout):
        raise urllib.error.HTTPError(request.full_url, code, "Busy", {}, io.BytesIO(b"<html>"))

    with pytest.raises(RateLimited, match="перегружен"):
        post_json("https://echo.test/api", {}, {}, name="echo search", opener=opener)


def slow_board(every):
    from dataclasses import replace

    return replace(board("echo", "echo"), min_interval_seconds=every)


def test_a_board_with_its_own_interval_is_read_less_often(config, browser, monkeypatch):
    import navisphere.pacer as pacer

    clock = [1000.0]
    monkeypatch.setattr(pacer.time, "time", lambda: clock[0])
    calls = []

    def work(source, _headers, _needs, **_kwargs):
        def run():
            calls.append(source.slug)
            return [Load(load_id=f"{source.slug}-{len(calls)}", lane=source.lanes[0].name)]
        return run

    monkeypatch.setattr(runner, "_api_work", work)
    sites = Sites(sources=(board("ch", "ch"), slow_board(30)))

    first = runner.poll_once(config, sites, object(), dry_run=True)
    clock[0] += 10
    second = runner.poll_once(config, sites, object(), dry_run=True)
    clock[0] += 25
    runner.poll_once(config, sites, object(), dry_run=True)

    assert calls == ["ch", "echo", "ch", "ch", "echo"]
    assert second.failed == (), "своя пауза биржи — не сбой"
    assert second.by_source["ECHO"] == first.by_source["ECHO"] == 1, "не «ноль грузов»"


def test_one_overloaded_direction_pauses_the_board_but_keeps_its_loads(config, browser,
                                                                       monkeypatch):
    from dataclasses import replace

    two_lanes = replace(board("echo", "echo"), lanes=(Lane(name="A"), Lane(name="B")))

    def work(source, _headers, _needs, **_kwargs):
        lane = source.lanes[0].name

        def run():
            if lane == "A":
                raise RateLimited("echo search: сайт перегружен (HTTP 503)")
            return [Load(load_id="b1", lane=lane)]
        return run

    monkeypatch.setattr(runner, "_api_work", work)

    result = runner.poll_once(config, Sites(sources=(two_lanes,)), object(), dry_run=True)

    assert result.total == 1 and result.failed == ()
    assert PACER.resting("echo") > 0


# ------------------------------------------------- темп чтения: безопасный и обучаемый

def test_a_board_reads_at_its_safe_pace_by_default():
    assert BoardPacer().pace("ch", floor=3) == 3
    assert BoardPacer().pace("uber", floor=0) == 0


def test_asked_to_slow_down_the_pace_doubles_and_stays():
    """CH ответил 429 при чтении раз в секунду — читать его снова так же часто нельзя."""
    pacer = BoardPacer()
    pacer.pace("ch", floor=3, now=0)

    pacer.slowed("ch", now=0)
    assert pacer.pace("ch", floor=3, now=1) == 6
    pacer.fine("ch", now=100)
    assert pacer.pace("ch", floor=3, now=100) == 6, "удачное чтение темп не сбрасывает"

    for moment in range(200, 1200, 100):
        pacer.slowed("ch", now=moment)
    assert pacer.pace("ch", floor=3, now=1200) == 30, "не реже раза в 30 с"


def test_a_free_board_slows_from_two_seconds():
    pacer = BoardPacer()
    pacer.pace("uber", floor=0, now=0)

    pacer.slowed("uber", now=0)

    assert pacer.pace("uber", floor=0, now=1) == 2


def test_after_half_an_hour_without_refusals_the_pace_recovers():
    pacer = BoardPacer()
    pacer.pace("ch", floor=3, now=0)
    pacer.slowed("ch", now=0)
    pacer.slowed("ch", now=10)              # 12 с
    assert pacer.pace("ch", floor=3, now=11) == 12

    assert pacer.pace("ch", floor=3, now=10 + 30 * 60) == 6
    assert pacer.pace("ch", floor=3, now=10 + 60 * 60) == 3
    assert pacer.pace("ch", floor=3, now=10 + 600 * 60) == 3, "не быстрее безопасного"


def test_the_cycle_keeps_a_background_board_to_its_pace(tmp_path, telegram_env, monkeypatch):
    """Цикл идёт раз в ~1,5 с, но фоновую биржу он не перезапускает чаще её темпа."""
    monkeypatch.setattr(runner, "BOARD_GAP_SECONDS", 3.0)
    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    reads = []

    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    def work(source, _headers, _needs, **_kwargs):
        return lambda: reads.append(source.slug) or []

    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {"authorization": "t"})
    monkeypatch.setattr(runner, "side_headers", lambda *_a: {})
    monkeypatch.setattr(runner, "_api_work", work)
    sites = Sites(sources=(board("ch", "ch"),))

    runner.poll_once(config, sites, object())
    result = runner.poll_once(config, sites, object())

    assert reads == ["ch"], "второй цикл через долю секунды CH не трогает"
    assert "CH" in result.idle and not result.failed, "это не сбой: биржа ждёт своего темпа"


def test_a_rest_shows_at_least_a_second():
    """«пауза ещё 0 с» в чате выглядела бессмыслицей: остаток округляется вверх."""
    pacer = BoardPacer()
    pacer.slowed("ch", now=0)

    assert 0 < pacer.resting("ch", now=FIRST_PAUSE_SECONDS - 0.4) < 1

"""Источник перестал отдавать грузы — об этом надо сказать.

Ноль грузов сам по себе бывает: ночью у C.H. Robinson может не быть ни одного
«Contact CHR». А вот ноль, который держится долго, почти всегда значит, что
сломалось: разлогин, изменилась разметка или фильтры слетели.
"""

import pytest

from navisphere.emptiness import EmptyWatch


def watch(**kwargs):
    kwargs.setdefault("quiet_minutes", 15)
    return EmptyWatch(**kwargs)


def test_a_single_empty_poll_is_normal():
    seen = watch()

    assert seen.update({"ch": 0, "uber": 3}, now=0.0) == ()


def test_a_long_silence_is_reported():
    seen = watch()

    seen.update({"ch": 0}, now=0.0)
    silent = seen.update({"ch": 0}, now=16 * 60)

    assert silent == ("ch",)


def test_the_countdown_starts_at_the_first_empty_poll():
    seen = watch()

    seen.update({"ch": 5}, now=0.0)          # грузы есть — счёт не идёт
    seen.update({"ch": 0}, now=10 * 60)      # вот отсюда считаем
    assert seen.update({"ch": 0}, now=20 * 60) == ()
    assert seen.update({"ch": 0}, now=26 * 60) == ("ch",)


def test_one_load_resets_the_countdown():
    seen = watch()

    seen.update({"ch": 0}, now=0.0)
    seen.update({"ch": 1}, now=10 * 60)
    assert seen.update({"ch": 0}, now=20 * 60) == ()


def test_each_source_is_counted_apart():
    seen = watch()

    seen.update({"ch": 0, "uber": 7}, now=0.0)
    assert seen.update({"ch": 0, "uber": 7}, now=16 * 60) == ("ch",)


def test_several_silent_sources_come_together():
    seen = watch()

    seen.update({"ch": 0, "uber": 0}, now=0.0)
    assert sorted(seen.update({"ch": 0, "uber": 0}, now=16 * 60)) == ["ch", "uber"]


def test_the_same_silence_is_reported_once():
    seen = watch()

    seen.update({"ch": 0}, now=0.0)
    assert seen.update({"ch": 0}, now=16 * 60) == ("ch",)
    assert seen.update({"ch": 0}, now=20 * 60) == (), "повторно о том же не пишем"


def test_loads_after_silence_make_it_news_again():
    """Источник ожил и снова замолчал — это снова повод сказать."""
    seen = watch()

    seen.update({"ch": 0}, now=0.0)
    seen.update({"ch": 0}, now=16 * 60)
    seen.update({"ch": 4}, now=20 * 60)
    seen.update({"ch": 0}, now=25 * 60)

    assert seen.update({"ch": 0}, now=45 * 60) == ("ch",)


def test_a_source_that_failed_is_not_counted_as_silent():
    """Про упавший сайт бот и так пишет отдельно — незачем дублировать."""
    seen = watch()

    seen.update({"ch": 0}, now=0.0, failed=("ch",))
    assert seen.update({"ch": 0}, now=16 * 60, failed=("ch",)) == ()


@pytest.mark.parametrize("minutes", [0, -5])
def test_switching_the_watch_off(minutes):
    seen = watch(quiet_minutes=minutes)

    seen.update({"ch": 0}, now=0.0)

    assert seen.update({"ch": 0}, now=10 * 60 * 60) == ()


def test_the_message_explains_what_to_check():
    from navisphere.emptiness import silence_message

    text = silence_message(("C.H. Robinson",), 15)

    assert "C.H. Robinson" in text
    assert "15" in text
    assert "0 груз" in text


# ------------------------------------------------- счёт грузов по источникам

def test_poll_counts_loads_per_source(tmp_path, telegram_env, monkeypatch):
    from contextlib import contextmanager

    from navisphere import runner
    from navisphere.config import Config
    from navisphere.loads import Load
    from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig, Sites

    def source(slug, name):
        return SearchConfig(
            mode="dom", find_loads_url=f"https://{slug}.test/board",
            lanes=(Lane(name="Лейн", url=f"https://{slug}.test/board?originCity=Dallas"),),
            api=ApiSettings(), dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
            name=name, slug=slug, url_match=f"{slug}.test",
        )

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [])

    def fake_read(_config, _context, _pages, search, *_args, **_kwargs):
        return [Load(load_id="1")] if search.slug == "uber" else []

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "ensure_lane_tabs", lambda _c, pages, *_a, **_k: pages)
    monkeypatch.setattr(runner, "_open_missing_plain_tabs", lambda *_a, **_k: [])
    monkeypatch.setattr(runner, "read_open_tabs", fake_read)

    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    sites = Sites(sources=(source("ch", "C.H. Robinson"), source("uber", "Uber Freight")))

    result = runner.poll_once(config, sites, object(), dry_run=True)

    assert result.by_source == {"C.H. Robinson": 0, "Uber Freight": 1}

"""Общие правила бота поверх любых бирж: вес, ставка за милю."""

import pytest

from navisphere.loads import Load
from navisphere.rules import Rules, dollars, pounds, rate_per_mile


@pytest.mark.parametrize("text, expected", [
    ("44,000", 44000), ("25,200", 25200), ("13K", 13000), ("3K", 3000),
    ("2.5K", 2500), ("1200", 1200), ("", None), ("—", None), ("lots", None),
])
def test_weight_is_read_from_any_board(text, expected):
    assert pounds(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("$2,450", 2450.0), ("лучшая ставка $1,112", 1112.0), ("Contact Rep", None),
    ("", None), ("$3,000.50", 3000.5),
])
def test_money_is_read(text, expected):
    assert dollars(text) == expected


def test_rate_per_mile():
    assert rate_per_mile(Load(rate="$2,450", miles="1,167")) == pytest.approx(2.10, abs=0.01)


def test_rate_per_mile_needs_both_numbers():
    assert rate_per_mile(Load(rate="Contact Rep", miles="1,167")) is None
    assert rate_per_mile(Load(rate="$2,450", miles="")) is None


# ----------------------------------------------------------------- правила

def test_too_heavy_loads_are_dropped():
    rules = Rules(max_weight=30000)

    assert rules.keep(Load(weight="25,200")) is True
    assert rules.keep(Load(weight="44,000")) is False


def test_unknown_weight_is_kept():
    """Не знаем вес — не отсекаем: лучше прислать, чем молча потерять груз."""
    assert Rules(max_weight=30000).keep(Load(weight="")) is True


def test_cheap_loads_are_dropped_only_when_the_rate_is_known():
    rules = Rules(min_rate_per_mile=2.0)

    assert rules.keep(Load(rate="$1,000", miles="1,000")) is False
    assert rules.keep(Load(rate="$2,500", miles="1,000")) is True
    assert rules.keep(Load(rate="Contact Rep", miles="1,000")) is True, "ставки нет — оставляем"


def test_no_rules_keep_everything():
    assert Rules().keep(Load(weight="99,999", rate="$1", miles="1,000")) is True


def test_filtering_a_list_reports_what_was_dropped(caplog):
    rules = Rules(max_weight=30000)
    loads = [Load(load_id="1", weight="10,000"), Load(load_id="2", weight="44,000")]

    with caplog.at_level("DEBUG"):        # строка в журнал — отладочная: фоновые биржи читаются раз в секунду
        kept = rules.apply(loads)

    assert [load.load_id for load in kept] == ["1"]
    assert any("30" in record.getMessage() for record in caplog.records)


def test_rules_come_from_the_config():
    rules = Rules.parse({"max_weight": 30000, "min_rate_per_mile": 1.8})

    assert rules.max_weight == 30000 and rules.min_rate_per_mile == 1.8


@pytest.mark.parametrize("raw", [{"max_weight": -1}, {"min_rate_per_mile": "много"}])
def test_bad_rules_are_refused(raw):
    from navisphere.errors import ConfigError

    with pytest.raises(ConfigError):
        Rules.parse(raw)


# --------------------------------------------- правила внутри цикла опроса

def test_the_cycle_applies_the_rules(tmp_path, telegram_env, monkeypatch):
    from contextlib import contextmanager

    from navisphere import runner
    from navisphere.config import Config
    from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig, Sites

    source = SearchConfig(
        mode="dom", find_loads_url="https://x.test/b",
        lanes=(Lane(name="Л", url="https://x.test/b?originCity=D"),), api=ApiSettings(),
        dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
        name="Икс", slug="x", url_match="x.test")

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [])

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "ensure_lane_tabs", lambda _c, pages, *_a, **_k: pages)
    monkeypatch.setattr(runner, "_open_missing_plain_tabs", lambda *_a, **_k: [])
    monkeypatch.setattr(runner, "read_open_tabs", lambda *_a, **_k: [
        Load(load_id="1", weight="12,000"), Load(load_id="2", weight="44,000")])

    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    sites = Sites(sources=(source,), rules=Rules(max_weight=30000))

    result = runner.poll_once(config, sites, object(), dry_run=True)

    assert result.total == 1, "тяжёлый груз не должен дойти до чата"


def test_rules_are_read_from_search_json(tmp_path):
    import json

    from navisphere.search_config import Sites

    path = tmp_path / "search.json"
    path.write_text(json.dumps({
        "filters": {"max_weight": 30000},
        "sources": [{"name": "Икс", "slug": "x", "mode": "dom",
                     "find_loads_url": "https://x.test/b",
                     "dom": {"row_selector": "tr", "field_selectors": {"a": ".a"}},
                     "lanes": [{"name": "Л", "url": "https://x.test/b?originCity=D"}]}],
    }), encoding="utf-8")

    assert Sites.load(path).rules.max_weight == 30000


# ------------------------------------------------ подсыл и выгодные грузы

def test_rate_per_mile_with_the_empty_run():
    """Ставка, поделённая на все мили, включая порожний подсыл к погрузке."""
    from navisphere.rules import rate_with_deadhead

    load = Load(rate="$2,000", miles="800", origin="Joliet, IL (200 mi)")

    assert rate_with_deadhead(load) == pytest.approx(2.0)


def test_without_a_deadhead_there_is_nothing_to_add():
    from navisphere.rules import rate_with_deadhead

    assert rate_with_deadhead(Load(rate="$2,000", miles="800", origin="Joliet, IL")) is None
    assert rate_with_deadhead(Load(rate="$2,000", miles="800",
                                   origin="Joliet, IL (0 mi)")) is None


def test_well_paid_loads_are_marked_hot():
    rules = Rules.parse({"hot_rate_per_mile": 2.5})
    loads = [Load(load_id="1", rate="$3,000", miles="1,000"),
             Load(load_id="2", rate="$2,000", miles="1,000"),
             Load(load_id="3", rate="", miles="1,000")]

    marked = rules.mark(loads)

    assert [load.hot for load in marked] == [True, False, False]
    assert [load.hot for load in loads] == [False, False, False], "исходные не меняются"


def test_without_a_hot_threshold_nothing_is_marked():
    assert Rules().mark([Load(load_id="1", rate="$9,000", miles="10")])[0].hot is False


def test_a_hot_mark_does_not_make_a_load_new():
    """Пометка — для показа; на память о показанных грузах она не влияет."""
    from dataclasses import replace

    load = Load(load_id="1", rate="$3,000", miles="1,000", source="ch")

    assert replace(load, hot=True).key == load.key
    assert replace(load, hot=True).fingerprint == load.fingerprint

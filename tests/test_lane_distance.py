"""Отбор по расстоянию до точки лейна.

Arrive ищет в радиусе вокруг города, поэтому в выдачу «Dallas → Mundelein»
попадают грузы в Мичиган и Индиану. Расстояние сайт пишет прямо в строке —
по нему и отсекаем.
"""

import json

import pytest

from navisphere.errors import ConfigError
from navisphere.fetcher import _keep_near_lane, lane_miles
from navisphere.loads import Load
from navisphere.search_config import Lane, SearchConfig


@pytest.mark.parametrize("text, expected", [
    ("Wheeling, IL (10mi) 17:00 CDT", 10),
    ("galesburg, MI ( 130 mi) 13:00 EDT", 130),
    ("Oklahoma City, OK (189mi)", 189),
    ("Laredo, TX (1,292 mi)", 1292),
    ("Dallas, TX", None),
    ("", None),
])
def test_lane_miles_reads_the_distance_from_the_cell(text, expected):
    assert lane_miles(text) == expected


def test_far_loads_are_dropped():
    lane = Lane(name="Dallas → Mundelein")
    near = Load(load_id="1", origin="Garland, TX (13mi)", destination="Beloit, WI (55mi)")
    far = Load(load_id="2", origin="Garland, TX (13mi)",
               destination="galesburg, MI (130 mi)")

    assert _keep_near_lane([near, far], 100, lane) == [near]


def test_the_pickup_side_counts_too():
    lane = Lane(name="Dallas → Mundelein")
    far = Load(load_id="2", origin="Oklahoma City, OK (189mi)",
               destination="Beloit, WI (55mi)")

    assert _keep_near_lane([far], 100, lane) == []


def test_loads_without_a_distance_are_kept():
    """Разметка могла поменяться — лучше прислать груз, чем молча всё отсечь."""
    lane = Lane(name="Dallas → Mundelein")
    plain = Load(load_id="3", origin="Garland, TX", destination="Beloit, WI")

    assert _keep_near_lane([plain], 50, lane) == [plain]


def test_zero_means_no_filter():
    lane = Lane(name="Dallas → Mundelein")
    far = Load(load_id="2", origin="Garland, TX (13mi)",
               destination="galesburg, MI (130 mi)")

    assert _keep_near_lane([far], 0, lane) == [far]


def test_the_limit_is_inclusive():
    lane = Lane(name="Dallas → Mundelein")
    edge = Load(load_id="4", origin="Garland, TX (13mi)",
                destination="Fond Du Lac, WI (105mi)")

    assert _keep_near_lane([edge], 105, lane) == [edge]


def _raw(**extra):
    base = {
        "mode": "dom",
        "find_loads_url": "https://carrier.arrivelogistics.com/find-loads",
        "lanes": [{"name": "Dallas → Mundelein"}],
        "dom": {"row_selector": "tr", "field_selectors": {"origin": ".o"}},
    }
    base.update(extra)
    return base


def test_config_reads_max_lane_miles(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps(_raw(max_lane_miles=250)), encoding="utf-8")

    assert SearchConfig.load(path).max_lane_miles == 250


def test_max_lane_miles_defaults_to_off(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps(_raw()), encoding="utf-8")

    assert SearchConfig.load(path).max_lane_miles == 0


def test_negative_max_lane_miles_is_rejected(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps(_raw(max_lane_miles=-5)), encoding="utf-8")

    with pytest.raises(ConfigError, match="max_lane_miles"):
        SearchConfig.load(path)


# ------------------------------------------- свой радиус для конца лейна

def test_lane_can_tighten_one_end():
    """У лейна «Dallas → Mundelein» техасский конец широкий, чикагский — узкий."""
    lane = Lane(name="Dallas → Mundelein", max_miles={"destination": 125})
    texas_far = Load(load_id="1", origin="Oklahoma City, OK (189mi)",
                     destination="Beloit, WI (55mi)")
    michigan = Load(load_id="2", origin="Garland, TX (13mi)",
                    destination="galesburg, MI (130 mi)")

    assert _keep_near_lane([texas_far, michigan], 250, lane) == [texas_far]


def test_lane_limit_falls_back_to_the_source_one():
    lane = Lane(name="Mundelein → Dallas", max_miles={"origin": 50})
    far_destination = Load(load_id="3", origin="Wheeling, IL (10mi)",
                           destination="San Antonio, TX (252mi)")

    assert _keep_near_lane([far_destination], 250, lane) == []


def test_lane_limit_zero_turns_the_end_off():
    lane = Lane(name="Mundelein → Dallas", max_miles={"destination": 0})
    far_destination = Load(load_id="4", origin="Wheeling, IL (10mi)",
                           destination="San Antonio, TX (252mi)")

    assert _keep_near_lane([far_destination], 250, lane) == [far_destination]


def test_config_reads_lane_max_miles(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps(_raw(lanes=[{"name": "Dallas → Mundelein",
                                            "max_miles": {"destination": 125}}])),
                    encoding="utf-8")

    assert SearchConfig.load(path).lanes[0].max_miles == {"destination": 125}


# ------------------------------- настройки лейна доезжают до чтения вкладки

def test_page_named_lane_keeps_its_limits(monkeypatch, tmp_path, telegram_env):
    """У Arrive имя берётся со страницы — но радиусы должны остаться из конфига."""
    from contextlib import contextmanager

    from navisphere import runner
    from navisphere.config import Config
    from navisphere.search_config import ApiSettings, DomSettings, Sites

    source = SearchConfig(
        mode="dom", find_loads_url="https://arrive.test/find-loads",
        lanes=(Lane(name="Dallas → Mundelein", max_miles={"destination": 125},
                    expect={"origin": "Dallas"}),),
        api=ApiSettings(), dom=DomSettings(row_selector="tr", field_selectors={"a": ".a"}),
        name="Arrive", slug="arrive", url_match="arrive.test", max_lane_miles=250,
        lane_name_selectors={"origin": "#o", "destination": "#d"},
    )

    class Tab:
        url = "https://arrive.test/find-loads"

    seen = {}

    def fake_fetch(_page, _context, _search, *, lane=None, **_kwargs):
        seen["name"] = lane.name
        seen["max_miles"] = dict(lane.max_miles)
        return []

    @contextmanager
    def fake_session(_config, **_kwargs):
        yield (object(), [Tab()])

    monkeypatch.setattr(runner, "open_session", fake_session)
    monkeypatch.setattr(runner, "ensure_session", lambda *_a, **_k: None)
    monkeypatch.setattr(runner, "ensure_lane_tabs", lambda _c, pages, *_a, **_k: pages)
    monkeypatch.setattr(runner, "fetch_loads", fake_fetch)
    monkeypatch.setattr(runner, "_lane_from_page",
                        lambda *_a, **_k: Lane(name="Dallas, TX 300 mi → Mundelein, IL 200 mi"))

    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    runner.poll_once(config, Sites(sources=(source,)), object(), dry_run=True)

    assert seen["name"] == "Dallas, TX 300 mi → Mundelein, IL 200 mi", "имя — со страницы"
    assert seen["max_miles"] == {"destination": 125}, "радиусы — из конфига"

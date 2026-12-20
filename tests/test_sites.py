"""Несколько источников грузов в одном конфиге: разбор, отбор вкладок, метки."""

import json

import pytest

from navisphere.errors import ConfigError
from navisphere.fetcher import lane_from_url, lane_signature
from navisphere.search_config import LaneKeys, SearchConfig, Sites, save_lanes

CH = {
    "name": "C.H. Robinson",
    "slug": "ch",
    "url_match": "navispherecarrier.com",
    "results_match": "find-loads",
    "use_kinds": True,
    "mode": "dom",
    "find_loads_url": "https://www.navispherecarrier.com/find-loads/single",
    "lanes": [{"name": "Dallas", "url": "https://www.navispherecarrier.com/find-loads/single?originCity=Dallas"}],
    "dom": {"row_selector": "tr", "field_selectors": {"load_id": ".id"}},
}
UBER = {
    "name": "Uber Freight",
    "slug": "uber",
    "url_match": "uber.com/freight",
    "results_match": "search-loads",
    "mode": "dom",
    "find_loads_url": "https://www.uber.com/freight/carriers/fleet/search-loads",
    "lanes": [{"name": "Dallas", "url": "https://www.uber.com/freight/carriers/fleet/search-loads?pickupCity=Dallas"}],
    "dom": {"row_selector": "div.load", "field_selectors": {"load_id": ".id"}},
}

UBER_KEYS = LaneKeys(
    origin=("pickupLocation", "pickupCity"),
    origin_extra=(),
    destination=("dropoffLocation", "dropoffCity"),
    destination_extra=(),
)


def write(tmp_path, payload):
    path = tmp_path / "search.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


# ----------------------------------------------------------------------- разбор

def test_two_sources_are_loaded(tmp_path):
    sites = Sites.load(write(tmp_path, {"sources": [CH, UBER]}))

    assert [source.slug for source in sites.sources] == ["ch", "uber"]
    assert sites.sources[0].use_kinds is True
    assert sites.sources[1].use_kinds is False, "Uber не делит грузы на типы"


def test_old_single_site_file_still_works(tmp_path):
    """Файл прежнего формата — это просто один источник."""
    sites = Sites.load(write(tmp_path, CH))

    assert len(sites.sources) == 1
    assert sites.sources[0].lanes[0].name == "Dallas"


def test_disabled_source_is_skipped(tmp_path):
    sites = Sites.load(write(tmp_path, {"sources": [CH, {**UBER, "enabled": False}]}))

    assert [source.slug for source in sites.sources] == ["ch"]


def test_disabled_source_is_not_validated(tmp_path):
    """Выключенный источник может быть ещё не заполнен — это не ошибка."""
    unfilled = {**UBER, "enabled": False, "dom": {"row_selector": "FILL_ME",
                                                  "field_selectors": {}}}

    sites = Sites.load(write(tmp_path, {"sources": [CH, unfilled]}))

    assert len(sites.sources) == 1


def test_enabled_but_unfilled_source_is_an_error(tmp_path):
    unfilled = {**UBER, "dom": {"row_selector": "FILL_ME", "field_selectors": {}}}

    with pytest.raises(ConfigError, match="row_selector"):
        Sites.load(write(tmp_path, {"sources": [CH, unfilled]}))


def test_all_sources_disabled_is_an_error(tmp_path):
    payload = {"sources": [{**CH, "enabled": False}, {**UBER, "enabled": False}]}

    with pytest.raises(ConfigError, match="все источники выключены"):
        Sites.load(write(tmp_path, payload))


def test_duplicate_slugs_are_rejected(tmp_path):
    """Код источника входит в ключ дедупликации — одинаковые склеили бы грузы."""
    with pytest.raises(ConfigError, match="повторяющийся slug"):
        Sites.load(write(tmp_path, {"sources": [CH, {**UBER, "slug": "ch"}]}))


def test_empty_sources_list_is_rejected(tmp_path):
    with pytest.raises(ConfigError, match="непустым списком"):
        Sites.load(write(tmp_path, {"sources": []}))


# ----------------------------------------------------------------------- лейны сайтов

def test_uber_lane_name_from_its_own_parameters():
    url = ("https://www.uber.com/freight/carriers/fleet/search-loads"
           "?pickupLocation=Laredo%2C%20TX%2C%20United%20States"
           "&dropoffLocation=Mundelein%2C%20IL%2C%20United%20States")

    assert lane_from_url(url, "запас", UBER_KEYS).name == "Laredo, TX → Mundelein, IL"


def test_country_is_dropped_from_the_lane_name():
    url = "https://x/?pickupLocation=TX%2C%20United%20States"

    assert lane_from_url(url, "запас", UBER_KEYS).name == "TX → куда угодно"


def test_ch_keeps_its_own_parameter_names():
    url = "https://x/?originCity=Dallas&originStateProvinceCode=TX"

    assert lane_from_url(url, "запас").name == "Dallas, TX → куда угодно"


def test_signatures_of_the_same_lane_match_across_extra_parameters():
    base = "https://x/?pickupCity=Dallas&dropoffCity=Mundelein"
    noisy = base + "&rateMax=2355&weightMax=30126&_csid=abc"

    assert lane_signature(base, UBER_KEYS) == lane_signature(noisy, UBER_KEYS)


# ----------------------------------------------------------------------- отбор вкладок

class FakePage:
    def __init__(self, url):
        self.url = url


def test_each_source_gets_only_its_own_tabs():
    from navisphere.runner import _pages_of_source

    sites = Sites(sources=(SearchConfig.parse(CH, None), SearchConfig.parse(UBER, None)))
    pages = [
        FakePage("https://www.navispherecarrier.com/find-loads/single?originCity=Dallas"),
        FakePage("https://www.uber.com/freight/carriers/fleet/search-loads?pickupCity=Dallas"),
        FakePage("https://mail.google.com/"),
    ]

    ch_pages = _pages_of_source(pages, sites.sources[0])
    uber_pages = _pages_of_source(pages, sites.sources[1])

    assert [page.url for page in ch_pages] == [pages[0].url]
    assert [page.url for page in uber_pages] == [pages[1].url]


def test_source_without_url_match_takes_everything():
    from navisphere.runner import _pages_of_source

    source = SearchConfig.parse({**CH, "url_match": "", "results_match": ""}, None)
    pages = [FakePage("https://a/"), FakePage("https://b/")]

    assert len(_pages_of_source(pages, source)) == 2


# ----------------------------------------------------------------------- запись лейнов

def test_save_lanes_updates_only_the_named_source(tmp_path):
    path = write(tmp_path, {"sources": [CH, UBER]})

    save_lanes(path, [{"name": "Новый", "url": "https://uber/x"}], "uber")

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["sources"][0]["lanes"][0]["name"] == "Dallas", "CH трогать не должны"
    assert saved["sources"][1]["lanes"][0]["name"] == "Новый"


def test_save_lanes_keeps_the_rest_of_the_source(tmp_path):
    path = write(tmp_path, {"sources": [CH, UBER]})

    save_lanes(path, [{"name": "Новый", "url": "https://uber/x"}], "uber")

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["sources"][1]["dom"]["row_selector"] == "div.load"
    assert saved["sources"][1]["url_match"] == "uber.com/freight"


def test_save_lanes_still_works_for_the_old_format(tmp_path):
    path = write(tmp_path, CH)

    save_lanes(path, [{"name": "Новый", "url": "https://ch/x"}])

    assert json.loads(path.read_text(encoding="utf-8"))["lanes"][0]["name"] == "Новый"

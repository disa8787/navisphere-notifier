"""Правка списка лейнов: добавить направление, убрать, включить сайт.

Файл поиска правится на месте, поэтому важны две вещи: не испортить его при
ошибке и не потерять чужие настройки, которых редактор не касается.
"""

import json

import pytest

from navisphere.errors import ConfigError
from navisphere.lane_editor import add_lane, remove_lane, set_source_enabled, site_of_url

CONFIG = {
    "sources": [
        {
            "name": "C.H. Robinson", "slug": "ch", "url_match": "navispherecarrier.com",
            "mode": "dom", "find_loads_url": "https://www.navispherecarrier.com/find-loads",
            "use_kinds": True,
            "dom": {"row_selector": "tr", "field_selectors": {"origin": ".o"}},
            "lanes": [{"name": "Mundelein → Dallas",
                       "url": "https://www.navispherecarrier.com/find-loads/single?originCity=Mundelein"}],
        },
        {
            "name": "Arrive Logistics", "slug": "arrive", "url_match": "arrivelogistics.com",
            "mode": "graphql", "find_loads_url": "https://carrier.arrivelogistics.com/find-loads",
            "graphql": {"url": "https://carrier.arrivelogistics.com/graphql"},
            "dom": {"row_selector": "tr", "field_selectors": {"origin": ".o"}},
            "lanes": [{"name": "Mundelein → Dallas", "saved_search": "MUN-DAL"}],
        },
    ]
}


@pytest.fixture
def path(tmp_path):
    file = tmp_path / "search.json"
    file.write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
    return file


def lanes_of(path, slug):
    data = json.loads(path.read_text(encoding="utf-8"))
    source = next(item for item in data["sources"] if item["slug"] == slug)
    return source["lanes"]


# --------------------------------------------------- какому сайту принадлежит

@pytest.mark.parametrize("url, slug", [
    ("https://www.navispherecarrier.com/find-loads/single?originCity=Dallas", "ch"),
    ("https://carrier.arrivelogistics.com/find-loads", "arrive"),
])
def test_site_is_recognised_by_the_address(path, url, slug):
    assert site_of_url(path, url) == slug


def test_an_unknown_address_is_rejected(path):
    with pytest.raises(ConfigError, match="не знаю такого сайта"):
        site_of_url(path, "https://example.com/loads")


# ------------------------------------------------------------- добавить лейн

def test_a_lane_is_added_by_its_link(path):
    added = add_lane(path, url="https://www.navispherecarrier.com/find-loads/single?originCity=Joliet",
                     name="Joliet → Dallas")

    assert added["slug"] == "ch"
    names = [lane["name"] for lane in lanes_of(path, "ch")]
    assert names == ["Mundelein → Dallas", "Joliet → Dallas"]


def test_a_lane_is_added_by_a_saved_search(path):
    added = add_lane(path, slug="arrive", saved_search="HOU-MUN", name="Houston → Mundelein")

    assert added["slug"] == "arrive"
    lanes = lanes_of(path, "arrive")
    assert lanes[-1]["saved_search"] == "HOU-MUN"
    assert lanes[-1]["name"] == "Houston → Mundelein"


def test_the_name_is_guessed_from_the_link(path):
    add_lane(path, url="https://www.navispherecarrier.com/find-loads/single"
                       "?originCity=Joliet&originStateProvinceCode=IL"
                       "&destinationCity=Laredo&destinationStateProvinceCode=TX")

    assert lanes_of(path, "ch")[-1]["name"] == "Joliet, IL → Laredo, TX"


def test_a_duplicate_lane_is_refused(path):
    with pytest.raises(ConfigError, match="уже есть"):
        add_lane(path, url="https://www.navispherecarrier.com/find-loads/single?originCity=Mundelein")


def test_a_duplicate_saved_search_is_refused(path):
    with pytest.raises(ConfigError, match="уже есть"):
        add_lane(path, slug="arrive", saved_search="MUN-DAL")


def test_nothing_to_add_is_an_error(path):
    with pytest.raises(ConfigError, match="ссылк"):
        add_lane(path, name="Просто имя")


def test_other_settings_survive(path):
    add_lane(path, url="https://www.navispherecarrier.com/find-loads/single?originCity=Joliet")

    data = json.loads(path.read_text(encoding="utf-8"))
    source = next(item for item in data["sources"] if item["slug"] == "ch")
    assert source["use_kinds"] is True, "чужие настройки трогать нельзя"
    assert source["dom"]["row_selector"] == "tr"


def test_a_broken_file_is_not_overwritten(tmp_path):
    file = tmp_path / "search.json"
    file.write_text("{ это не json", encoding="utf-8")

    with pytest.raises(ConfigError):
        add_lane(file, url="https://www.navispherecarrier.com/find-loads/single?originCity=X")

    assert file.read_text(encoding="utf-8") == "{ это не json", "файл остался как был"


# -------------------------------------------------------------- убрать лейн

def test_a_lane_is_removed_by_name(path):
    removed = remove_lane(path, slug="ch", name="Mundelein → Dallas")

    assert removed is True
    assert lanes_of(path, "ch") == []


def test_removing_what_is_not_there_says_so(path):
    assert remove_lane(path, slug="ch", name="Нет такого") is False


# ----------------------------------------------------------- включить сайт

def test_a_source_can_be_switched_off(path):
    set_source_enabled(path, slug="arrive", enabled=False)

    data = json.loads(path.read_text(encoding="utf-8"))
    arrive = next(item for item in data["sources"] if item["slug"] == "arrive")
    assert arrive["enabled"] is False


def test_switching_an_unknown_source_is_an_error(path):
    with pytest.raises(ConfigError, match="нет источника"):
        set_source_enabled(path, slug="нет", enabled=True)

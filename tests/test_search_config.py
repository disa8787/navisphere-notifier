import json

import pytest

from navisphere.errors import ConfigError
from navisphere.search_config import SearchConfig

VALID_DOM = {
    "mode": "dom",
    "find_loads_url": "https://www.navispherecarrier.com/find-loads",
    "lanes": [{"name": "Dallas, TX", "filters": {"radius": 150}}],
    "dom": {
        "row_selector": "tr.load-row",
        "field_selectors": {"origin": ".origin"},
    },
}


def write(tmp_path, payload):
    path = tmp_path / "search.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_valid_dom_config_loads(tmp_path):
    config = SearchConfig.load(write(tmp_path, VALID_DOM))

    assert config.mode == "dom"
    assert config.lanes[0].name == "Dallas, TX"
    assert config.lanes[0].filters == {"radius": 150}
    assert config.dom.link_selector == "a"


def test_missing_file_is_reported_clearly(tmp_path):
    with pytest.raises(ConfigError, match="Не найден файл поиска"):
        SearchConfig.load(tmp_path / "search.json")


def test_broken_json_is_reported(tmp_path):
    path = tmp_path / "search.json"
    path.write_text("{не json", encoding="utf-8")
    with pytest.raises(ConfigError, match="некорректный JSON"):
        SearchConfig.load(path)


def test_placeholder_url_is_rejected(tmp_path):
    payload = {**VALID_DOM, "find_loads_url": "FILL_ME — сюда URL"}
    with pytest.raises(ConfigError, match="find_loads_url не заполнен"):
        SearchConfig.load(write(tmp_path, payload))


def test_placeholder_row_selector_is_rejected(tmp_path):
    payload = {**VALID_DOM, "dom": {**VALID_DOM["dom"], "row_selector": "FILL_ME"}}
    with pytest.raises(ConfigError, match="row_selector не заполнен"):
        SearchConfig.load(write(tmp_path, payload))


def test_empty_field_selectors_are_rejected(tmp_path):
    payload = {**VALID_DOM, "dom": {"row_selector": "tr", "field_selectors": {}}}
    with pytest.raises(ConfigError, match="field_selectors пуст"):
        SearchConfig.load(write(tmp_path, payload))


def test_error_points_at_probe_command(tmp_path):
    payload = {**VALID_DOM, "find_loads_url": ""}
    with pytest.raises(ConfigError, match="probe"):
        SearchConfig.load(write(tmp_path, payload))


def test_unknown_mode_is_rejected(tmp_path):
    with pytest.raises(ConfigError, match="mode должен быть"):
        SearchConfig.load(write(tmp_path, {**VALID_DOM, "mode": "magic"}))


def test_empty_lanes_are_rejected(tmp_path):
    with pytest.raises(ConfigError, match="непустой список lanes"):
        SearchConfig.load(write(tmp_path, {**VALID_DOM, "lanes": []}))


def test_lane_without_name_is_rejected(tmp_path):
    with pytest.raises(ConfigError, match=r"lanes\[0\].name"):
        SearchConfig.load(write(tmp_path, {**VALID_DOM, "lanes": [{"filters": {}}]}))


def test_api_mode_requires_url_and_field_map(tmp_path):
    payload = {**VALID_DOM, "mode": "api", "api": {"url": "", "field_map": {}}}
    with pytest.raises(ConfigError, match="api.url не заполнен"):
        SearchConfig.load(write(tmp_path, payload))


def test_api_mode_loads_when_filled(tmp_path):
    payload = {
        **VALID_DOM,
        "mode": "api",
        "api": {
            "url": "https://www.navispherecarrier.com/api/loads/search",
            "method": "post",
            "records_path": "data.results",
            "field_map": {"load_id": "loadNumber"},
        },
    }
    config = SearchConfig.load(write(tmp_path, payload))

    assert config.api.method == "POST"
    assert config.api.records_path == "data.results"


def test_shipped_example_is_a_valid_json_but_not_yet_filled():
    """search.example.json — шаблон: он обязан читаться, но не должен проходить валидацию."""
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "search.example.json"
    payload = json.loads(path.read_text(encoding="utf-8"))

    assert payload["lanes"], "в шаблоне должны быть лейны"
    with pytest.raises(ConfigError, match="не готов"):
        SearchConfig.load(path)


def test_read_find_loads_url_returns_url_from_filled_config(tmp_path):
    from navisphere.search_config import read_find_loads_url

    path = write(tmp_path, VALID_DOM)
    assert read_find_loads_url(path) == VALID_DOM["find_loads_url"]


def test_read_find_loads_url_ignores_placeholder(tmp_path):
    """probe запускают именно на незаполненном конфиге — падать тут нельзя."""
    from navisphere.search_config import read_find_loads_url

    path = write(tmp_path, {**VALID_DOM, "find_loads_url": "FILL_ME — сюда URL"})
    assert read_find_loads_url(path) == ""


def test_read_find_loads_url_survives_broken_file(tmp_path):
    from navisphere.search_config import read_find_loads_url

    path = tmp_path / "search.json"
    path.write_text("не json", encoding="utf-8")

    assert read_find_loads_url(path) == ""
    assert read_find_loads_url(tmp_path / "missing.json") == ""

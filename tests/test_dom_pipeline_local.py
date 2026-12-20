"""Сквозная проверка DOM-режима на локальной странице — без портала.

Поднимает настоящий Chromium, читает локальный HTML с «грузами» и проверяет,
что цепочка страница → fetch_loads → дедупликация → уведомление работает.
Пропускается, если Chromium для Playwright не установлен.
"""

import json

import pytest

from navisphere.config import Config
from navisphere.runner import poll_once
from navisphere.search_config import ApiSettings, DomSettings, Lane, SearchConfig

playwright_api = pytest.importorskip("playwright.sync_api")

PAGE_TEMPLATE = """<!doctype html>
<html><body>
<table id="results">
{rows}
</table>
</body></html>
"""
ROW_TEMPLATE = """
<tr class="load-row">
  <td class="id">{load_id}</td>
  <td class="origin">{origin}</td>
  <td class="destination">{destination}</td>
  <td class="pickup">{pickup}</td>
  <td class="rate">{rate}</td>
  <td><a href="/loads/{load_id}">детали</a></td>
</tr>
"""


@pytest.fixture(scope="module")
def chromium_available():
    with playwright_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"Chromium не установлен: {exc}")
        browser.close()
    return True


class RecordingNotifier:
    def __init__(self):
        self.messages = []

    def send(self, text, **_kwargs):
        self.messages.append(text)

    def send_all(self, messages):
        collected = list(messages)
        self.messages.extend(collected)
        return len(collected)


def write_page(tmp_path, rows):
    html = PAGE_TEMPLATE.format(rows="".join(ROW_TEMPLATE.format(**row) for row in rows))
    path = tmp_path / "results.html"
    path.write_text(html, encoding="utf-8")
    return path.as_uri()


def search_for(url):
    return SearchConfig(
        mode="dom",
        find_loads_url=url,
        lanes=(Lane(name="Dallas, TX", url=url),),
        api=ApiSettings(),
        dom=DomSettings(
            ready_selector="#results",
            row_selector="tr.load-row",
            link_selector="a",
            field_selectors={
                "load_id": ".id",
                "origin": ".origin",
                "destination": ".destination",
                "pickup_date": ".pickup",
                "rate": ".rate",
            },
        ),
    )


@pytest.fixture
def config(tmp_path, telegram_env, monkeypatch):
    # Здесь проверяется режим собственного Chromium: страница локальная,
    # браузера пользователя с порталом в тестах нет.
    monkeypatch.setenv("BROWSER_MODE", "own")
    monkeypatch.setenv("POLL_JITTER_SECONDS", "0")
    (tmp_path / "storage_state.json").write_text(
        json.dumps({"cookies": [], "origins": []}), encoding="utf-8"
    )
    return Config.load(tmp_path)


ROW_ONE = {"load_id": "1001", "origin": "Dallas, TX", "destination": "Columbus, OH",
           "pickup": "09/12", "rate": "$2,100"}
ROW_TWO = {"load_id": "1002", "origin": "Houston, TX", "destination": "Memphis, TN",
           "pickup": "09/13", "rate": "$1,750"}


def test_dom_pipeline_seeds_then_notifies_only_new(chromium_available, config, tmp_path):
    notifier = RecordingNotifier()

    first = poll_once(config, search_for(write_page(tmp_path, [ROW_ONE])), notifier)
    assert first.total == 1
    assert first.seeded is True, "первый запуск только запоминает базовый уровень"

    notifier.messages.clear()
    second = poll_once(config, search_for(write_page(tmp_path, [ROW_ONE, ROW_TWO])), notifier)

    assert (second.total, second.new, second.sent) == (2, 1, 1)
    assert "1002" in notifier.messages[0]
    assert "Houston, TX → Memphis, TN" in notifier.messages[0]


def test_dom_pipeline_does_not_repeat_itself(chromium_available, config, tmp_path):
    notifier = RecordingNotifier()
    url = write_page(tmp_path, [ROW_ONE, ROW_TWO])

    poll_once(config, search_for(url), notifier)
    notifier.messages.clear()

    for _ in range(3):
        result = poll_once(config, search_for(url), notifier)
        assert result.new == 0

    assert notifier.messages == [], "повторные опросы не должны слать дубли"


def test_dom_pipeline_handles_empty_results(chromium_available, config, tmp_path):
    result = poll_once(config, search_for(write_page(tmp_path, [])), RecordingNotifier())
    assert result.total == 0

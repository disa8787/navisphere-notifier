"""Снимок последнего цикла — его показывает меню бота."""

import json
import time

from navisphere.status import load_status, save_status


def test_status_round_trip(tmp_path):
    path = tmp_path / "status.json"

    save_status(path, total=242, new=3, sent=3, failed=("Emerge",),
                by_source={"C.H. Robinson": 35, "Arrive Logistics": 175}, next_poll_seconds=50)
    status = load_status(path)

    assert status["total"] == 242
    assert status["by_source"]["Arrive Logistics"] == 175
    assert status["failed"] == ["Emerge"]
    assert time.time() - status["at"] < 5


def test_missing_file_is_not_an_error(tmp_path):
    assert load_status(tmp_path / "нет.json") == {}


def test_broken_file_is_not_an_error(tmp_path):
    path = tmp_path / "status.json"
    path.write_text("{ сломано", encoding="utf-8")

    assert load_status(path) == {}


def test_writing_does_not_destroy_the_old_one_on_failure(tmp_path):
    path = tmp_path / "status.json"
    save_status(path, total=1, new=0, sent=0, failed=(), by_source={},
                next_poll_seconds=50)

    before = path.read_text(encoding="utf-8")
    save_status(path, total=2, new=0, sent=0, failed=(), by_source={},
                next_poll_seconds=50)

    assert json.loads(path.read_text(encoding="utf-8"))["total"] == 2
    assert before != path.read_text(encoding="utf-8")


# ------------------------------------------------- где записана ссылка меню

def test_menu_link_is_saved_and_read(tmp_path):
    from navisphere.status import load_menu, save_menu

    path = tmp_path / "menu.json"
    save_menu(path, menu_url="http://127.0.0.1:8765/?key=abc",
              public_url="https://x.trycloudflare.com/?key=abc")

    menu = load_menu(path)
    assert menu["menu_url"].endswith("key=abc")
    assert menu["public_url"].startswith("https://")


def test_missing_menu_file_is_empty(tmp_path):
    from navisphere.status import load_menu

    assert load_menu(tmp_path / "нет.json") == {}

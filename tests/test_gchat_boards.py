"""G-chat по биржам: у каждой свой чат и свой текст — номер, ссылка на груз или оба.

Настраивается ссылками в меню (вкладка G-chat): общий чат и, если нужно, отдельный
чат для Uber, Echo и остальных. Кнопка «💬 В G-chat» — под грузами включённых бирж.
"""

import json
import time

import pytest

from navisphere import gchat, runner
from navisphere.errors import ConfigError
from navisphere.gchat import GChatPoster, GChatSettings, callback_data, read_settings, update
from navisphere.loads import Load
from navisphere.message import buttons
from navisphere.webapi import Api

ROOM = "https://chat.google.com/room/AAAAbbbb123"
UBER_ROOM = "https://chat.google.com/room/UBERuber999"
UBER_LINK = "https://www.uber.com/freight/carriers/fleet/offer-details/abc-123"
UBER_LOAD = Load(load_id="2219733", source="uber", source_name="Uber Freight",
                 origin="Dallas, TX (5 mi)", destination="Mundelein, IL", rate="$2,900",
                 url=UBER_LINK)


@pytest.fixture
def search(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps({"sources": [
        {"slug": "ch", "name": "C.H. Robinson", "lanes": []},
        {"slug": "uber", "name": "Uber Freight", "lanes": []},
        {"slug": "echo", "name": "Echo", "lanes": []},
    ], "gchat": {"url": ROOM}}), encoding="utf-8")
    return path


def wait_for(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


# ------------------------------------------------------------------ настройки

def test_a_board_without_its_own_chat_writes_to_the_common_one():
    settings = GChatSettings.parse({"url": ROOM, "boards": ["ch", "uber"]})

    assert settings.url_for("uber") == ROOM
    assert settings.text_for("2219733", slug="uber") == "2219733 - d"


def test_a_board_can_have_its_own_chat_and_text():
    settings = GChatSettings.parse({"url": ROOM, "boards": ["ch", "uber"],
                                    "chats": {"uber": {"url": UBER_ROOM, "template": "{link}"}}})

    assert settings.url_for("uber") == UBER_ROOM and settings.url_for("ch") == ROOM
    assert settings.text_for("2219733", slug="uber", link=UBER_LINK) == UBER_LINK
    assert settings.text_for("514873219", slug="ch") == "514873219 - d"


def test_without_a_link_the_number_is_written_instead():
    """Старая кнопка, а груз уже ушёл из ленты: пишем хотя бы номер, а не пустоту."""
    settings = GChatSettings.parse({"url": ROOM, "chats": {"uber": {"template": "{link}"}}})

    assert settings.text_for("2219733", slug="uber") == "2219733"


def test_the_settings_survive_a_round_trip():
    raw = {"url": ROOM, "template": "{load_id} - d", "boards": ["ch", "uber"],
           "chats": {"uber": {"url": UBER_ROOM, "template": "{load_id} {link}"}},
           "via": "extension", "autosend": {"uber": True}}

    again = GChatSettings.parse(GChatSettings.parse(raw).as_dict())

    assert again.url_for("uber") == UBER_ROOM and again.template_for("uber") == "{load_id} {link}"
    assert gchat.UBER in again.autosend


def test_uber_and_echo_can_go_out_by_themselves():
    settings = GChatSettings.parse({"url": ROOM, "boards": ["uber"], "autosend": {"uber": True}})

    assert settings.wants(UBER_LOAD)
    assert not settings.wants(Load(load_id="1", source="echo"))


def test_the_menu_saves_board_chats_with_a_snapshot(search):
    saved = update(search, {"boards": ["ch", "uber"],
                            "chats": {"uber": {"url": UBER_ROOM, "template": "{link}"}},
                            "autosend": {"uber": True}})

    assert saved.url_for("uber") == UBER_ROOM and saved.url == ROOM
    assert read_settings(search).offered_for("uber")
    assert gchat.UBER in read_settings(search).autosend
    assert list((search.parent / "backups").glob("*.json")), "снимок для отката"


@pytest.mark.parametrize("changes", [
    {"url": "https://evil.test/room/x"},
    {"chats": {"uber": {"url": "https://evil.test/room/x"}}},
    {"boards": ["ch", "<script>"]},
    {"template": "x" * 400},
])
def test_bad_settings_are_refused(search, changes):
    with pytest.raises(ConfigError):
        update(search, changes)
    assert read_settings(search).url == ROOM, "ничего не поменялось"


def test_a_board_chat_can_be_cleared_back_to_the_common_one(search):
    update(search, {"chats": {"uber": {"url": UBER_ROOM}}})
    cleared = update(search, {"chats": {"uber": {"url": ""}}})

    assert cleared.url_for("uber") == ROOM


# ------------------------------------------------------------------ кнопка и отправка

def test_the_button_knows_its_board():
    assert callback_data("2219733", "uber") == "gchat:uber:2219733"
    markup = buttons(UBER_LOAD, gchat=True)
    assert markup["inline_keyboard"][-1][0]["callback_data"] == "gchat:uber:2219733"


def test_pressing_the_uber_button_writes_the_link_to_the_uber_chat():
    writes = []
    settings = GChatSettings.parse({"url": ROOM, "boards": ["uber"],
                                    "chats": {"uber": {"url": UBER_ROOM, "template": "{link}"}}})
    poster = GChatPoster(settings=lambda: settings, tell=lambda _t: None,
                         write=lambda url, text: writes.append((url, text)),
                         lookup=lambda slug, number: {"link": UBER_LINK}
                         if (slug, number) == ("uber", "2219733") else {})

    answer = poster.submit("2219733", slug="uber")

    assert UBER_LINK in answer
    assert wait_for(lambda: writes) and writes == [(UBER_ROOM, UBER_LINK)]


def test_an_old_button_finds_its_board_in_the_feed():
    writes = []
    settings = GChatSettings.parse({"url": ROOM, "chats": {"echo": {"url": UBER_ROOM}}})
    poster = GChatPoster(settings=lambda: settings, tell=lambda _t: None,
                         write=lambda url, text: writes.append((url, text)),
                         lookup=lambda _slug, _number: {"slug": "echo"})

    poster.submit("777")

    assert wait_for(lambda: writes) and writes == [(UBER_ROOM, "777 - d")]


def test_the_same_number_on_two_boards_is_not_a_double_press():
    writes = []
    settings = GChatSettings.parse({"url": ROOM})
    poster = GChatPoster(settings=lambda: settings, tell=lambda _t: None,
                         write=lambda url, text: writes.append(text))

    poster.submit("100", slug="ch")
    answer = poster.submit("100", slug="uber")

    assert "уже отправлял" not in answer
    assert wait_for(lambda: len(writes) == 2)


def test_autosend_passes_the_link_along(monkeypatch):
    asked = []

    class Recorder:
        def submit(self, load_id, **kwargs):
            asked.append((load_id, kwargs))
            return ""

    monkeypatch.setattr(runner, "_GCHAT", Recorder())

    runner._autosend(UBER_LOAD)

    load_id, kwargs = asked[0]
    assert load_id == "2219733" and kwargs["slug"] == "uber" and kwargs["auto"] is True
    assert kwargs["details"]["link"] == UBER_LINK
    assert kwargs["details"]["route"] == "Dallas, TX → Mundelein, IL"


# ------------------------------------------------------------------ меню

def api(search):
    return Api(search_path=search, status_path=search.with_name("status.json"), key="k")


def test_the_menu_shows_boards_and_channels(search):
    answer = api(search).handle("GET", "/api/gchat", key="k")

    assert answer.status == 200
    assert answer.body["gchat"]["url"] == ROOM
    assert [board["slug"] for board in answer.body["boards"]] == ["ch", "uber", "echo"]
    assert {"id": "uber", "name": "Uber", "board": "uber"} in answer.body["channels"]


def test_the_menu_changes_board_chats(search):
    answer = api(search).handle("POST", "/api/gchat", key="k", body={
        "boards": ["ch", "uber"], "chats": {"uber": {"url": UBER_ROOM, "template": "{link}"}}})

    assert answer.status == 200
    assert answer.body["gchat"]["chats"]["uber"] == {"url": UBER_ROOM, "template": "{link}"}


def test_a_bad_link_from_the_menu_is_a_clear_error(search):
    answer = api(search).handle("POST", "/api/gchat", key="k",
                                body={"chats": {"uber": {"url": "https://evil.test/x"}}})

    assert answer.status == 400 and "chat.google.com" in answer.body["error"]

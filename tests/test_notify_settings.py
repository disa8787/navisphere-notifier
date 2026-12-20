"""Уведомления: несколько чатов, какие грузы и какие строки в сообщении."""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from navisphere import notify_settings, runner
from navisphere.errors import ConfigError
from navisphere.loads import Load
from navisphere.message import buttons, format_message
from navisphere.notify_settings import ExtraChat, NotifySettings
from navisphere.webapi import Api

LOAD = Load(load_id="575162180", source="ch", source_name="C.H. Robinson",
            origin="Laredo, TX (12 mi)", destination="El Paso, TX", pickup_date="Nov 27",
            rate="$1,900", miles="598", weight="42920", equipment="Van",
            booking="Contact CHR", url="https://ch.test/load/575162180")


@pytest.fixture
def search(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps({"sources": [{"slug": "ch", "name": "C.H. Robinson"},
                                            {"slug": "uber", "name": "Uber Freight"}]}),
                    encoding="utf-8")
    return path


# ------------------------------------------------------------------ настройки

def test_without_the_section_everything_goes_to_the_main_chat_as_before(search):
    settings = notify_settings.read_settings(search)
    assert settings == NotifySettings()
    assert settings.main_wants(LOAD) and settings.chats_for(LOAD) == []
    assert all(settings.sends(why) for why in ("new", "again", "changed"))


def test_two_quick_edits_do_not_lose_each_other(search):
    """Две правки в один такт часов: у файла то же время изменения, а прочитать надо новое.

    Раньше кэш сверялся только по времени — вторая правка бралась от старого файла и
    затирала первую (так в прогоне тестов «терялся» добавленный чат).
    """
    import os

    notify_settings.read_settings(search)
    same_time = search.stat().st_mtime_ns
    notify_settings.update(search, {"chat_add": {"id": "-100111"}}, may_edit_chats=True)
    os.utime(search, ns=(same_time, same_time))

    notify_settings.update(search, {"chat_add": {"id": "-100222"}}, may_edit_chats=True)

    assert [chat.id for chat in notify_settings.read_settings(search).chats] == ["-100111",
                                                                                 "-100222"]


def test_extra_chats_are_added_checked_and_kept_with_a_rollback(search):
    notify_settings.update(search, {"chat_add": {"id": "-1001234567890", "name": "Диспетчеры"}},
                           may_edit_chats=True)
    notify_settings.update(search, {"chat_update": {"id": "-1001234567890", "boards": ["uber"],
                                                    "hot_only": True, "silent": True}},
                           may_edit_chats=True)

    chat = notify_settings.read_settings(search).chats[0]
    assert chat == ExtraChat(id="-1001234567890", name="Диспетчеры", boards=("uber",),
                             hot_only=True, silent=True)
    assert json.loads(search.read_text(encoding="utf-8"))["sources"], "остальное не тронуто"
    assert (search.parent / "history").exists() or any(search.parent.iterdir())


@pytest.mark.parametrize("chat_id", ["", "abc", "12 34", "-100123; rm", "@ab"])
def test_a_wrong_chat_is_refused_before_anything_is_written(search, chat_id):
    before = search.read_text(encoding="utf-8")
    with pytest.raises(ConfigError):
        notify_settings.update(search, {"chat_add": {"id": chat_id}}, may_edit_chats=True)
    assert search.read_text(encoding="utf-8") == before


def test_chats_cannot_be_changed_from_the_internet(search):
    with pytest.raises(ConfigError, match="на компьютере"):
        notify_settings.update(search, {"chat_add": {"id": "-100123"}}, may_edit_chats=False)
    # А вид сообщения и что присылать — можно и из Telegram.
    notify_settings.update(search, {"send_again": False, "show": {"age": False}},
                           may_edit_chats=False)
    settings = notify_settings.read_settings(search)
    assert not settings.sends("again") and not settings.shows("age")


def test_the_same_chat_twice_and_too_many_chats_are_refused(search):
    notify_settings.update(search, {"chat_add": {"id": "@navi_loads"}}, may_edit_chats=True)
    with pytest.raises(ConfigError, match="уже есть"):
        notify_settings.update(search, {"chat_add": {"id": "@navi_loads"}}, may_edit_chats=True)
    for number in range(notify_settings.MAX_CHATS - 1):
        notify_settings.update(search, {"chat_add": {"id": str(1000 + number)}}, may_edit_chats=True)
    with pytest.raises(ConfigError, match="не больше"):
        notify_settings.update(search, {"chat_add": {"id": "999"}}, may_edit_chats=True)


def test_a_chat_is_removed(search):
    notify_settings.update(search, {"chat_add": {"id": "777"}}, may_edit_chats=True)
    notify_settings.update(search, {"chat_remove": "777"}, may_edit_chats=True)
    assert notify_settings.read_settings(search).chats == ()


@pytest.mark.parametrize("changes", [{"status_confirm": 0}, {"status_confirm": "много"},
                                     {"status_cooldown": 999}, {"show": {"нет_такой": False}},
                                     {"silent": "да"}, {}])
def test_nonsense_settings_are_refused(search, changes):
    with pytest.raises(ConfigError):
        notify_settings.update(search, changes, may_edit_chats=True)


def test_which_chat_wants_which_load():
    hot = Load(load_id="1", source="ch", hot=True)
    plain = Load(load_id="2", source="uber")
    chats = (ExtraChat(id="1", boards=("ch",)), ExtraChat(id="2", hot_only=True),
             ExtraChat(id="3", enabled=False), ExtraChat(id="4", changes=False))
    settings = NotifySettings(chats=chats, main_hot_only=True)

    assert [chat.id for chat in settings.chats_for(hot)] == ["1", "2", "4"]
    assert [chat.id for chat in settings.chats_for(plain)] == ["4"]
    assert [chat.id for chat in settings.chats_for(hot, changed=True)] == ["1", "2"]
    assert settings.main_wants(hot) and not settings.main_wants(plain)


# ------------------------------------------------------------------ сообщение

def test_hidden_lines_and_buttons_are_left_out():
    full = format_message(LOAD)
    short = format_message(LOAD, hide={"money", "load_id", "deadhead", "booking"})
    assert "💵" in full and "💵" not in short
    assert "575162180" in full and "575162180" not in short
    assert "подсыл" in full and "подсыл" not in short
    assert "Laredo, TX → El Paso, TX" in short, "маршрут виден всегда"
    assert buttons(LOAD, hide={"open_button", "map_button"}) is None
    assert len(buttons(LOAD)["inline_keyboard"][0]) == 2


# ------------------------------------------------------------------ отправка

class Chat:
    def __init__(self, chat_id="main", fail=False, log=None):
        self.chat_id = chat_id
        self.fail = fail
        self.log = log if log is not None else []

    def for_chat(self, chat_id):
        return Chat(chat_id, fail=chat_id == "broken", log=self.log)

    def send(self, text, **kwargs):
        if self.fail:
            raise RuntimeError("chat not found")
        self.log.append((self.chat_id, text, kwargs))


def test_a_load_goes_to_the_main_chat_and_to_the_chats_that_want_it():
    main = Chat()
    settings = NotifySettings(silent=True, hidden=frozenset({"age"}),
                              chats=(ExtraChat(id="-100", silent=False),
                                     ExtraChat(id="broken"), ExtraChat(id="-200", boards=("uber",))))

    assert runner._send_load(main, LOAD, gchat=True, notify=settings) is True

    sent = {chat: kwargs for chat, _text, kwargs in main.log}
    assert set(sent) == {"main", "-100"}, "сломанный чат не мешает, чужая биржа не приходит"
    assert sent["main"]["silent"] is True and "silent" not in sent["-100"]
    keyboard = [button for row in sent["-100"]["reply_markup"]["inline_keyboard"] for button in row]
    assert all("callback_data" not in button for button in keyboard), "без кнопок-ответов боту"


def test_main_chat_can_be_left_without_loads():
    main = Chat()
    settings = NotifySettings(main=False, chats=(ExtraChat(id="-100"),))
    assert runner._send_load(main, LOAD, notify=settings) is True
    assert [chat for chat, _text, _kwargs in main.log] == ["-100"]
    assert runner._send_load(Chat(), LOAD, notify=NotifySettings(main=False)) is False


def test_a_test_message_says_what_the_chat_will_get():
    seen = {}

    class Answer(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def opener(request, timeout):
        seen["body"] = json.loads(request.data)
        seen["url"] = request.full_url
        return Answer(json.dumps({"ok": True, "result": {"chat": {"title": "Диспетчеры"}}}).encode())

    chat = ExtraChat(id="-100", boards=("uber",), hot_only=True, silent=True)
    answer = notify_settings.send_test("123:SECRET", chat, boards={"uber": "Uber Freight"},
                                       opener=opener)

    assert answer == {"ok": True, "chat": "Диспетчеры"}
    assert "Uber Freight, только 🔥" in seen["body"]["text"]
    assert seen["body"]["disable_notification"] is True
    assert "SECRET" not in json.dumps(answer)


def test_a_chat_the_bot_cannot_write_to_is_explained():
    def opener(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, None)

    answer = notify_settings.send_test("123:abc", ExtraChat(id="-100"), opener=opener)
    assert answer["ok"] is False and "добавьте его в группу" in answer["error"]


# ------------------------------------------------------------------ меню

def test_the_menu_shows_and_changes_notifications(search, tmp_path):
    public = Api(search_path=search, status_path=tmp_path / "status.json", key="k")
    local = Api(search_path=search, status_path=tmp_path / "status.json", key="k", admin=True)

    answer = public.handle("GET", "/api/notify", key="k")
    assert answer.status == 200 and answer.body["chats_editable"] is False
    assert [key for key, _label in answer.body["show"]][:2] == ["deadhead", "dates"]
    assert answer.body["main_chat"] == ""

    refused = public.handle("POST", "/api/notify", key="k",
                            body={"changes": {"chat_add": {"id": "-100"}}})
    assert refused.status == 400

    added = local.handle("POST", "/api/notify", key="k",
                         body={"changes": {"chat_add": {"id": "-100", "name": "Группа"}}})
    assert added.status == 200 and added.body["notify"]["chats"][0]["name"] == "Группа"
    assert {board["slug"] for board in added.body["boards"]} == {"ch", "uber"}

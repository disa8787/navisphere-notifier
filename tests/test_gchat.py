"""Кнопка «💬 В G-chat» под грузами CH: нажали — бот пишет «<номер> - d» в Google Chat."""

import json
import threading
import time

import pytest

from navisphere import gchat, runner
from navisphere.errors import ConfigError
from navisphere.gchat import (ChromeChat, GChatError, GChatPoster, GChatSettings, callback_data,
                              read_settings, set_url)
from navisphere.loads import Load
from navisphere.menu import BotCommands, ChatListener
from navisphere.message import buttons

ROOM = "https://chat.google.com/room/AAAAbbbb123?cls=7"
CH_LOAD = Load(load_id="514873219", origin="Dallas, TX (5 mi)",
               destination="Mundelein, IL (3 mi)", source="ch",
               url="https://www.navispherecarrier.com/find-loads/514873219")


@pytest.fixture
def search(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps({"sources": []}), encoding="utf-8")
    return path


# ------------------------------------------------------------------ настройки

def test_by_default_it_writes_number_dash_d_for_ch():
    settings = GChatSettings.parse(None)
    assert settings.text_for("514873219") == "514873219 - d"
    assert settings.offered_for("ch") and not settings.offered_for("uber")


def test_the_chat_link_is_remembered_with_a_snapshot(search):
    saved = set_url(search, ROOM)

    assert saved.url == ROOM
    assert read_settings(search).url == ROOM
    assert list((search.parent / "backups").glob("*.json")), "снимок для отката"


@pytest.mark.parametrize("link", ["https://evil.test/room/x", "chat.google.com/room/x", ""])
def test_only_a_google_chat_link_is_accepted(search, link):
    with pytest.raises(ConfigError, match="chat.google.com"):
        set_url(search, link)


# ------------------------------------------------------------------ кнопка

def test_a_ch_notification_gets_the_button():
    markup = buttons(CH_LOAD, gchat=True)

    assert markup["inline_keyboard"][-1] == [
        {"text": "💬 В G-chat", "callback_data": "gchat:ch:514873219"}]
    assert markup["inline_keyboard"][0][0]["text"] == "🔗 Открыть груз"


def test_other_boards_have_no_button():
    markup = buttons(CH_LOAD, gchat=False)
    assert all("callback_data" not in button for row in markup["inline_keyboard"]
               for button in row)


def test_a_too_long_number_gets_no_button_rather_than_a_broken_one():
    assert callback_data("9" * 80) == ""


def test_the_cycle_puts_the_button_only_under_ch_loads(search):
    sent = []

    class Notifier:
        def send(self, text, **kwargs):
            sent.append(kwargs.get("reply_markup"))

    runner._send_load(Notifier(), CH_LOAD, gchat=GChatSettings().offered_for("ch"))
    runner._send_load(Notifier(), Load(load_id="1", source="uber", url="https://u.test/1"),
                      gchat=GChatSettings().offered_for("uber"))

    assert sent[0]["inline_keyboard"][-1][0]["callback_data"] == "gchat:ch:514873219"
    assert len(sent[1]["inline_keyboard"]) == 1


# ------------------------------------------------------------------ нажатие в Telegram

class Inbox:
    def __init__(self, updates=()):
        self.updates = list(updates)
        self.answers = []
        self.messages = []

    def updates_since(self, _offset, timeout_seconds=0):
        taken, self.updates = self.updates, []
        return taken

    def answer_callback(self, query_id, text=""):
        self.answers.append((query_id, text))

    def send(self, text, **_kwargs):
        self.messages.append(text)


class Poster:
    def __init__(self):
        self.asked = []

    def submit(self, load_id, **_kwargs):
        self.asked.append(load_id)
        return f"Пишу в G-chat: {load_id} - d"


def press(data, chat="-100500", query_id="q1"):
    return {"update_id": 7, "callback_query": {
        "id": query_id, "data": data, "message": {"chat": {"id": chat}}}}


def commands(search, inbox, poster=None):
    return BotCommands(inbox=inbox, chat_id="-100500", search_path=search,
                       status_path=search.with_name("status.json"), gchat=poster)


def test_pressing_the_button_queues_the_number_and_answers_at_once(search):
    inbox, poster = Inbox([press("gchat:514873219")]), Poster()

    commands(search, inbox, poster).poll()

    assert poster.asked == ["514873219"]
    assert inbox.answers == [("q1", "Пишу в G-chat: 514873219 - d")]


def test_a_press_from_another_chat_is_ignored(search):
    inbox, poster = Inbox([press("gchat:1", chat="999")]), Poster()

    commands(search, inbox, poster).poll()

    assert poster.asked == [] and inbox.answers == [("q1", "")]


def test_the_gchat_command_sets_the_chat(search):
    inbox = Inbox([{"update_id": 1, "message": {"chat": {"id": "-100500"},
                                                "text": f"/gchat {ROOM}"}}])

    commands(search, inbox).poll()

    assert read_settings(search).url == ROOM
    assert "514873219" not in inbox.messages[0] and "номер - d" in inbox.messages[0]


def test_telegram_is_asked_for_button_presses_too(monkeypatch):
    from navisphere.telegram import TelegramNotifier

    asked = {}
    monkeypatch.setattr(TelegramNotifier, "_post",
                        lambda _self, method, payload, **_k: asked.update(payload)
                        or {"result": []})

    TelegramNotifier(token="1:x", chat_id="-1").updates_since(0)

    assert "callback_query" in asked["allowed_updates"]


# ------------------------------------------------------------------ очередь отправок

def wait_for(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def poster(writes, said, *, url=ROOM, fail=False):
    def write(link, text):
        if fail:
            raise GChatError("не нашёл поле ввода")
        writes.append((link, text, threading.current_thread().name))

    return GChatPoster(settings=lambda: GChatSettings(url=url), tell=said.append, write=write)


def test_the_number_is_written_in_the_background_and_reported():
    writes, said = [], []

    answer = poster(writes, said).submit("514873219")

    assert answer == "Пишу в G-chat: 514873219 - d"
    assert wait_for(lambda: said)
    assert writes == [(ROOM, "514873219 - d", "gchat")]
    assert said == ["💬 G-chat: «514873219 - d» отправлено."]


def test_without_a_chat_link_it_says_how_to_set_one():
    assert "/gchat" in poster([], [], url="").submit("1")


def test_a_double_press_does_not_post_twice():
    writes, said = [], []
    sender = poster(writes, said)

    sender.submit("514873219")
    again = sender.submit("514873219")

    assert "уже отправлял" in again
    assert wait_for(lambda: said) and len(writes) == 1


def test_a_failure_is_reported_and_the_button_can_be_pressed_again():
    said = []
    sender = poster([], said, fail=True)

    sender.submit("514873219")
    assert wait_for(lambda: said)
    assert said[0].startswith("⚠️ G-chat: «514873219 - d» не отправил — не нашёл поле ввода")
    assert "уже" not in sender.submit("514873219")


# ------------------------------------------------------------------ письмо из Chrome

class Box:
    def __init__(self, page, *, accepts=True, visible=True):
        self.page, self.accepts, self.visible, self.text = page, accepts, visible, ""

    def count(self):
        return 1

    def nth(self, _index):
        return self

    def is_visible(self):
        return self.visible

    def click(self, **_k):
        self.page.actions.append("click")

    def fill(self, text, **_k):
        self.text = text
        self.page.actions.append(("fill", text))

    def inner_text(self, **_k):
        return self.text

    def press(self, key, **_k):
        self.page.actions.append(("press", key))
        if key == "Enter" and self.accepts:
            self.text = ""


class Frame:
    def __init__(self, box=None):
        self.box = box

    def locator(self, _selector):
        return self.box if self.box else Empty()


class Empty:
    def count(self):
        return 0


class Page:
    def __init__(self, url, *, accepts=True):
        self.url = url
        self.actions = []
        self.box = Box(self, accepts=accepts)
        self.frames = [Frame(), Frame(self.box)]       # поле — во вложенном фрейме

    def wait_for_timeout(self, _ms):
        return None

    def goto(self, url, **_k):
        self.url = url


class Context:
    def __init__(self, pages=()):
        self.pages = list(pages)
        self.opened = []

    def new_page(self):
        page = Page("about:blank")
        self.pages.append(page)
        self.opened.append(page)
        return page


def chrome(context):
    chat = ChromeChat(9222)
    chat._context = lambda: context
    return chat


def test_it_types_into_the_open_chat_tab_and_presses_enter(monkeypatch):
    monkeypatch.setattr(gchat, "SENT_WAIT_MS", 50)
    tab = Page("https://chat.google.com/u/0/room/AAAAbbbb123")
    context = Context([tab])

    chrome(context)(ROOM, "514873219 - d")

    assert context.opened == [], "нужный чат уже открыт — новую вкладку не открываем"
    assert tab.actions == ["click", ("fill", "514873219 - d"), ("press", "Enter")]


def test_it_opens_the_chat_when_no_tab_has_it(monkeypatch):
    monkeypatch.setattr(gchat, "SENT_WAIT_MS", 50)
    context = Context([Page("https://www.navispherecarrier.com/find-loads")])

    chrome(context)(ROOM, "1 - d")

    assert context.opened and context.opened[0].url == ROOM


def test_a_message_left_in_the_box_is_a_failure(monkeypatch):
    monkeypatch.setattr(gchat, "SENT_WAIT_MS", 50)
    tab = Page("https://chat.google.com/room/AAAAbbbb123", accepts=False)

    with pytest.raises(GChatError, match="не принял"):
        chrome(Context([tab]))(ROOM, "1 - d")


def test_without_google_sign_in_it_says_so(monkeypatch):
    tab = Page("https://accounts.google.com/v3/signin/identifier")
    tab.goto = lambda _url, **_k: None          # Google уводит на страницу входа
    context = Context()
    context.new_page = lambda: tab

    with pytest.raises(GChatError, match="вход в Google"):
        chrome(context)(ROOM, "1 - d")


# ------------------------------------------------------------------ чат в своём потоке

def test_the_listener_reads_the_chat_so_the_cycle_does_not(search, monkeypatch):
    inbox = Inbox([press("gchat:514873219")])
    poster_ = Poster()
    bot = commands(search, inbox, poster_)

    listener = ChatListener(bot, long_poll_seconds=0).start()
    try:
        assert wait_for(lambda: poster_.asked)
        assert bot.listening
        polled = []
        monkeypatch.setattr(bot, "poll", lambda *a, **k: polled.append(1))
        runner._wait_between_cycles(0, bot)
        assert polled == [], "пока слушатель работает, цикл getUpdates не зовёт"
    finally:
        listener.close()
    assert not bot.listening

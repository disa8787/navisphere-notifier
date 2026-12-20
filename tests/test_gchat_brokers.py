"""У каждого брокера свой чат, и кнопка под грузом пишет туда сразу.

17.12: «каждый G-чат у меня открыт, с каждым брокером… чтобы я мог отправить это сразу по
кнопке, и чтобы это сообщение уходило моментально».
"""

import json
import threading
import time

import pytest

from navisphere import gchat, runner
from navisphere.errors import ConfigError
from navisphere.gchat import GChatError, GChatPoster, GChatSettings, read_settings, update
from navisphere.gchat_keeper import ChatKeeper, read_state
from navisphere.loads import Load
from navisphere.menu import BotCommands
from navisphere.webapi import Api

ROOM = "https://chat.google.com/room/COMMON12345"
UBER = "https://chat.google.com/room/UBERuber999"
ECHO = "https://chat.google.com/app/chat/ECHOecho777"
UBER_LOAD = Load(load_id="2219733", source="uber", source_name="Uber Freight",
                 origin="Dallas, TX (5 mi)", destination="Gary, IN", rate="$2,900",
                 url="https://www.uber.com/freight/carriers/fleet/offer-details/abc-123")


@pytest.fixture
def search(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps({"sources": [
        {"slug": "ch", "name": "C.H. Robinson", "lanes": []},
        {"slug": "uber", "name": "Uber Freight", "lanes": []},
        {"slug": "echo", "name": "Echo", "lanes": []},
    ], "gchat": {"url": ROOM, "boards": ["ch"]}}), encoding="utf-8")
    return path


def wait_for(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


def settings():
    return GChatSettings.parse({"url": ROOM, "boards": ["ch", "uber", "echo"],
                                "chats": {"uber": {"url": UBER}, "echo": {"url": ECHO}}})


# ------------------------------------------------------------------ отправка

def test_one_brokers_chat_does_not_wait_for_another():
    """Чат Uber открывается долго — груз Echo уходит, не дожидаясь."""
    stuck, writes = threading.Event(), []

    def write(url, text):
        if url == UBER:
            stuck.wait(5)
        writes.append((url, text))

    poster = GChatPoster(settings=settings, tell=lambda _t: None, write=write)
    poster.submit("1", slug="uber")
    poster.submit("2", slug="echo")

    try:
        assert wait_for(lambda: writes == [(ECHO, "2 - d")])
    finally:
        stuck.set()
    assert wait_for(lambda: len(writes) == 2)


def test_one_chat_gets_its_numbers_in_order():
    writes = []

    def write(_url, text):
        time.sleep(0.02 if text.startswith("1") else 0)
        writes.append(text)

    poster = GChatPoster(settings=settings, tell=lambda _t: None, write=write)
    for number in ("1", "2", "3"):
        poster.submit(number, slug="uber")

    assert wait_for(lambda: len(writes) == 3)
    assert writes == ["1 - d", "2 - d", "3 - d"]


def test_the_bots_own_browser_is_always_driven_from_one_thread():
    """Запасной путь (Chrome бота) привязан к потоку — там очередь остаётся одна."""
    threads = set()
    poster = GChatPoster(settings=settings, tell=lambda _t: None, line_of=lambda _url: "",
                         write=lambda _u, _t: threads.add(threading.get_ident()))
    poster.submit("1", slug="uber")
    poster.submit("2", slug="echo")
    poster.submit("3", slug="ch")

    assert wait_for(lambda: len(poster.recent) == 3)
    assert len(threads) == 1


PRESSED = {"message_id": 55, "reply_markup": {"inline_keyboard": [
    [{"text": "🔗 Открыть груз", "url": "https://x.test/1"}],
    [{"text": "💬 В G-chat", "callback_data": "gchat:uber:2219733"}]]}}


def test_after_sending_the_button_itself_says_so():
    said, marked = [], []
    poster = GChatPoster(settings=settings, tell=said.append, write=lambda _u, _t: None,
                         mark=lambda message_id, markup: marked.append((message_id, markup))
                         or True)

    poster.submit("2219733", slug="uber", message=PRESSED)

    assert wait_for(lambda: marked)
    message_id, markup = marked[0]
    assert message_id == 55
    link, button = markup["inline_keyboard"][0][0], markup["inline_keyboard"][1][0]
    assert link == PRESSED["reply_markup"]["inline_keyboard"][0][0], "остальные кнопки на месте"
    assert button["text"].startswith("✅ Отправлено") and button["callback_data"] == \
        "gchat:uber:2219733"
    assert PRESSED["reply_markup"]["inline_keyboard"][1][0]["text"] == "💬 В G-chat"
    time.sleep(0.05)
    assert said == [], "отдельное сообщение в чат уже ни к чему"


def test_a_button_that_cannot_change_is_reported_as_before():
    said = []
    poster = GChatPoster(settings=settings, tell=said.append, write=lambda _u, _t: None,
                         mark=lambda _id, _markup: False)

    poster.submit("2219733", slug="uber", message=PRESSED)

    assert wait_for(lambda: said)
    assert "«2219733 - d» отправлено" in said[0]


def test_a_failure_leaves_the_button_and_says_why():
    said, marked = [], []

    def write(_url, _text):
        raise GChatError("чат закрыт")

    poster = GChatPoster(settings=settings, tell=said.append, write=write,
                         mark=lambda *args: marked.append(args) or True)
    poster.submit("2219733", slug="uber", message=PRESSED)

    assert wait_for(lambda: said)
    assert "чат закрыт" in said[0] and marked == []


def test_a_load_just_shown_is_found_without_reading_the_feed():
    """Ссылка и маршрут — из памяти: лента на мегабайт читалась бы при каждом нажатии."""
    looked, writes = [], []
    own = GChatSettings.parse({"url": ROOM, "template": "{load_id} {link}"})
    poster = GChatPoster(settings=lambda: own, tell=lambda _t: None,
                         write=lambda _u, text: writes.append(text),
                         lookup=lambda *args: looked.append(args) or {})
    poster.remember("2219733", runner._gchat_details(UBER_LOAD))

    poster.submit("2219733", slug="uber")

    assert wait_for(lambda: writes)
    assert writes == [f"2219733 {UBER_LOAD.url}"] and looked == []


# ------------------------------------------------------------------ выбор чата

def test_choosing_a_chat_turns_the_button_on(search):
    saved = update(search, {"chats": {"uber": {"url": UBER}}})

    assert saved.url_for("uber") == UBER
    assert saved.offered_for("uber") and saved.offered_for("ch")


def test_the_button_can_still_be_switched_off(search):
    update(search, {"chats": {"uber": {"url": UBER}}})
    saved = update(search, {"boards": ["ch"]})

    assert not saved.offered_for("uber") and saved.url_for("uber") == UBER


def test_every_broker_is_listed_with_its_chat(search):
    update(search, {"chats": {"uber": {"url": UBER}}})

    assert gchat.brokers(search) == [
        {"slug": "ch", "name": "C.H. Robinson", "url": ROOM, "key": "COMMON12345", "own": False,
         "button": True},
        {"slug": "uber", "name": "Uber Freight", "url": UBER, "key": "UBERuber999", "own": True,
         "button": True},
        {"slug": "echo", "name": "Echo", "url": ROOM, "key": "COMMON12345", "own": False,
         "button": False}]


def test_only_brokers_with_a_button_have_their_chats_kept_open():
    chosen = GChatSettings.parse({"url": ROOM, "boards": ["uber", "ch"],
                                  "chats": {"uber": {"url": UBER}, "echo": {"url": ECHO}}})

    assert chosen.open_chats() == (UBER, ROOM)


class Inbox:
    def __init__(self):
        self.said = []
        self.edited = []

    def send(self, text, **_kwargs):
        self.said.append(text)

    def edit_buttons(self, message_id, markup):
        self.edited.append((message_id, markup))
        return True


def bot(search):
    return BotCommands(inbox=Inbox(), chat_id="-1", search_path=search,
                       status_path=search.with_name("status.json"))


def test_a_brokers_chat_is_set_from_telegram(search):
    commands = bot(search)

    commands._run(f"/gchat uber {UBER}")

    assert read_settings(search).url_for("uber") == UBER
    assert read_settings(search).url == ROOM, "общий чат на месте"
    assert "Uber" in commands.inbox.said[-1]


def test_a_brokers_chat_is_dropped_from_telegram(search):
    commands = bot(search)
    commands._run(f"/gchat убер {UBER}")

    commands._run("/gchat uber общий")

    assert read_settings(search).url_for("uber") == ROOM


def test_the_common_chat_is_set_as_before(search):
    bot(search)._run(f"/gchat {ECHO}")

    assert read_settings(search).url == ECHO


def test_the_extension_popup_gives_this_chat_to_a_broker(search, monkeypatch):
    monkeypatch.setattr(runner, "_GCHAT", None)

    class Config:
        search_config_path = search

    control = runner._gchat_control(Config(), Inbox())

    state = control({"type": "assign", "slug": "uber", "url": UBER, "on": True})
    assert read_settings(search).url_for("uber") == UBER
    assert {"slug": "uber", "name": "Uber Freight", "url": UBER, "key": "UBERuber999",
            "own": True, "button": True} in state["brokers"]

    control({"type": "assign", "slug": "uber", "url": UBER, "on": False})
    assert read_settings(search).url_for("uber") == ROOM
    with pytest.raises(ConfigError):
        control({"type": "assign", "slug": "uber", "url": "https://evil.test/room/AAAAAA",
                 "on": True})


# ------------------------------------------------------------------ чаты наготове

class Relay:
    def __init__(self):
        self.connected, self.tabs, self.problem, self.on_change = False, [], "", None
        self.kept = []

    def keep_ready(self, urls):
        self.kept.append(tuple(urls))


def test_chats_are_opened_as_soon_as_they_are_chosen(tmp_path):
    relay, chosen = Relay(), [GChatSettings.parse({"url": ROOM, "boards": ["ch"]})]
    keeper = ChatKeeper(relay, lambda: chosen[0], tmp_path / "gchat_state.json", every=0.02)
    keeper.start()
    try:
        assert wait_for(lambda: relay.kept == [(ROOM,)])
        chosen[0] = settings()
        assert wait_for(lambda: relay.kept[-1] == (ROOM, UBER, ECHO))
        time.sleep(0.1)
        assert len(relay.kept) == 2, "без перемен расширение не тревожим"
    finally:
        keeper.close()


def test_the_menu_learns_what_the_extension_sees(tmp_path):
    relay, path = Relay(), tmp_path / "gchat_state.json"
    keeper = ChatKeeper(relay, settings, path, every=10)
    assert relay.on_change is not None
    relay.connected = True
    relay.tabs = [{"key": "UBERuber999", "url": UBER, "title": "Mike", "state": "ready"}]
    relay.on_change()

    state = read_state(path)

    assert state["connected"] is True and state["tabs"] == relay.tabs
    assert read_state(path, now=time.time() + 300)["connected"] is False, "бот давно молчит"
    keeper.close()
    assert read_state(path)["connected"] is False, "бот остановлен"


def test_without_a_state_file_the_extension_is_offline(tmp_path):
    assert read_state(tmp_path / "нет.json") == {
        "connected": False, "tabs": [], "problem": "", "running": False, "seen_at": 0.0}


def test_an_extension_seen_before_is_not_called_missing(tmp_path):
    """Браузер закрыт или бот перезапущен — ставить расширение заново не просим."""
    relay, path = Relay(), tmp_path / "gchat_state.json"
    keeper = ChatKeeper(relay, settings, path, every=10)
    relay.connected = True
    relay.on_change()
    keeper.close()

    restarted = ChatKeeper(Relay(), settings, path, every=10)
    restarted.save()

    state = read_state(path)
    assert state["connected"] is False and state["running"] is True
    assert time.time() - state["seen_at"] < 60


def test_the_menu_page_gets_open_chats_and_brokers(search):
    state = search.with_name("gchat_state.json")
    state.write_text(json.dumps({"at": time.time(), "connected": True, "problem": "", "tabs": [
        {"key": "UBERuber999", "url": UBER, "title": "Mike", "state": "ready"}]}),
        encoding="utf-8")
    api = Api(search_path=search, status_path=search.with_name("status.json"), key="k")

    body = api.handle("GET", "/api/gchat", key="k").body

    assert body["extension"]["connected"] is True
    assert body["extension"]["tabs"][0]["title"] == "Mike"
    assert [broker["slug"] for broker in body["brokers"]] == ["ch", "uber", "echo"]


# ------------------------------------------------------------------ автоотправка — первой

class Config:
    seen_ttl_days = 7

    def __init__(self, path):
        self.search_config_path = path
        self.seen_store_path = path.with_name("seen_loads.json")


def test_the_brokers_chat_gets_the_number_before_telegram(search, monkeypatch):
    """Автоотправка включена — брокер видит номер, не дожидаясь уведомления вам."""
    update(search, {"chats": {"uber": {"url": UBER}}, "autosend": {"uber": True}})
    order = []

    class Poster:
        recent = []

        def submit(self, load_id, **_kwargs):
            order.append(("g-chat", load_id))

        def remember(self, *_args):
            return None

        def warm(self):
            return None

    class Notifier:
        def send(self, _text, **_kwargs):
            order.append(("telegram", "2219733"))

    monkeypatch.setattr(runner, "_GCHAT", Poster())
    monkeypatch.setattr(runner, "_AUTO_SENT", {})
    config = Config(search)
    post = runner._Post(config=config, notifier=Notifier(), rules=None,
                        names=frozenset({"Uber Freight"}), new_routes=(), send=True,
                        count_only=False)

    runner._send_new(post, runner._store_now(config), [UBER_LOAD], [UBER_LOAD], [], {})

    assert order == [("g-chat", "2219733"), ("telegram", "2219733")]


def test_while_telegram_is_down_the_broker_is_not_written_again(search, monkeypatch):
    update(search, {"chats": {"uber": {"url": UBER}}, "autosend": {"uber": True}})
    written = []

    class Poster:
        def submit(self, load_id, **_kwargs):
            written.append(load_id)

        def remember(self, *_args):
            return None

        def warm(self):
            return None

    class Broken:
        def send(self, _text, **_kwargs):
            raise RuntimeError("Telegram не отвечает")

    monkeypatch.setattr(runner, "_GCHAT", Poster())
    monkeypatch.setattr(runner, "_AUTO_SENT", {})
    config = Config(search)
    post = runner._Post(config=config, notifier=Broken(), rules=None,
                        names=frozenset({"Uber Freight"}), new_routes=(), send=True,
                        count_only=False)
    for _attempt in range(3):
        with pytest.raises(RuntimeError):
            runner._send_new(post, runner._store_now(config), [UBER_LOAD], [UBER_LOAD], [], {})

    assert written == ["2219733"]

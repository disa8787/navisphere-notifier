"""Автоотправка: каждый новый груз CH сам уходит в G-chat. По умолчанию выключена.

Включается переключателем в окошке расширения или командой /autosend. Удачные
автоотправки бот не пересказывает (груз и так пришёл уведомлением), ошибки — пишет.
"""

import json
import threading
import time
from contextlib import contextmanager

import pytest

from navisphere import runner
from navisphere.config import Config
from navisphere.gchat import (CH_CONTACT, CH_ONLINE, ECHO, GChatError, GChatPoster,
                              GChatSettings, read_settings, set_autosend)
from navisphere.loads import Load
from navisphere.menu import BotCommands
from navisphere.search_config import (ApiSettings, DomSettings, GraphQLSettings, Lane,
                                      SearchConfig, Sites)

ROOM = "https://chat.google.com/room/AAAAbbbb123"


@pytest.fixture
def search(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps({"sources": []}), encoding="utf-8")
    return path


# ------------------------------------------------------------------ настройка

ALL = frozenset({CH_CONTACT, CH_ONLINE, ECHO})


def test_autosend_is_off_by_default(search):
    assert GChatSettings().autosend == frozenset()
    assert read_settings(search).autosend == frozenset()
    assert GChatSettings.parse({"autosend": "yes"}).autosend == frozenset(), "включает только true"


def test_the_old_single_switch_meant_all_ch_loads():
    assert GChatSettings.parse({"autosend": True}).autosend == {CH_CONTACT, CH_ONLINE}


def test_each_kind_is_switched_on_its_own_with_a_snapshot(search):
    set_autosend(search, True, CH_CONTACT)
    set_autosend(search, True, ECHO)
    assert read_settings(search).autosend == {CH_CONTACT, ECHO}
    set_autosend(search, False, CH_CONTACT)
    assert read_settings(search).autosend == {ECHO}
    set_autosend(search, True)
    assert read_settings(search).autosend == ALL
    from navisphere import history

    assert history.entries(search)[0]["reason"] == "G-chat: автоотправка (все) включена"
    assert history.entries(search)[1]["reason"] == \
        "G-chat: автоотправка (CH — Contact CHR) выключена"


def test_contact_only_versus_contact_and_online():
    """«Пишет на обе вкладки или только на Contact CHR»."""
    contact = Load(load_id="1", source="ch", booking="Contact CHR")
    online = Load(load_id="2", source="ch", tag="Online only")
    echo = Load(load_id="3", source="echo")
    uber = Load(load_id="4", source="uber")

    only_contact = GChatSettings(autosend=frozenset({CH_CONTACT}))
    both = GChatSettings(autosend=frozenset({CH_CONTACT, CH_ONLINE}))
    with_echo = GChatSettings(autosend=frozenset({ECHO}))

    assert [only_contact.wants(load) for load in (contact, online, echo, uber)] == \
        [True, False, False, False]
    assert [both.wants(load) for load in (contact, online, echo, uber)] == \
        [True, True, False, False]
    assert [with_echo.wants(load) for load in (contact, online, echo, uber)] == \
        [False, False, True, False]


class Inbox:
    def __init__(self, text):
        self.updates = [{"update_id": 1, "message": {"chat": {"id": "-100500"}, "text": text}}]
        self.messages = []

    def updates_since(self, _offset, timeout_seconds=0):
        taken, self.updates = self.updates, []
        return taken

    def send(self, text, **_kwargs):
        self.messages.append(text)


@pytest.mark.parametrize("text, chosen", [
    ("/autosend вкл", ALL),
    ("/autosend contact вкл", {CH_CONTACT}),
    ("/autosend online on", {CH_ONLINE}),
    ("/autosend echo вкл", {ECHO}),
])
def test_the_autosend_command(search, text, chosen):
    inbox = Inbox(text)

    BotCommands(inbox=inbox, chat_id="-100500", search_path=search,
                status_path=search.with_name("status.json")).poll()

    assert read_settings(search).autosend == chosen
    assert "Автоотправка в G-chat: CH — Contact CHR" in inbox.messages[0]


def test_the_autosend_command_switches_everything_off(search):
    set_autosend(search, True)
    inbox = Inbox("/autosend выкл")

    BotCommands(inbox=inbox, chat_id="-100500", search_path=search,
                status_path=search.with_name("status.json")).poll()

    assert read_settings(search).autosend == frozenset()
    assert "✅" not in inbox.messages[0]


# ------------------------------------------------------------------ очередь: молча об удаче

def wait_for(condition, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def poster(said, writes, *, url=ROOM, fail=False):
    def write(link, text):
        writes.append(text)
        if fail:
            raise GChatError("расширение не ответило")

    return GChatPoster(settings=lambda: GChatSettings(url=url, autosend=ALL),
                       tell=said.append, write=write)


def test_a_successful_autosend_is_silent():
    said, writes = [], []
    poster(said, writes).submit("514873219", auto=True)

    assert wait_for(lambda: writes)
    time.sleep(0.1)
    assert writes == ["514873219 - d"] and said == []


def test_a_failed_autosend_is_reported():
    said, writes = [], []
    poster(said, writes, fail=True).submit("514873219", auto=True)

    assert wait_for(lambda: said)
    assert said[0].startswith("⚠️ Автоотправка G-chat: «514873219 - d» не отправил")


def test_without_a_chat_autosend_says_so_once():
    said, writes = [], []
    sender = poster(said, writes, url="")

    sender.submit("1", auto=True)
    sender.submit("2", auto=True)

    assert writes == [] and len(said) == 1 and "/gchat" in said[0]


# ------------------------------------------------------------------ в цикле опроса

def board(slug):
    return SearchConfig(mode="graphql", find_loads_url=f"https://{slug}.test/find",
                        lanes=(Lane(name="Dallas, TX → Mundelein, IL"),), api=ApiSettings(),
                        dom=DomSettings(), graphql=GraphQLSettings(url=f"https://{slug}.test/api",
                                                                   kind=slug),
                        name=slug.upper(), slug=slug, url_match=f"{slug}.test")


class Notifier:
    def __init__(self):
        self.sent = []

    def send(self, text, **_kwargs):
        self.sent.append(text)


class Recorder:
    def __init__(self):
        self.asked = []
        self.lock = threading.Lock()

    def submit(self, load_id, *, auto=False, **_kwargs):
        self.asked.append((load_id, auto))
        return ""


@pytest.fixture
def config(tmp_path, telegram_env):
    config = Config.load(tmp_path)
    config.seen_store_path.write_text('{"entries": {"старый": 5.0}}', encoding="utf-8")
    config.search_config_path.write_text(json.dumps({"sources": []}), encoding="utf-8")
    return config


@pytest.fixture
def cycle(monkeypatch):
    @contextmanager
    def session(_config, **_kwargs):
        yield (object(), [])

    loads = {"ch": [Load(load_id="514873219", lane="Dallas, TX → Mundelein, IL")],
             "uber": [Load(load_id="u-1", lane="Dallas, TX → Mundelein, IL")]}
    monkeypatch.setattr(runner, "open_session", session)
    monkeypatch.setattr(runner, "headers_for_site", lambda *_a: {})
    monkeypatch.setattr(runner, "_keep_tabs_for", lambda *_a: None)
    monkeypatch.setattr(runner, "SEND_PAUSE_SECONDS", 0)
    monkeypatch.setattr(runner, "_api_work",
                        lambda source, *_a, **_k: (lambda: list(loads[source.slug])))
    recorder = Recorder()
    monkeypatch.setattr(runner, "_GCHAT", recorder)
    return recorder


def test_with_autosend_on_every_new_ch_load_goes_to_gchat(config, cycle):
    set_autosend(config.search_config_path, True)

    runner.poll_once(config, Sites(sources=(board("ch"), board("uber"))), Notifier())

    assert cycle.asked == [("514873219", True)], "только CH и только автоматически"


def test_with_autosend_off_nothing_goes_by_itself(config, cycle):
    runner.poll_once(config, Sites(sources=(board("ch"), board("uber"))), Notifier())

    assert cycle.asked == []


def test_a_load_seen_before_is_not_sent_again(config, cycle):
    set_autosend(config.search_config_path, True)
    sites = Sites(sources=(board("ch"),))

    runner.poll_once(config, sites, Notifier())
    runner.poll_once(config, sites, Notifier())

    assert cycle.asked == [("514873219", True)]

"""Уведомления о грузах на компьютере — рядом с Telegram или вместо него.

Движок пишет каждый груз, предназначенный компьютеру, в ленту присланных с пометкой
`desktop`. Окно программы дочитывает новые строки ленты раз в секунду и показывает
уведомление Windows от значка у часов (`app/desktop_alerts.py`).
"""

import json

import pytest

from navisphere import notify_settings, runner
from navisphere.app.desktop_alerts import FeedTail, alert_of
from navisphere.loads import Load
from navisphere.notify_settings import NotifySettings

HOT = Load(load_id="1", source="ch", source_name="C.H. Robinson", origin="Dallas, TX (5 mi)",
           destination="Mundelein, IL", rate="$2,900", miles="967", pickup_date="Wed Nov 18",
           equipment="Van", hot=True, url="https://ch.test/1")
PLAIN = Load(load_id="2", source="uber", source_name="Uber Freight", origin="Laredo, TX",
             destination="Chicago, IL", rate="$1,800", miles="1300", url="https://uber.test/2")


# ------------------------------------------------------------------ настройки

def test_the_computer_gets_loads_by_default():
    settings = NotifySettings()

    assert settings.desktop_wants(HOT) and settings.desktop_wants(PLAIN)


def test_the_computer_can_take_only_hot_loads_or_none():
    assert NotifySettings(desktop_hot_only=True).desktop_wants(HOT)
    assert not NotifySettings(desktop_hot_only=True).desktop_wants(PLAIN)
    assert not NotifySettings(desktop=False).desktop_wants(HOT)


def test_the_menu_switches_the_computer(tmp_path):
    search = tmp_path / "search.json"
    search.write_text('{"sources": []}', encoding="utf-8")

    settings = notify_settings.update(search, {"desktop": False, "desktop_hot_only": True},
                                      may_edit_chats=False)

    assert settings.desktop is False and settings.desktop_hot_only is True
    assert notify_settings.read_settings(search).as_dict()["desktop"] is False


# ------------------------------------------------------------------ движок

class Chat:
    def __init__(self):
        self.sent = []

    def send(self, text, **_kwargs):
        self.sent.append(text)


def deliver(tmp_path, monkeypatch, notify: NotifySettings, loads):
    from navisphere.config import Config

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1:a")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    config = Config.load(tmp_path)
    monkeypatch.setattr(runner, "read_notify", lambda _path: notify)
    monkeypatch.setattr(runner, "SEND_PAUSE_SECONDS", 0)
    chat = Chat()
    post = runner._Post(config=config, notifier=chat, rules=None)
    runner._send_new(post, runner._store_now(config), list(loads), list(loads), [], {})
    feed = config.seen_store_path.with_name("recent_loads.jsonl")
    lines = feed.read_text(encoding="utf-8").splitlines() if feed.exists() else []
    return chat, [json.loads(line) for line in lines]


def test_loads_for_the_computer_reach_the_feed_with_a_mark(tmp_path, monkeypatch):
    chat, feed = deliver(tmp_path, monkeypatch, NotifySettings(desktop_hot_only=True),
                         [HOT, PLAIN])

    assert len(chat.sent) == 2
    assert [(item["load_id"], item["desktop"]) for item in feed] == [("1", True), ("2", False)]


def test_with_telegram_off_the_computer_still_gets_loads(tmp_path, monkeypatch):
    chat, feed = deliver(tmp_path, monkeypatch, NotifySettings(main=False), [HOT])

    assert chat.sent == []
    assert [item["load_id"] for item in feed] == ["1"] and feed[0]["desktop"] is True


def test_with_both_off_nothing_reaches_the_feed(tmp_path, monkeypatch):
    chat, feed = deliver(tmp_path, monkeypatch, NotifySettings(main=False, desktop=False), [HOT])

    assert chat.sent == [] and feed == []


# ------------------------------------------------------------------ окно

def entry(load_id, desktop=True, **extra):
    return {"at": 1.0, "board": "C.H. Robinson", "load_id": load_id, "origin": "Dallas, TX (5 mi)",
            "destination": "Mundelein, IL", "rate": "$2,900", "rpm": 3.0, "miles": "967",
            "pickup": "Wed Nov 18", "equipment": "Van", "hot": False, "why": "new",
            "url": f"https://ch.test/{load_id}", "desktop": desktop, **extra}


def append(path, *items):
    with path.open("a", encoding="utf-8") as handle:
        for item in items:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")


def test_the_window_reads_only_what_was_added_after_it_started(tmp_path):
    feed = tmp_path / "recent_loads.jsonl"
    append(feed, entry("old"))
    tail = FeedTail(feed)

    assert tail.new_entries() == [], "старое при запуске не всплывает"
    append(feed, entry("1"), entry("2"))
    assert [item["load_id"] for item in tail.new_entries()] == ["1", "2"]
    assert tail.new_entries() == []


def test_a_half_written_line_waits_for_its_end(tmp_path):
    feed = tmp_path / "recent_loads.jsonl"
    feed.write_text("", encoding="utf-8")
    tail = FeedTail(feed)
    tail.new_entries()
    with feed.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry("1"))[:20])

    assert tail.new_entries() == []
    with feed.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry("1"))[20:] + "\n")
    assert [item["load_id"] for item in tail.new_entries()] == ["1"]


def test_a_trimmed_feed_does_not_replay_old_loads(tmp_path):
    feed = tmp_path / "recent_loads.jsonl"
    append(feed, *(entry(str(n)) for n in range(5)))
    tail = FeedTail(feed)
    tail.new_entries()
    feed.write_text(json.dumps(entry("4")) + "\n", encoding="utf-8")   # лента обрезана

    assert tail.new_entries() == []
    append(feed, entry("5"))
    assert [item["load_id"] for item in tail.new_entries()] == ["5"]


def test_one_load_is_one_clear_notification():
    alert = alert_of([entry("1", hot=True)])

    assert alert.title == "🔥 CH · Dallas, TX → Mundelein, IL"
    assert alert.text == "$2,900 · $3.00/mi · 967 mi · Wed Nov 18 · Van"
    assert alert.url == "https://ch.test/1"


def test_a_returned_load_says_so():
    alert = alert_of([entry("1", why="again")])

    assert alert.title.startswith("♻️")


def test_several_loads_are_one_notification():
    alert = alert_of([entry(str(n)) for n in range(5)] + [entry("x", desktop=False)])

    assert alert.title == "5 новых грузов"
    assert alert.text.count("\n") == 3 and alert.text.endswith("…и ещё 2")
    assert alert.url == "https://ch.test/0"


def test_nothing_for_the_computer_is_no_notification():
    assert alert_of([entry("1", desktop=False)]) is None
    assert alert_of([]) is None


@pytest.mark.parametrize("count, word", [(2, "новых груза"), (5, "новых грузов"),
                                         (21, "новый груз"), (11, "новых грузов")])
def test_counts_read_right(count, word):
    assert alert_of([entry(str(n)) for n in range(count)]).title == f"{count} {word}"


def test_long_text_fits_windows_limits():
    alert = alert_of([entry("1", origin="A" * 120, destination="B" * 120, rate="$" + "9" * 300)])

    assert len(alert.title) <= 63 and len(alert.text) <= 255

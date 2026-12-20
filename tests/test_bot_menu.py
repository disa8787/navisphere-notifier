"""Команды бота в чате: меню, статус, быстрое добавление направления."""

import json

import pytest

from navisphere.inbox import Inbox
from navisphere.menu import BotCommands, menu_message


class FakeNotifier:
    """Телеграм, который помнит отправленное и отдаёт заготовленные сообщения."""

    def __init__(self, updates=()):
        self.sent = []
        self.batches = [list(batch) for batch in updates]

    def send(self, text, **kwargs):
        self.sent.append({"text": text, **kwargs})

    def updates_since(self, offset, timeout_seconds=0):
        return self.batches.pop(0) if self.batches else []


def message(text, update_id=1, chat_id="-100500"):
    return {"update_id": update_id,
            "message": {"text": text, "chat": {"id": chat_id}}}


@pytest.fixture
def search_file(tmp_path):
    path = tmp_path / "search.json"
    path.write_text(json.dumps({"sources": [
        {"name": "C.H. Robinson", "slug": "ch", "url_match": "navispherecarrier.com",
         "mode": "dom", "find_loads_url": "https://www.navispherecarrier.com/find-loads",
         "dom": {"row_selector": "tr", "field_selectors": {"origin": ".o"}},
         "lanes": [{"name": "Mundelein → Dallas", "url": "https://x/?originCity=Mundelein"}]},
    ]}, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def status_file(tmp_path):
    path = tmp_path / "status.json"
    path.write_text(json.dumps({
        "at": 1760000000.0, "total": 242, "new": 2, "sent": 2, "failed": [],
        "by_source": {"C.H. Robinson": 35, "Arrive Logistics": 0},
        "mode": "Только Contact CHR", "next_poll_seconds": 50,
    }), encoding="utf-8")
    return path


def commands(notifier, search_file, status_file, **kwargs):
    kwargs.setdefault("menu_url", "http://127.0.0.1:8765/?key=abc")
    kwargs.setdefault("public_url", "")
    return BotCommands(inbox=Inbox(notifier), chat_id="-100500",
                       search_path=search_file, status_path=status_file, **kwargs)


# ------------------------------------------------------------------- кнопка

def test_the_menu_button_opens_a_mini_app_when_there_is_a_public_address():
    text, markup = menu_message("http://127.0.0.1:8765/?key=abc",
                                "https://bot.example.com/?key=abc")

    button = markup["inline_keyboard"][0][0]
    assert button["web_app"]["url"] == "https://bot.example.com/?key=abc"
    assert "меню" in text.lower()


def test_without_a_public_address_the_link_is_local():
    text, markup = menu_message("http://127.0.0.1:8765/?key=abc", "")

    assert markup is None, "кнопку с localhost Telegram не покажет"
    assert "http://127.0.0.1:8765/?key=abc" in text
    assert "компьютере" in text


# ------------------------------------------------------------------ команды

def test_menu_command_sends_the_menu(search_file, status_file):
    notifier = FakeNotifier([[message("/menu")]])
    bot = commands(notifier, search_file, status_file,
                   public_url="https://bot.example.com/?key=abc")

    assert bot.poll() == 1
    assert notifier.sent[0]["reply_markup"]["inline_keyboard"][0][0]["web_app"]


def test_status_command_tells_what_happened(search_file, status_file):
    notifier = FakeNotifier([[message("/status")]])

    commands(notifier, search_file, status_file).poll()

    text = notifier.sent[0]["text"]
    assert "242" in text
    assert "C.H. Robinson" in text and "35" in text
    assert "Arrive Logistics" in text and "0" in text


def test_lanes_command_lists_directions(search_file, status_file):
    notifier = FakeNotifier([[message("/lanes")]])

    commands(notifier, search_file, status_file).poll()

    assert "Mundelein → Dallas" in notifier.sent[0]["text"]


def test_add_command_adds_a_lane(search_file, status_file):
    notifier = FakeNotifier([[message(
        "/add https://www.navispherecarrier.com/find-loads?originCity=Joliet")]])

    commands(notifier, search_file, status_file).poll()

    data = json.loads(search_file.read_text(encoding="utf-8"))
    assert len(data["sources"][0]["lanes"]) == 2
    assert "добавил" in notifier.sent[0]["text"].lower()


def test_add_with_a_bad_link_explains(search_file, status_file):
    notifier = FakeNotifier([[message("/add https://example.com/x")]])

    commands(notifier, search_file, status_file).poll()

    assert "не знаю" in notifier.sent[0]["text"]


def test_the_bot_answers_a_bare_slash_command_with_help(search_file, status_file):
    notifier = FakeNotifier([[message("/help")]])

    commands(notifier, search_file, status_file).poll()

    text = notifier.sent[0]["text"]
    assert "/menu" in text and "/status" in text


def test_messages_from_other_chats_are_ignored(search_file, status_file):
    notifier = FakeNotifier([[message("/menu", chat_id="-999")]])

    assert commands(notifier, search_file, status_file).poll() == 0
    assert notifier.sent == []


def test_a_code_goes_to_the_board_that_asked(search_file, status_file):
    """Код для входа — обычное сообщение: это не команда, а ответ бирже."""
    from navisphere import signin

    signin.forget()
    signin.DESK.expect("arrive", "Arrive")
    notifier = FakeNotifier([[message("123456")]])

    assert commands(notifier, search_file, status_file).poll() == 0, "не команда"
    assert signin.DESK.take("arrive") == "123456"
    assert "Arrive" in notifier.sent[-1]["text"]
    signin.forget()


def test_a_code_nobody_asked_for_is_explained(search_file, status_file):
    from navisphere import signin

    signin.forget()
    notifier = FakeNotifier([[message("123456")]])

    commands(notifier, search_file, status_file).poll()

    assert "не ждёт" in notifier.sent[-1]["text"]


def test_ordinary_chatter_is_left_alone(search_file, status_file):
    notifier = FakeNotifier([[message("спасибо")]])

    assert commands(notifier, search_file, status_file).poll() == 0
    assert notifier.sent == []


def test_telegram_trouble_does_not_raise(search_file, status_file):
    class Broken(FakeNotifier):
        def updates_since(self, offset, timeout_seconds=0):
            raise RuntimeError("нет сети")

    assert commands(Broken(), search_file, status_file).poll() == 0


# -------------------------------------------------------------- общая почта

def test_the_inbox_moves_the_offset_forward():
    notifier = FakeNotifier([[message("первое", update_id=5)],
                             [message("второе", update_id=6)]])
    inbox = Inbox(notifier)

    first = inbox.updates_since(0)
    second = inbox.updates_since(0)

    assert first[0]["update_id"] == 5
    assert second[0]["update_id"] == 6


def test_the_inbox_sends_through(search_file):
    notifier = FakeNotifier()

    Inbox(notifier).send("привет")

    assert notifier.sent[0]["text"] == "привет"


def test_buttons_go_with_the_message(monkeypatch):
    """Кнопка должна уехать в Telegram вместе с текстом, а не отдельно."""
    from navisphere.telegram import TelegramNotifier

    sent = []

    class FakeResponse:
        status_code = 200
        ok = True

        @staticmethod
        def json():
            return {"ok": True}

    class FakeSession:
        def post(self, url, json=None, timeout=0):
            sent.append(json)
            return FakeResponse()

    notifier = TelegramNotifier(token="123:abc", chat_id="-100500", session=FakeSession())
    markup = {"inline_keyboard": [[{"text": "Открыть", "web_app": {"url": "https://x"}}]]}

    notifier.send("Меню бота", reply_markup=markup)

    assert sent[0]["reply_markup"] == markup


# --------------------------------------- кнопка меню в самом окне Telegram

def test_the_chat_menu_button_is_set():
    """Кнопка рядом с полем ввода — самый короткий путь к меню."""
    from navisphere.telegram import TelegramNotifier

    sent = []

    class FakeResponse:
        status_code = 200
        ok = True

        @staticmethod
        def json():
            return {"ok": True}

    class FakeSession:
        def post(self, url, json=None, timeout=0):
            sent.append((url.rsplit("/", 1)[-1], json))
            return FakeResponse()

    notifier = TelegramNotifier(token="123:abc", chat_id="-100500", session=FakeSession())

    assert notifier.set_menu_button("https://x.trycloudflare.com/?key=abc", "Грузы") is True

    method, payload = sent[0]
    assert method == "setChatMenuButton"
    assert payload["menu_button"]["type"] == "web_app"
    assert payload["menu_button"]["web_app"]["url"] == "https://x.trycloudflare.com/?key=abc"
    assert payload["menu_button"]["text"] == "Грузы"


def test_the_button_is_not_set_without_https():
    from navisphere.telegram import TelegramNotifier

    class Loud:
        def post(self, *_args, **_kwargs):
            raise AssertionError("по http Telegram кнопку не примет")

    notifier = TelegramNotifier(token="123:abc", chat_id="-100500", session=Loud())

    assert notifier.set_menu_button("http://127.0.0.1:8765/?key=abc") is False


def test_the_button_is_dropped_while_there_is_no_address():
    """Пока адреса наружу нет, кнопка не должна вести в никуда."""
    from navisphere.telegram import TelegramNotifier

    sent = []

    class FakeResponse:
        status_code = 200
        ok = True

        @staticmethod
        def json():
            return {"ok": True}

    class FakeSession:
        def post(self, url, json=None, timeout=0):
            sent.append((url.rsplit("/", 1)[-1], json))
            return FakeResponse()

    notifier = TelegramNotifier(token="123:abc", chat_id="-100500", session=FakeSession())

    assert notifier.drop_menu_button() is True
    method, payload = sent[0]
    assert method == "setChatMenuButton"
    assert payload["menu_button"] == {"type": "commands"}


# ------------------------------------------------- маршрут городами из чата

def test_a_route_written_in_the_chat_is_queued(search_file, status_file):
    from navisphere.routes import pending

    notifier = FakeNotifier([[message("Joliet, IL - Laredo, TX")]])

    commands(notifier, search_file, status_file).poll()

    queue = search_file.with_name("routes.json")
    assert pending(queue) == [{"origin": "Joliet, IL", "destination": "Laredo, TX"}]
    assert "Joliet, IL → Laredo, TX" in notifier.sent[-1]["text"]


def test_add_takes_cities_too(search_file, status_file):
    from navisphere.routes import pending

    notifier = FakeNotifier([[message("/add Chicago, IL → Dallas, TX")]])

    commands(notifier, search_file, status_file).poll()

    assert pending(search_file.with_name("routes.json"))[0]["origin"] == "Chicago, IL"


# ------------------------------------------------------------------ /log

def test_log_shows_recent_problems_and_attaches_the_journal(search_file, status_file, tmp_path):
    import logging

    from navisphere import journal

    journal.reset()
    journal.attach(tmp_path / "logs")
    logging.getLogger("navisphere.test").warning("CH не пускает: key=SECRETKEY99999")
    files = []

    class WithFiles(FakeNotifier):
        def send_document(self, filename, content, **kwargs):
            files.append((filename, content.decode("utf-8")))

    notifier = WithFiles([[message("/log")]])
    try:
        commands(notifier, search_file, status_file).poll()
    finally:
        journal.reset()

    assert "CH не пускает" in notifier.sent[-1]["text"]
    assert "SECRETKEY99999" not in notifier.sent[-1]["text"]
    assert files and "CH не пускает" in files[0][1]
    assert "SECRETKEY99999" not in files[0][1]


def test_log_without_problems_says_so(search_file, status_file):
    from navisphere import journal

    journal.reset()
    notifier = FakeNotifier([[message("/log")]])

    commands(notifier, search_file, status_file).poll()

    assert "нет" in notifier.sent[-1]["text"].lower()

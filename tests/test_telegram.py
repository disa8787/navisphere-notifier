import pytest
import requests

from navisphere.errors import TelegramError

from navisphere.telegram import MAX_MESSAGE_CHARS, TelegramNotifier, escape, split_message


class FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {"ok": True}
        self.text = text

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, json=None, timeout=None):
        self.calls.append({"url": url, "json": json})
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def test_escape_neutralises_html():
    assert escape("<b>&") == "&lt;b&gt;&amp;"
    assert escape(None) == ""


def test_split_message_keeps_short_text_intact():
    assert split_message("привет") == ["привет"]


def test_split_message_breaks_on_line_boundaries():
    text = "\n".join(["строка " + str(i) for i in range(2000)])
    chunks = split_message(text)

    assert len(chunks) > 1
    assert all(len(chunk) <= MAX_MESSAGE_CHARS for chunk in chunks)
    assert "".join(chunks).replace("\n", "") == text.replace("\n", "")


def test_split_message_hard_splits_a_single_long_line():
    chunks = split_message("x" * (MAX_MESSAGE_CHARS * 2 + 5))
    assert all(len(chunk) <= MAX_MESSAGE_CHARS for chunk in chunks)


def test_send_posts_to_send_message():
    session = FakeSession([FakeResponse()])
    TelegramNotifier("tok", "42", session).send("привет")

    assert session.calls[0]["url"].endswith("/bottok/sendMessage")
    assert session.calls[0]["json"]["chat_id"] == "42"
    assert session.calls[0]["json"]["parse_mode"] == "HTML"


def test_send_retries_after_network_error():
    session = FakeSession([requests.ConnectionError("нет сети"), FakeResponse()])
    TelegramNotifier("tok", "42", session).send("привет")
    assert len(session.calls) == 2


def test_send_retries_after_rate_limit(monkeypatch):
    monkeypatch.setattr("navisphere.telegram.time.sleep", lambda _s: None)
    session = FakeSession([
        FakeResponse(429, {"parameters": {"retry_after": 1}}),
        FakeResponse(),
    ])
    TelegramNotifier("tok", "42", session).send("привет")
    assert len(session.calls) == 2


def test_send_raises_on_client_error():
    session = FakeSession([FakeResponse(400, {"ok": False}, text="chat not found")])
    with pytest.raises(TelegramError, match="chat not found"):
        TelegramNotifier("tok", "42", session).send("привет")


def test_send_gives_up_after_max_attempts(monkeypatch):
    monkeypatch.setattr("navisphere.telegram.time.sleep", lambda _s: None)
    session = FakeSession([FakeResponse(500) for _ in range(3)])
    with pytest.raises(TelegramError, match="не удалось отправить"):
        TelegramNotifier("tok", "42", session).send("привет")


def test_token_stays_out_of_repr():
    """repr не должен светить токен: он попадает в трейсбеки и логи."""
    text = repr(TelegramNotifier("SECRET-TOKEN", "42"))
    assert "SECRET-TOKEN" not in text
    assert "42" in text


def test_discover_chats_collects_unique_chats():
    payload = {"result": [
        {"message": {"chat": {"id": -100500, "type": "group", "title": "Грузы"}}},
        {"message": {"chat": {"id": -100500, "type": "group", "title": "Грузы"}}},
        {"my_chat_member": {"chat": {"id": 777, "type": "private", "first_name": "Иван"}}},
    ]}
    session = FakeSession([FakeResponse(payload=payload)])

    chats = TelegramNotifier("tok", "0", session).discover_chats()

    assert {chat["chat_id"] for chat in chats} == {"-100500", "777"}
    assert session.calls[0]["url"].endswith("/getUpdates")


def test_discover_chats_survives_empty_updates():
    session = FakeSession([FakeResponse(payload={"result": []})])
    assert TelegramNotifier("tok", "0", session).discover_chats() == []


# ------------------------------------- долгое ожидание ответа из чата

def test_waiting_for_replies_outlives_telegram_hold(monkeypatch):
    """Telegram держит запрос открытым `timeout` секунд — обрывать раньше нельзя.

    Раньше соединение рвалось через 20 секунд при ожидании в 25, и ответ с
    кодом входа не доходил никогда.
    """
    from navisphere.telegram import TelegramNotifier

    seen = {}

    class FakeResponse:
        status_code = 200
        ok = True

        @staticmethod
        def json():
            return {"ok": True, "result": []}

    class FakeSession:
        def post(self, url, json=None, timeout=0):
            seen["timeout"] = timeout
            return FakeResponse()

    notifier = TelegramNotifier(token="1:a", chat_id="1", session=FakeSession())
    notifier.updates_since(5, timeout_seconds=25)

    assert seen["timeout"] > 25, "сетевой таймаут должен пережить ожидание Telegram"


def test_plain_sends_keep_a_short_timeout(monkeypatch):
    from navisphere.telegram import SEND_TIMEOUT_SECONDS, TelegramNotifier

    seen = {}

    class FakeResponse:
        status_code = 200
        ok = True

        @staticmethod
        def json():
            return {"ok": True}

    class FakeSession:
        def post(self, url, json=None, timeout=0):
            seen["timeout"] = timeout
            return FakeResponse()

    TelegramNotifier(token="1:a", chat_id="1", session=FakeSession()).send("привет")

    assert seen["timeout"] == SEND_TIMEOUT_SECONDS


# ------------------------------------------------------------ файлы в чат

def test_a_document_is_sent_as_a_file():
    sent = {}

    class Session:
        def post(self, url, data=None, files=None, timeout=None, json=None):
            sent.update(url=url, data=data, files=files)

            class Answer:
                ok = True
                status_code = 200

                def json(self):
                    return {"ok": True}

            return Answer()

    notifier = TelegramNotifier(token="123:abc", chat_id="42", session=Session())

    notifier.send_document("отчёт.txt", "текст".encode("utf-8"), caption="Сбой")

    assert sent["url"].endswith("/sendDocument")
    assert sent["data"]["chat_id"] == "42" and sent["data"]["caption"] == "Сбой"
    name, content = sent["files"]["document"][:2]
    assert name == "отчёт.txt" and content == "текст".encode("utf-8")


def test_edit_changes_the_message_in_place():
    session = FakeSession([FakeResponse()])
    TelegramNotifier("tok", "42", session).edit(77, "экран", reply_markup={"inline_keyboard": []})

    call = session.calls[0]
    assert call["url"].endswith("/editMessageText")
    assert call["json"]["message_id"] == 77 and call["json"]["parse_mode"] == "HTML"


def test_editing_to_the_same_screen_is_not_an_error():
    session = FakeSession([FakeResponse(400, {"ok": False},
                                        text="Bad Request: message is not modified")])

    TelegramNotifier("tok", "42", session).edit(77, "тот же экран")


def test_commands_are_registered_for_the_slash_menu():
    session = FakeSession([FakeResponse()])

    assert TelegramNotifier("tok", "42", session).set_commands([("lanes", "маршруты")])
    assert session.calls[0]["json"]["commands"] == [{"command": "lanes",
                                                     "description": "маршруты"}]

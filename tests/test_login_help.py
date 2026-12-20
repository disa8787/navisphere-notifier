"""Помощь со входом: код приходит от человека в Telegram.

Бот не добывает код и не обходит проверку — он сообщает, что сайт её просит, и
переносит в поле то, что человек прислал сам. Капчу бот не трогает вовсе.
"""

from navisphere.login_help import (ASKED_CODE, NEEDS_PERSON, request_code,
                                  assist_login)
from navisphere.search_config import LoginSettings


class FakeLocator:
    def __init__(self, page, selector, count=1):
        self.page = page
        self.selector = selector
        self._count = count

    @property
    def first(self):
        return self

    def count(self):
        return self._count

    def is_visible(self, **_kwargs):
        return self._count > 0

    def fill(self, value, **_kwargs):
        self.page.filled.append((self.selector, value))

    def click(self, **_kwargs):
        self.page.clicked.append(self.selector)

    def press(self, key, **_kwargs):
        self.page.clicked.append(f"{self.selector}:{key}")


class FakePage:
    def __init__(self, visible=(), url="https://site.test/login"):
        self.url = url
        self.visible = set(visible)
        self.filled = []
        self.clicked = []
        self.waited = 0

    def locator(self, selector):
        return FakeLocator(self, selector, count=1 if selector in self.visible else 0)

    def wait_for_timeout(self, ms):
        self.waited += ms


class FakeAsker:
    def __init__(self, answer=None):
        self.answer = answer
        self.questions = []

    def ask(self, text):
        self.questions.append(text)
        return self.answer


SETTINGS = LoginSettings(code_field="#code", submit="#next",
                         captcha=".captcha", signed_in="#board")


def test_code_from_the_chat_is_typed_in():
    page = FakePage(visible={"#code", "#next"})
    asker = FakeAsker("123456")

    helped = assist_login(page, SETTINGS, asker, site="Arrive")

    assert helped is True
    assert page.filled == [("#code", "123456")]
    assert page.clicked == ["#next"]
    assert "Arrive" in asker.questions[0]
    assert "код" in asker.questions[0].lower()


def test_the_code_is_cleaned_up():
    """Человек пишет «код 44 55 66» — в поле должно уйти только число."""
    page = FakePage(visible={"#code", "#next"})

    assist_login(page, SETTINGS, FakeAsker("код 44 55 66"), site="Arrive")

    assert page.filled == [("#code", "445566")]


def test_silence_leaves_the_page_alone():
    page = FakePage(visible={"#code", "#next"})

    helped = assist_login(page, SETTINGS, FakeAsker(None), site="Arrive")

    assert helped is False
    assert page.filled == [] and page.clicked == []


def test_a_non_code_answer_is_not_typed():
    """Случайное сообщение в чат не должно улететь в поле входа."""
    page = FakePage(visible={"#code", "#next"})

    helped = assist_login(page, SETTINGS, FakeAsker("щас гляну"), site="Arrive")

    assert helped is False
    assert page.filled == []


def test_captcha_is_never_solved_by_the_bot():
    page = FakePage(visible={".captcha", "#code"})
    asker = FakeAsker("123456")

    helped = assist_login(page, SETTINGS, asker, site="Arrive")

    assert helped is False
    assert page.filled == [], "капчу бот не трогает"
    assert "капч" in asker.questions[0].lower()
    assert "браузер" in asker.questions[0].lower()


def test_without_a_code_field_the_bot_only_reports():
    page = FakePage(visible={"#login", "#password"})
    asker = FakeAsker("что-то")

    helped = assist_login(page, SETTINGS, asker, site="Arrive")

    assert helped is False
    assert page.filled == []
    assert "войдите" in asker.questions[0].lower()


def test_submit_by_enter_when_there_is_no_button():
    page = FakePage(visible={"#code"})

    assist_login(page, LoginSettings(code_field="#code", submit=""), FakeAsker("123456"),
                 site="Arrive")

    assert page.clicked == ["#code:Enter"]


def test_without_settings_the_bot_still_reports():
    """Страница входа не описана — на неё не лезем, но сказать человеку обязаны."""
    page = FakePage(visible={"#code"})
    asker = FakeAsker("123456")

    assert assist_login(page, LoginSettings(), asker, site="Arrive") is False
    assert page.filled == [] and page.clicked == []
    assert "войдите" in asker.questions[0].lower()


# ------------------------------------------- бот сам просит прислать код

def test_the_bot_asks_the_site_to_send_the_code():
    """Сначала нажать «отправить код», потом спрашивать его в чате."""
    page = FakePage(visible={"#send", "#code", "#next"})
    asker = FakeAsker("123456")
    settings = LoginSettings(code_field="#code", submit="#next", send_code="#send")

    helped = assist_login(page, settings, asker, site="Uber")

    assert page.clicked[0] == "#send", "код запросили до того, как спросили человека"
    assert page.filled == [("#code", "123456")]
    assert helped is True


def test_the_code_is_asked_even_if_there_is_no_send_button():
    page = FakePage(visible={"#code", "#next"})
    settings = LoginSettings(code_field="#code", submit="#next", send_code="#send")

    assert assist_login(page, settings, FakeAsker("123456"), site="Uber") is True


def test_the_chosen_way_is_clicked_first():
    """Если сайт спрашивает, куда слать код, выбираем заданный способ."""
    page = FakePage(visible={"#sms", "#send", "#code", "#next"})
    settings = LoginSettings(code_field="#code", submit="#next",
                             send_code="#send", code_channel="#sms")

    assist_login(page, settings, FakeAsker("123456"), site="Uber")

    assert page.clicked[:2] == ["#sms", "#send"]


def test_the_message_says_where_the_code_went():
    page = FakePage(visible={"#send", "#code", "#next"})
    asker = FakeAsker("123456")
    settings = LoginSettings(code_field="#code", submit="#next", send_code="#send",
                             code_hint="на телефон")

    assist_login(page, settings, asker, site="Uber")

    assert "на телефон" in asker.questions[0]


# ------------------------------- сообщения без вопроса не держат цикл

class CountingAsker(FakeAsker):
    def __init__(self, answer=None):
        super().__init__(answer)
        self.told = []

    def tell(self, text):
        self.told.append(text)


def test_a_manual_login_note_does_not_wait_for_an_answer():
    """«Войдите вручную» — это сообщение, а не вопрос: ждать ответа незачем."""
    page = FakePage(visible={"#login"})
    asker = CountingAsker("что-то")

    assist_login(page, SETTINGS, asker, site="Arrive")

    assert asker.questions == [], "ответа не ждём"
    assert "войдите" in asker.told[0].lower()


def test_a_captcha_note_does_not_wait_either():
    page = FakePage(visible={".captcha", "#code"})
    asker = CountingAsker("123456")

    assist_login(page, SETTINGS, asker, site="Arrive")

    assert asker.questions == []
    assert "капч" in asker.told[0].lower()


def test_a_code_request_still_waits():
    page = FakePage(visible={"#code", "#next"})
    asker = CountingAsker("123456")

    assert assist_login(page, SETTINGS, asker, site="Arrive") is True
    assert len(asker.questions) == 1


class TypedLocator(FakeLocator):
    """Поле с типом: у Okta пароль и код зовутся одинаково, различает только тип."""

    def get_attribute(self, name, **_kwargs):
        return self.page.field_type if name == "type" else None


class TypedPage(FakePage):
    field_type = "password"

    def locator(self, selector):
        return TypedLocator(self, selector, count=1 if selector in self.visible else 0)


def test_a_password_field_is_not_asked_as_a_code():
    """Форма входа Okta — не запрос кода: в чат не просим код, которого нет."""
    told = []
    page = TypedPage(visible={"#code"})

    outcome = request_code(page, SETTINGS, told.append, site="Arrive")

    assert outcome == NEEDS_PERSON
    assert "полный вход" in told[0] and "код" not in told[0].split("вход")[0]


def test_a_real_code_field_is_still_asked():
    told = []
    page = TypedPage(visible={"#code"})
    page.field_type = "text"

    assert request_code(page, SETTINGS, told.append, site="Arrive") == ASKED_CODE
    assert "одноразовый код" in told[0]

"""Автовход: нажать «Войти» с паролем, который подставил сам браузер, — и ничего больше."""

import json
from types import SimpleNamespace

import pytest

from navisphere import autologin
from navisphere.autologin import (ATTEMPT_EVERY_SECONDS, BLOCKED, FIRST_STEP, GAVE_UP, HANDLED,
                                  MAX_FAILED_ATTEMPTS, NOT_FILLED, PASSWORD, PRESSED,
                                  RELOAD_EVERY_SECONDS, SUBMIT, TOO_SOON, WAITING,
                                  IDENTIFIER, PRESS_GRACE_SECONDS, attempt, signed_in)
from navisphere.search_config import LoginSettings

SOURCE = SimpleNamespace(slug="arrive", name="Arrive",
                         login=LoginSettings(code_field="#code", captcha="#captcha"))
START = 1_000_000.0


class Field:
    def __init__(self, page, selector, *, visible_only=False):
        self.page, self.selector = page, selector
        self.visible_only = visible_only
        self.first = self

    def filter(self, *, visible=None):
        return Field(self.page, self.selector, visible_only=bool(visible))

    def count(self):
        if self.visible_only and self.selector in self.page.hidden:
            return 0
        return 1 if self.selector in self.page.present else 0

    def evaluate(self, _script):
        return self.selector in self.page.filled

    def get_attribute(self, name):
        return self.page.code_type if name == "type" else None

    def is_checked(self):
        return False

    def check(self, **_kwargs):
        self.page.ticked = True

    def locator(self, selector):
        """Внутри поля — например, его форма и её кнопка: `поле >> форма >> кнопка`."""
        return Field(self.page, f"{self.selector} >> {selector}")

    def click(self, **_kwargs):
        self.page.clicks.append(self.selector)
        if self.page.after_click:
            self.page.after_click(self.page)

    def press(self, key, **_kwargs):
        self.page.clicks.append(f"{key}:{self.selector}")
        if self.page.after_click:
            self.page.after_click(self.page)

    def fill(self, *_args, **_kwargs):
        pytest.fail("бот не вводит ничего в поля входа")

    def type(self, *_args, **_kwargs):
        pytest.fail("бот не вводит ничего в поля входа")


class Page:
    def __init__(self, present=(PASSWORD, SUBMIT), filled=(PASSWORD,), code_type="text",
                 hidden=(), after_click=None):
        self.present = set(present)
        self.filled = set(filled)
        # Есть в разметке, но не видно (у Auth0 на странице email — скрытое поле пароля).
        self.hidden = set(hidden)
        self.after_click = after_click
        self.code_type = code_type
        self.clicks = []
        self.ticked = False
        self.reloads = 0

    def reload(self, **_kwargs):
        self.reloads += 1

    def locator(self, selector):
        return Field(self, selector)

    def wait_for_timeout(self, _ms):
        pass


@pytest.fixture
def state(tmp_path):
    return tmp_path / autologin.STATE_NAME


def test_a_filled_password_gets_the_button_pressed(state):
    told = []
    page = Page()

    assert attempt(page, SOURCE, state, told.append, now=START) == PRESSED
    assert page.clicks == [SUBMIT]
    assert "нажал «Войти»" in told[0]
    assert json.loads(state.read_text(encoding="utf-8"))["arrive"]["fails"] == 1


def test_an_empty_password_reloads_the_page_for_the_browser_to_fill_it(state):
    """25.11 Arrive: браузер не подставил пароль — бот ждал человека. Теперь обновляет страницу:
    сохранённый пароль браузер подставляет при загрузке."""
    page = Page(filled=())

    assert attempt(page, SOURCE, state, lambda _t: None, now=START) == WAITING
    assert page.reloads == 1 and page.clicks == [], "ничего не нажато и не введено"
    assert WAITING in HANDLED, "пока страница грузится заново, человека не зовём"
    record = __import__("json").loads(state.read_text(encoding="utf-8"))["arrive"]
    assert not record.get("fails"), "попытки входа не было — счёт неудач не тронут"


def test_the_page_is_reloaded_not_more_than_every_five_minutes(state):
    page = Page(filled=())
    attempt(page, SOURCE, state, lambda _t: None, now=START)

    assert attempt(page, SOURCE, state, lambda _t: None, now=START + 60) == NOT_FILLED
    assert page.reloads == 1, "пароль так и не подставился — зовём человека, а не дёргаем сайт"
    assert attempt(page, SOURCE, state, lambda _t: None,
                   now=START + RELOAD_EVERY_SECONDS + 1) == WAITING
    assert page.reloads == 2


def test_after_the_reload_a_filled_password_is_pressed(state):
    page = Page(filled=())
    attempt(page, SOURCE, state, lambda _t: None, now=START)
    page.filled.add(PASSWORD)

    assert attempt(page, SOURCE, state, lambda _t: None, now=START + 5) == PRESSED


@pytest.mark.parametrize("present", [
    {"#captcha", PASSWORD, SUBMIT},          # капча — только человек
    {"#code", SUBMIT},                       # код — только человек
])
def test_a_captcha_or_code_is_left_to_the_person(state, present):
    page = Page(present=present)

    assert attempt(page, SOURCE, state, lambda _t: None, now=START) == BLOCKED
    assert page.clicks == []


def test_a_password_field_named_like_a_code_field_is_still_a_password(state):
    """У Okta пароль называется как код (credentials.passcode): это не запрос кода."""
    page = Page(present={"#code", PASSWORD, SUBMIT}, code_type="password")

    assert attempt(page, SOURCE, state, lambda _t: None, now=START) == PRESSED


def test_not_more_than_one_attempt_per_five_minutes(state):
    page = Page()
    attempt(page, SOURCE, state, lambda _t: None, now=START)
    page.clicks.clear()

    assert attempt(page, SOURCE, state, lambda _t: None, now=START + 30) == WAITING
    assert attempt(page, SOURCE, state, lambda _t: None,
                   now=START + PRESS_GRACE_SECONDS + 1) == TOO_SOON
    assert ATTEMPT_EVERY_SECONDS == 5 * 60
    assert page.clicks == [], "раньше чем через 5 минут не нажимаем"
    assert WAITING in HANDLED and TOO_SOON not in HANDLED, "через пару минут зовём человека"


def failures(page, state, count):
    for number in range(count):
        attempt(page, SOURCE, state, lambda _t: None,
                now=START + number * (ATTEMPT_EVERY_SECONDS + 1))


def test_three_failures_stop_it_even_after_a_restart(state):
    page = Page()
    failures(page, state, MAX_FAILED_ATTEMPTS)
    assert MAX_FAILED_ATTEMPTS == 3 and len(page.clicks) == 3
    page.clicks.clear()

    outcome = attempt(page, SOURCE, state, lambda _t: None,
                      now=START + MAX_FAILED_ATTEMPTS * (ATTEMPT_EVERY_SECONDS + 1))

    assert outcome == GAVE_UP and page.clicks == [], "иначе неверный пароль заблокирует аккаунт"


def test_the_lockout_does_not_lift_by_itself(state):
    """Неверный пароль пробовался бы снова и снова: блокировку снимает только удачное чтение."""
    page = Page()
    failures(page, state, MAX_FAILED_ATTEMPTS)
    page.clicks.clear()

    for hours in (3, 5, 24, 24 * 30):
        assert attempt(page, SOURCE, state, lambda _t: None, now=START + hours * 3600) == GAVE_UP
    assert page.clicks == []


def test_a_successful_read_forgets_the_failures(state):
    page = Page()
    attempt(page, SOURCE, state, lambda _t: None, now=START)
    attempt(page, SOURCE, state, lambda _t: None, now=START + ATTEMPT_EVERY_SECONDS + 1)

    signed_in(state, "arrive")

    assert attempt(page, SOURCE, state, lambda _t: None,
                   now=START + 2 * ATTEMPT_EVERY_SECONDS + 2) == PRESSED


def test_the_first_step_of_a_two_step_form_only_continues(state):
    """Auth0: сначала только email — кнопка «Продолжить», пароль на следующей странице."""
    page = Page(present={IDENTIFIER, SUBMIT}, filled={IDENTIFIER})

    assert attempt(page, SOURCE, state, lambda _t: None, now=START) == FIRST_STEP
    assert page.clicks == [SUBMIT]
    page.clicks.clear()
    assert attempt(page, SOURCE, state, lambda _t: None, now=START + 10) == WAITING
    assert page.clicks == []


def test_a_stuck_first_step_calls_the_person(state):
    """Страница пароля так и не появилась: не жмём «Продолжить» вечно."""
    page = Page(present={IDENTIFIER, SUBMIT}, filled={IDENTIFIER})
    step = autologin.IDENTIFIER_EVERY_SECONDS + 1

    outcomes = [attempt(page, SOURCE, state, lambda _t: None, now=START + index * step)
                for index in range(4)]

    assert outcomes == [FIRST_STEP, FIRST_STEP, FIRST_STEP, GAVE_UP]
    assert GAVE_UP not in HANDLED
    signed_in(state, "arrive")
    assert attempt(page, SOURCE, state, lambda _t: None, now=START + 5 * step) == FIRST_STEP


def test_shortly_after_continue_the_person_is_called_not_left_waiting(state):
    page = Page(present={IDENTIFIER, SUBMIT}, filled={IDENTIFIER})
    attempt(page, SOURCE, state, lambda _t: None, now=START)

    assert attempt(page, SOURCE, state, lambda _t: None, now=START + 10) == WAITING
    assert attempt(page, SOURCE, state, lambda _t: None,
                   now=START + PRESS_GRACE_SECONDS + 1) == TOO_SOON


def test_remember_me_is_ticked(state):
    page = Page(present={PASSWORD, SUBMIT, autologin.REMEMBER})

    attempt(page, SOURCE, state, lambda _t: None, now=START)

    assert page.ticked


def test_sign_in_help_uses_it_only_when_switched_on(tmp_path, monkeypatch):
    from navisphere import signin

    calls = []
    monkeypatch.setattr(signin.autologin, "attempt",
                        lambda *_a, **_k: calls.append(1) or PRESSED)
    monkeypatch.setattr(signin, "request_code", lambda *_a, **_k: "manual")
    signin.forget()
    config = SimpleNamespace(alert_cooldown_minutes=60, cdp_port=0,
                             seen_store_path=tmp_path / "seen.json")
    tab = SimpleNamespace(url="https://arrivelogisticsapp.okta.com/login")
    pages = [tab]
    login = LoginSettings(page_match="okta.com")
    off = SimpleNamespace(slug="a", name="A", url_match="x.test", login=login, autologin=False,
                          find_loads_url="")
    on = SimpleNamespace(slug="b", name="B", url_match="x.test", login=login, autologin=True,
                         find_loads_url="")
    notifier = SimpleNamespace(send=lambda _t: None)

    signin.help_sign_in(config, pages, off, notifier)
    assert calls == [], "по умолчанию выключен"
    signin.help_sign_in(config, pages, on, notifier)
    assert calls == [1]


def to_password_page(page):
    """Нажали «Продолжить» на странице email — открылась страница пароля, браузер его подставил."""
    page.present, page.filled, page.hidden = {PASSWORD, SUBMIT}, {PASSWORD}, set()
    page.after_click = None


def test_both_steps_of_auth0_are_pressed_in_one_go(state):
    """30.11 Echo: «Продолжить» нажал, а на странице пароля 15 минут «ждал» — вошли руками.

    Теперь следом за email бот сразу жмёт «Войти» с паролем, который подставил браузер."""
    told = []
    page = Page(present={IDENTIFIER, SUBMIT}, filled={IDENTIFIER}, after_click=to_password_page)

    assert attempt(page, SOURCE, state, told.append, now=START) == PRESSED
    assert page.clicks == [SUBMIT, SUBMIT]
    record = json.loads(state.read_text(encoding="utf-8"))["arrive"]
    assert record["fails"] == 1 and record["steps"] == 0
    assert "нажал «Войти»" in told[0]


def test_a_hidden_password_field_on_the_email_page_is_not_the_password_step(state):
    """У Auth0 на странице email есть скрытое поле пароля: это ещё первый шаг, не попытка входа."""
    page = Page(present={IDENTIFIER, SUBMIT, PASSWORD}, filled={IDENTIFIER, PASSWORD},
                hidden={PASSWORD})

    assert attempt(page, SOURCE, state, lambda _t: None, now=START) == FIRST_STEP
    record = json.loads(state.read_text(encoding="utf-8"))["arrive"]
    assert not record.get("fails"), "нажатие «Продолжить» — не попытка пароля"


def test_a_hidden_captcha_box_does_not_stop_it(state):
    """Пустой скрытый блок капчи в разметке — не капча на экране."""
    page = Page(present={"#captcha", PASSWORD, SUBMIT}, hidden={"#captcha"})

    assert attempt(page, SOURCE, state, lambda _t: None, now=START) == PRESSED


def test_after_the_email_step_a_code_page_is_left_to_the_person(state):
    def to_code_page(page):
        page.present, page.filled, page.after_click = {"#code", SUBMIT}, set(), None

    page = Page(present={IDENTIFIER, SUBMIT}, filled={IDENTIFIER}, after_click=to_code_page)

    assert attempt(page, SOURCE, state, lambda _t: None, now=START) == BLOCKED
    assert page.clicks == [SUBMIT], "код вводит человек"


def own_button(field):
    """Кнопка отправки внутри формы поля."""
    return f"{field} >> xpath=ancestor::form[1] >> {SUBMIT}"


def test_the_button_of_the_password_form_is_pressed_not_another_one(state):
    """2.12 CH: на странице несколько кнопок отправки — жмём ту, что в форме пароля."""
    page = Page(present={PASSWORD, SUBMIT, own_button(PASSWORD)})

    assert attempt(page, SOURCE, state, lambda _t: None, now=START) == PRESSED
    assert page.clicks == [own_button(PASSWORD)]


def test_without_a_button_enter_is_pressed_in_the_password_field(state):
    page = Page(present={PASSWORD}, filled={PASSWORD})

    assert attempt(page, SOURCE, state, lambda _t: None, now=START) == PRESSED
    assert page.clicks == [f"Enter:{PASSWORD}"]


def test_a_zip_code_field_next_to_the_password_is_not_a_code_request(state):
    """2.12 CH: поле «Zip code» на странице подходило под поле кода — вход не нажимался."""
    page = Page(present={"#code", PASSWORD, SUBMIT}, code_type="text")

    assert attempt(page, SOURCE, state, lambda _t: None, now=START) == PRESSED


def test_a_tab_without_a_login_form_is_refreshed_to_get_to_the_sign_in(state):
    """Вход кончился, а вкладка показывает старую страницу без формы — обновляем её."""
    page = Page(present={SUBMIT}, filled=())

    assert attempt(page, SOURCE, state, lambda _t: None, now=START) == WAITING
    assert page.reloads == 1 and page.clicks == []
    assert attempt(page, SOURCE, state, lambda _t: None, now=START + 60) == NOT_FILLED
    assert page.reloads == 1, "не чаще раза в 5 минут"
    record = json.loads(state.read_text(encoding="utf-8"))["arrive"]
    assert not record.get("fails"), "обновление — не попытка входа"


def test_the_tab_with_the_login_form_is_picked():
    search = Page(present={SUBMIT}, filled=())
    login = Page()
    email = Page(present={IDENTIFIER, SUBMIT}, filled={IDENTIFIER})

    assert autologin.pick_tab([search, login]) is login
    assert autologin.pick_tab([search, email]) is email
    assert autologin.pick_tab([search]) is None


def test_describe_says_what_is_on_the_page_without_values():
    page = Page()
    page.url = "https://www.navispherecarrier.com/login?next=secret"

    line = autologin.describe(page)

    assert line.startswith("https://www.navispherecarrier.com/login:")
    assert "пароль — заполнен" in line and "email — нет" in line and "secret" not in line

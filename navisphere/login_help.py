"""Помощь со входом: сайт просит код — бот спрашивает его в Telegram.

Важная граница: код из SMS или приложения добывает и присылает сам человек.
Бот не подбирает коды, не обходит двухфакторную проверку и не решает капчу —
увидев капчу, он просит открыть браузер и пройти её руками.
"""

from __future__ import annotations

import logging

from .ask import extract_code
from .search_config import LoginSettings

LOG = logging.getLogger(__name__)

CODE_WAIT_MS = 6_000

CAPTCHA_TEXT = (
    "🤖 {site}: на странице входа капча.\n\n"
    "Её нужно пройти руками — откройте браузер, где работает бот, и решите её. "
    "Бот сам этого не делает и делать не будет."
)
CODE_TEXT = (
    "🔐 {site}: нужен одноразовый код{where}.\n\n"
    "Пришлите его ответом в этот чат — бот введёт код на странице. "
    "Остальные биржи тем временем ищутся как обычно."
)
MANUAL_TEXT = (
    "🔑 {site}: бот не может зайти — похоже, нужен полный вход.\n\n"
    "Откройте сайт в браузере, где работает бот, и войдите. "
    "Как только зайдёте, опрос продолжится сам."
)


# Чем кончилась просьба о помощи со входом.
ASKED_CODE = "code"
SHOWED_CAPTCHA = "captcha"
NEEDS_PERSON = "manual"


def request_code(page, settings: LoginSettings, tell, *, site: str = "Сайт") -> str:
    """Просит сайт выслать код и пишет об этом в чат — ответа не ждёт.

    Возвращает ASKED_CODE, если код запрошен и человек предупреждён, иначе —
    почему помочь нельзя (капча или полный вход руками; об этом тоже пишет).
    """
    if not settings.code_field:
        _say(tell, MANUAL_TEXT.format(site=site))
        return NEEDS_PERSON
    if _visible(page, settings.captcha):
        _say(tell, CAPTCHA_TEXT.format(site=site))
        return SHOWED_CAPTCHA
    if not _asks_for_code(page, settings):
        _say(tell, MANUAL_TEXT.format(site=site))
        return NEEDS_PERSON

    _request_code(page, settings, site)
    where = f" — он придёт {settings.code_hint}" if settings.code_hint else ""
    _say(tell, CODE_TEXT.format(site=site, where=where))
    return ASKED_CODE


def enter_code(page, settings: LoginSettings, code: str, *, site: str = "Сайт") -> bool:
    """Вводит присланный человеком код в поле и отправляет форму."""
    if not code or not settings.code_field:
        return False
    try:
        field = page.locator(settings.code_field).first
        field.fill(code, timeout=CODE_WAIT_MS)
        if settings.submit and _visible(page, settings.submit):
            page.locator(settings.submit).first.click(timeout=CODE_WAIT_MS)
        else:
            field.press("Enter", timeout=CODE_WAIT_MS)
        page.wait_for_timeout(CODE_WAIT_MS)
    except Exception as exc:  # noqa: BLE001 — страница могла измениться
        LOG.error("%s: код не удалось ввести: %s", site, str(exc).splitlines()[0][:150])
        return False
    LOG.info("%s: код из чата введён", site)
    return True


def assist_login(page, settings: LoginSettings, asker, *, site: str = "Сайт") -> bool:
    """Просит код и ждёт его прямо здесь — для ручных команд, не для цикла опроса.

    Возвращает True, только если код был прислан и введён.
    """
    if not settings.code_field:
        _note(asker, MANUAL_TEXT.format(site=site))
        return False
    if _visible(page, settings.captcha):
        _note(asker, CAPTCHA_TEXT.format(site=site))
        return False
    if not _asks_for_code(page, settings):
        _note(asker, MANUAL_TEXT.format(site=site))
        return False

    _request_code(page, settings, site)
    where = f" — он придёт {settings.code_hint}" if settings.code_hint else ""
    answer = _tell(asker, CODE_TEXT.format(site=site, where=where))
    code = extract_code(answer or "")
    if not code:
        LOG.warning("%s: кода в ответе не было — вход остаётся за человеком", site)
        return False
    return enter_code(page, settings, code, site=site)


def _request_code(page, settings: LoginSettings, site: str) -> None:
    """Просит сам сайт выслать код: сначала способ, потом кнопку отправки.

    Это не обход проверки: код по-прежнему приходит человеку, и прислать его
    боту — его решение.
    """
    for selector, what in ((settings.code_channel, "способ доставки"),
                           (settings.send_code, "запрос кода")):
        if not selector or not _visible(page, selector):
            continue
        try:
            page.locator(selector).first.click(timeout=CODE_WAIT_MS)
            page.wait_for_timeout(CODE_WAIT_MS)
            LOG.info("%s: нажал «%s»", site, what)
        except Exception as exc:  # noqa: BLE001 — кнопки может не быть
            LOG.debug("%s: «%s» не нажалось: %s", site, what, exc)


def _asks_for_code(page, settings: LoginSettings) -> bool:
    """На странице поле для кода, а не для пароля.

    У Okta поле пароля называется так же, как поле кода (`credentials.passcode`), и
    обычную форму входа бот принимал за запрос кода: просил в чате код, которого нет.
    """
    if not _visible(page, settings.code_field):
        return False
    try:
        kind = page.locator(settings.code_field).first.get_attribute("type")
    except Exception as exc:  # noqa: BLE001 — не узнали — судим по самому полю
        LOG.debug("Тип поля кода не прочитался: %s", exc)
        return True
    return str(kind or "").lower() != "password"


def _visible(page, selector: str) -> bool:
    if not selector:
        return False
    try:
        return page.locator(selector).first.count() > 0
    except Exception as exc:  # noqa: BLE001 — нет страницы, нет и элемента
        LOG.debug("Селектор %r не проверился: %s", selector, exc)
        return False


def _note(asker, text: str) -> None:
    """Сообщение без вопроса: ответа не ждём, цикл не держим."""
    teller = getattr(asker, "tell", None)
    try:
        if callable(teller):
            teller(text)
        else:
            asker.ask(text)
    except Exception as exc:  # noqa: BLE001 — чат недоступен, но опрос продолжается
        LOG.error("Не вышло написать в Telegram: %s", exc)


def _say(tell, text: str) -> None:
    """Сообщение в чат через переданную функцию; сбой чата опрос не останавливает."""
    try:
        tell(text)
    except Exception as exc:  # noqa: BLE001 — чат недоступен, но опрос продолжается
        LOG.error("Не вышло написать в Telegram: %s", exc)


def _tell(asker, text: str) -> str | None:
    try:
        return asker.ask(text)
    except Exception as exc:  # noqa: BLE001 — чат недоступен, но опрос продолжается
        LOG.error("Не вышло написать в Telegram: %s", exc)
        return None

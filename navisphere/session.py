"""Браузерная сессия: вход через Okta и работа с сохранённым storage_state.

Принципиально: MFA/капчу проходит только человек. Код умеет их распознать,
подождать в headful-режиме и честно упасть в headless — но не обойти.
"""

from __future__ import annotations

import logging
import os
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from playwright.sync_api import Browser, BrowserContext, Page, TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

from . import embedded
from .browser import cdp_url, open_tab, require_attached
from .config import Config
from .errors import (BrowserStuck, BrowserUnavailable, ManualInterventionRequired,
                     NotifierError, SessionExpired)

LOG = logging.getLogger(__name__)

# Сколько ждать, пока Chrome отдаст вкладки. Живой отдаёт за секунды.
CONNECT_TIMEOUT_MS = 45_000

# Драйвер Playwright — это отдельный процесс node, который печатает свои
# DeprecationWarning в наш вывод. Человеку у exe они ничего не говорят.
os.environ.setdefault("NODE_NO_WARNINGS", "1")

USERNAME_SELECTOR = "#okta-signin-username"
PASSWORD_SELECTOR = "#okta-signin-password"
SUBMIT_SELECTOR = "#okta-signin-submit"

# Маркеры «дальше нужен человек»: второй фактор, капча, принудительная смена пароля.
CHALLENGE_SELECTORS = (
    '[data-se="factor-required"]',
    '[data-se="okta_verify-push"]',
    '[data-se="sms"]',
    '[data-se="email"]',
    'input[name="answer"]',
    'input[name="passCode"]',
    "#okta-signin-verify",
    'iframe[src*="recaptcha"]',
    'iframe[src*="hcaptcha"]',
    ".g-recaptcha",
    "#password-reset",
)
CHALLENGE_URL_MARKERS = ("/signin/verify", "/challenge", "/mfa", "/factor")

# Ошибки ввода: тут человек не поможет, поможет правильный пароль в .env.
CREDENTIAL_ERROR_SELECTORS = (
    ".okta-form-infobox-error",
    '[data-se="o-form-error-container"]',
)

SIGNIN_URL_MARKERS = ("/signin", "/login", "okta.com")

INTERACTIVE_WAIT_SECONDS = 600  # сколько ждём человека в headful-режиме
POLL_SECONDS = 2


@contextmanager
def browser_session(
    config: Config,
    *,
    headful: bool | None = None,
    use_storage_state: bool = True,
) -> Iterator[tuple[Browser, BrowserContext, Page]]:
    """Поднимает Chromium и контекст; всегда закрывает за собой."""
    show = config.headful if headful is None else headful
    storage_state = None
    if use_storage_state and config.storage_state_path.exists():
        storage_state = str(config.storage_state_path)
    elif use_storage_state:
        raise SessionExpired(
            f"Нет файла сессии {config.storage_state_path}. "
            "Запустите `python -m navisphere login --headful` и войдите руками."
        )

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not show)
        # Всё создание — внутри try: битый storage_state роняет new_context, и без
        # этого каждый цикл опроса оставлял бы после себя процесс Chromium.
        try:
            context = browser.new_context(storage_state=storage_state)
            context.set_default_timeout(config.timeout_ms)
            page = context.new_page()
            try:
                yield browser, context, page
            finally:
                context.close()
        finally:
            browser.close()


# Драйвер Playwright (процесс node) живёт весь сеанс. Раньше он запускался заново
# каждый цикл — новый процесс раз в несколько секунд, и при нехватке памяти Windows
# отказывал первым именно ему («файл подкачки слишком мал»). Подключение к Chrome
# по-прежнему свежее на каждый цикл: так бот видит вкладки, открытые между циклами.
_DRIVER = None
# Подключение к Chrome тоже держим весь сеанс: переподключение каждый цикл стоило
# около секунды. Раз в RECONNECT_SECONDS — свежее, на всякий случай.
_BROWSER = None
_BROWSER_SINCE = 0.0
_BROWSER_PING = None
RECONNECT_SECONDS = 600


def _driver():
    global _DRIVER
    if _DRIVER is None:
        _DRIVER = sync_playwright().start()
    return _DRIVER


def forget_browser() -> None:
    """Рвёт подключение к Chrome: следующий цикл подключится заново."""
    global _BROWSER, _BROWSER_PING
    browser, _BROWSER, _BROWSER_PING = _BROWSER, None, None
    if browser is None:
        return
    try:
        browser.close()                # закрывает только соединение, не сам Chrome
    except Exception as exc:  # noqa: BLE001 — соединение уже порвалось
        LOG.debug("Соединение с Chrome не закрылось: %s", exc)


def _browser(port: int):
    """Живое подключение к Chrome бота: прежнее, если оно цело, иначе новое."""
    global _BROWSER, _BROWSER_SINCE, _BROWSER_PING
    if _BROWSER is not None:
        try:
            alive = _BROWSER.is_connected()
        except Exception:  # noqa: BLE001 — объект соединения сломан
            alive = False
        if alive and time.monotonic() - _BROWSER_SINCE < RECONNECT_SECONDS:
            return _BROWSER
        forget_browser()
    _BROWSER = _driver().chromium.connect_over_cdp(cdp_url(port), timeout=CONNECT_TIMEOUT_MS)
    _BROWSER_SINCE = time.monotonic()
    return _BROWSER


def _catch_up(browser) -> None:
    """Короткий запрос к браузеру: заодно доходят события о вкладках, открытых
    между циклами (без вызовов Playwright их не разбирает)."""
    global _BROWSER_PING
    try:
        if _BROWSER_PING is None:
            _BROWSER_PING = browser.new_browser_cdp_session()
        _BROWSER_PING.send("Browser.getVersion")
    except Exception as exc:  # noqa: BLE001 — не вышло — значит, просто не узнаем сразу
        LOG.debug("Браузер не ответил на пинг: %s", exc)
        _BROWSER_PING = None


# Chrome только что открыт заново: окно у него появляется через пару секунд.
NO_WINDOW_WAIT_SECONDS = 10


def _first_window(browser):
    """Окно Chrome бота. Нет его — Chrome ещё открывается: ждём, а не останавливаемся.

    Раньше «нет ни одного окна» считалось «нужен вход» — и бот выключался насовсем:
    так он однажды проспал ночь сразу после того, как сам же открыл Chrome заново.
    """
    deadline = time.monotonic() + NO_WINDOW_WAIT_SECONDS
    while not browser.contexts and time.monotonic() < deadline:
        time.sleep(0.5)
        _catch_up(browser)
    if not browser.contexts:
        forget_browser()
        raise BrowserUnavailable("в Chrome бота нет ни одного окна — открою его заново")
    return browser.contexts[0]


def drop_driver() -> None:
    """Гасит драйвер Playwright: следующий цикл поднимет новый."""
    global _DRIVER
    forget_browser()
    driver, _DRIVER = _DRIVER, None
    if driver is None:
        return
    try:
        driver.stop()
    except Exception as exc:  # noqa: BLE001 — драйвер мог уже умереть сам
        LOG.debug("Драйвер Playwright не остановился: %s", exc)


@contextmanager
def attached_session(config: Config) -> Iterator[tuple[BrowserContext, list[Page]]]:
    """Подключается к Chrome, который открыл пользователь, и берёт его вкладку.

    Ничего не открывает и не закрывает: окно и вкладки остаются под управлением
    человека, мы только читаем то, что он уже настроил.
    """
    require_attached(config.cdp_port)

    try:
        browser = _browser(config.cdp_port)
    except PWTimeout as exc:
        # Порт ответил, а вкладки — нет: какая-то из них зависла. Ждать дольше
        # бессмысленно: раньше каждый цикл так терял по три минуты.
        raise BrowserStuck(f"Chrome не отдал вкладки за {CONNECT_TIMEOUT_MS // 1000} с — "
                           "какая-то вкладка зависла") from exc
    except Exception:
        drop_driver()                 # драйвер мог умереть — следующий цикл поднимет новый
        raise
    try:
        _catch_up(browser)
        context = _first_window(browser)
        context.set_default_timeout(config.timeout_ms)
        # Фильтрацию по сайтам делает вызывающий: вкладок может быть
        # несколько разных порталов сразу.
        yield context, list(context.pages)
    except NotifierError:
        raise                          # вход, сайт, сеть — с подключением всё в порядке
    except Exception:
        forget_browser()               # что-то с самим соединением — в следующий раз новое
        raise


def ensure_lane_tabs(context: BrowserContext, pages: list[Page], lanes, timeout_ms: int,
                     keys=None, port: int = 0, fallback_url: str = ""):
    """Открывает вкладки для лейнов, которых сейчас нет в браузере.

    Вкладку узнаём по городам из URL, а не по полному совпадению строки: портал
    дописывает в адрес свои параметры, и по точному сравнению мы плодили бы
    дубликаты вкладок каждый цикл.

    :param fallback_url: чем открывать лейны без собственного адреса (Emerge,
        Arrive): сайт сам восстановит последний поиск, а фильтры лейна потом
        донастроит `setup`.
    """
    from .fetcher import lane_signature  # локальный импорт: fetcher зависит от session

    with_url = [lane for lane in lanes if lane.url]
    without_url = [lane for lane in lanes if not lane.url]

    opened = {lane_signature(page.url or "", keys) for page in pages}
    missing = [lane for lane in with_url
               if lane_signature(lane.url, keys) not in opened]

    # Лейны без адреса различать по URL нельзя — следим только за числом вкладок.
    short_by = max(0, len(without_url) - max(0, len(pages) - len(with_url) + len(missing)))
    if without_url and not fallback_url and short_by:
        LOG.warning("Нечем открыть %s вкладок(и) без собственного адреса", short_by)

    for lane in missing:
        LOG.info("Открываю вкладку лейна «%s»", lane.name)
        _open_tab(context, lane.url, timeout_ms, port)

    for index in range(short_by if fallback_url else 0):
        LOG.info("Открываю вкладку %s/%s для «%s»", index + 1, short_by,
                 without_url[index].name if index < len(without_url) else "лейна")
        _open_tab(context, fallback_url, timeout_ms, port)

    if not missing and not (fallback_url and short_by):
        return list(pages)
    return _wait_for_lane_tabs(context, missing, keys, timeout_ms,
                               expected_total=len(pages) + len(missing)
                               + (short_by if fallback_url else 0))


def _open_tab(context: BrowserContext, url: str, timeout_ms: int, port: int) -> None:
    if port and open_tab(port, url):
        return
    if embedded.active():
        LOG.warning("Окно программы не открыло вкладку %s", url)
        return      # своя вкладка всплыла бы отдельным окном
    # Запасной путь: вкладка Playwright живёт только до конца цикла.
    page = context.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)


def _wait_for_lane_tabs(context: BrowserContext, missing, keys, timeout_ms: int,
                        expected_total: int = 0) -> list[Page]:
    """Ждёт, пока открытые вкладки появятся и догрузятся.

    Без этого цикл читал бы пустую страницу: вкладка создана, но выдачи в ней ещё нет.
    """
    from .fetcher import lane_signature  # noqa: PLC0415 — избегаем цикла импортов

    wanted = {lane_signature(lane.url, keys) for lane in missing}
    deadline = time.monotonic() + min(timeout_ms, 30_000) / 1000

    while time.monotonic() < deadline:
        pages = list(context.pages)
        found = {lane_signature(page.url or "", keys) for page in pages}
        if wanted <= found and len(pages) >= expected_total:
            break
        time.sleep(0.5)

    pages = list(context.pages)
    for page in pages:
        if lane_signature(page.url or "", keys) in wanted:
            try:
                page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
            except Exception as exc:  # noqa: BLE001 — вкладка могла закрыться
                LOG.debug("Вкладка %s не догрузилась: %s", (page.url or "")[:60], exc)
    return pages


def export_storage_state(config: Config, path: Path) -> int:
    """Выгружает cookies уже залогиненного Chrome в storage_state.json.

    Так серверу не нужен ни пароль, ни повторный проход Okta: он получает готовую
    сессию, которую человек открыл у себя.
    """
    with attached_session(config) as (context, _pages):
        path.parent.mkdir(parents=True, exist_ok=True)
        state = context.storage_state(path=str(path))
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return len(state.get("cookies", []))


def find_portal_pages(
    context: BrowserContext, url_match: str, results_match: str = ""
) -> list[Page]:
    """Все вкладки с порталом. Если есть вкладки с выдачей — только они.

    Так можно держать открытыми три лейна в трёх вкладках: бот прочитает каждую,
    а домашняя страница или счета в соседней вкладке ему не помешают.
    """
    portal = [page for page in context.pages if url_match in (page.url or "")]
    if not portal:
        opened = ", ".join(page.url for page in context.pages) or "нет вкладок"
        raise SessionExpired(
            f"В браузере нет вкладки с {url_match}. Откройте Find Loads, задайте фильтры "
            f"и оставьте вкладку открытой. Сейчас открыто: {opened}"
        )

    if results_match:
        results = [page for page in portal if results_match in (page.url or "")]
        if results:
            return results
    return portal


def find_portal_page(context: BrowserContext, url_match: str, results_match: str = "") -> Page:
    """Одна вкладка портала — для команд, которым хватает первой попавшейся."""
    return find_portal_pages(context, url_match, results_match)[0]


@contextmanager
def open_session(config: Config) -> Iterator[tuple[BrowserContext, list[Page]]]:
    """Единая точка входа: вкладки браузера пользователя или собственный Chromium.

    Всегда отдаёт список вкладок — в режиме own он из одной страницы.
    """
    if config.attached:
        with attached_session(config) as (context, pages):
            yield context, pages
    else:
        with browser_session(config, headful=False) as (_browser, context, page):
            yield context, [page]


def detect_manual_challenge(page: Page) -> str | None:
    """Возвращает описание препятствия, требующего человека, либо None."""
    url = (page.url or "").lower()
    for marker in CHALLENGE_URL_MARKERS:
        if marker in url:
            return f"URL содержит {marker!r} — Okta запросила дополнительную проверку"

    for selector in CHALLENGE_SELECTORS:
        try:
            if page.locator(selector).first.is_visible(timeout=500):
                return f"На странице найден элемент проверки: {selector}"
        except PWTimeout:
            continue
        except Exception:  # noqa: BLE001 — селектор может быть невалиден для этой страницы
            continue
    return None


def credential_error(page: Page) -> str | None:
    for selector in CREDENTIAL_ERROR_SELECTORS:
        try:
            locator = page.locator(selector).first
            if locator.is_visible(timeout=500):
                text = (locator.inner_text() or "").strip()
                if text:
                    return text
        except Exception:  # noqa: BLE001
            continue
    return None


def is_logged_in(page: Page) -> bool:
    """Считаем вход успешным, когда формы Okta больше нет и мы не на /signin."""
    url = (page.url or "").lower()
    if any(marker in url for marker in SIGNIN_URL_MARKERS):
        return False
    try:
        return not page.locator(USERNAME_SELECTOR).first.is_visible(timeout=500)
    except Exception:  # noqa: BLE001
        return True


def login(page: Page, config: Config, *, interactive: bool) -> None:
    """Вход через Okta.

    :param interactive: True — headful, человеку дают пройти MFA руками.
                        False — при любой проверке падаем с ManualInterventionRequired.
    """
    config.require_credentials()

    LOG.info("Открываем %s", config.login_url)
    page.goto(config.login_url, wait_until="domcontentloaded")

    try:
        page.wait_for_selector(USERNAME_SELECTOR, timeout=config.timeout_ms)
    except PWTimeout as exc:
        if is_logged_in(page):
            LOG.info("Форма входа не показана — сессия уже активна")
            return
        raise ManualInterventionRequired(
            "Не дождались формы Okta (#okta-signin-username). "
            f"Текущий URL: {page.url}. Вёрстка входа могла измениться."
        ) from exc

    page.fill(USERNAME_SELECTOR, config.username)
    page.fill(PASSWORD_SELECTOR, config.password)
    page.click(SUBMIT_SELECTOR)
    page.wait_for_load_state("networkidle")

    error = credential_error(page)
    if error:
        raise ManualInterventionRequired(f"Okta отклонила вход: {error}")

    challenge = detect_manual_challenge(page)
    if challenge:
        if not interactive:
            raise ManualInterventionRequired(
                f"{challenge}. Пройти проверку может только человек: "
                "запустите `python -m navisphere login --headful` на машине с браузером."
            )
        LOG.warning("Требуется ручная проверка: %s", challenge)
        LOG.warning(
            "Пройдите её в открытом окне браузера. Ждём до %s секунд.",
            INTERACTIVE_WAIT_SECONDS,
        )
        wait_for_human(page)

    if not is_logged_in(page):
        if not interactive:
            raise ManualInterventionRequired(
                f"После отправки формы вход не подтверждён (URL: {page.url})."
            )
        wait_for_human(page)

    LOG.info("Вход выполнен, текущий URL: %s", page.url)


def wait_for_human(page: Page, timeout_seconds: int = INTERACTIVE_WAIT_SECONDS) -> None:
    """Ждёт, пока человек сам закончит проверку в видимом окне браузера."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if is_logged_in(page):
            return
        time.sleep(POLL_SECONDS)
    raise ManualInterventionRequired(
        f"Человек не завершил проверку за {timeout_seconds}с. Запустите вход заново."
    )


def save_storage_state(context: BrowserContext, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    context.storage_state(path=str(path))
    try:
        path.chmod(0o600)  # на Windows это no-op, на VPS — защита от чужих глаз
    except OSError:
        pass
    LOG.info("Сессия сохранена в %s", path)


def ensure_session(page: Page, config: Config) -> None:
    """Проверяет, что сохранённая сессия ещё жива; иначе — SessionExpired."""
    if is_logged_in(page):
        return
    challenge = detect_manual_challenge(page)
    detail = f" ({challenge})" if challenge else ""
    raise SessionExpired(
        f"Похоже, вы не залогинены в портале{detail}. "
        "Войдите в открытом окне Chrome (или, в режиме BROWSER_MODE=own, "
        "выполните `python -m navisphere login --headful`)."
    )

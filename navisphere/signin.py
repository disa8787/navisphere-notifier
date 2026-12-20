"""Вход на биржи с помощью человека — без остановки опроса.

Раньше бот, попросив код, до пяти минут ждал ответа, и всё это время остальные
биржи тоже стояли. Теперь просьба и ввод разделены: бот жмёт на сайте «прислать
код», пишет в чат и идёт дальше. Код, присланный в чат, ложится на «стол кодов»
(`DESK`), следующий цикл начинается сразу и первым делом вводит его в ту же
вкладку входа.

Граница прежняя: код добывает и присылает человек. Бот не подбирает коды, не
обходит двухфакторную проверку и не решает капчу.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, replace

from .ask import extract_code
from . import autologin
from .attention import ATTENTION, CAPTCHA, CODE, LOGIN
from .browser import open_tab
from .login_help import ASKED_CODE, NEEDS_PERSON, SHOWED_CAPTCHA, enter_code, request_code
from .login_pages import looks_like_login

LOG = logging.getLogger(__name__)

# Одноразовые коды живут минут десять — дольше ждать незачем.
CODE_TTL_SECONDS = 600
# Чем кончилась просьба о помощи — что всплывёт у человека на компьютере (`attention`).
NEEDS = {ASKED_CODE: CODE, SHOWED_CAPTCHA: CAPTCHA, NEEDS_PERSON: LOGIN}


@dataclass(frozen=True)
class Waiting:
    """Сайт, который ждёт код, и сам код, если он уже пришёл."""

    slug: str
    site: str
    asked_at: float
    code: str = ""


class CodeDesk:
    """Кто ждёт код и какой код для кого пришёл."""

    def __init__(self) -> None:
        self._waiting: dict[str, Waiting] = {}
        # Коды приходят из потока, читающего чат, а забираются циклом опроса.
        self._lock = threading.RLock()

    def expect(self, slug: str, site: str, *, now: float | None = None) -> None:
        with self._lock:
            self._waiting[slug] = Waiting(slug=slug, site=site, asked_at=_now(now))

    def is_waiting(self, slug: str, *, now: float | None = None) -> bool:
        with self._lock:
            item = self._alive(slug, now)
            return item is not None and not item.code

    def offer(self, text: str, *, now: float | None = None) -> Waiting | None:
        """Сообщение из чата: если в нём код — отдаём его тому, кто спросил раньше всех."""
        with self._lock:
            code = extract_code(text)
            if not code:
                return None
            hungry = sorted((item for slug in list(self._waiting)
                             if (item := self._alive(slug, now)) is not None and not item.code),
                            key=lambda item: item.asked_at)
            if not hungry:
                return None
            given = replace(hungry[0], code=code)
            self._waiting[given.slug] = given
            return given

    def ready(self, *, now: float | None = None) -> bool:
        """Есть ли код, который пора вводить."""
        with self._lock:
            return any((item := self._alive(slug, now)) is not None and item.code
                       for slug in list(self._waiting))

    def take(self, slug: str, *, now: float | None = None) -> str:
        """Забирает код для ввода. Один код — один ввод."""
        with self._lock:
            item = self._alive(slug, now)
            if item is None or not item.code:
                return ""
            del self._waiting[slug]
            return item.code

    def site_of(self, slug: str) -> str:
        with self._lock:
            item = self._waiting.get(slug)
            return item.site if item else slug

    def clear(self) -> None:
        with self._lock:
            self._waiting.clear()

    def _alive(self, slug: str, now: float | None) -> Waiting | None:
        item = self._waiting.get(slug)
        if item is None:
            return None
        if _now(now) - item.asked_at > CODE_TTL_SECONDS:
            del self._waiting[slug]
            return None
        return item


DESK = CodeDesk()
# Когда по сайту последний раз писали про вход и открывали вкладку входа: иначе
# бот повторял бы это каждый цикл.
_ASKED: dict[str, float] = {}
_OPENED: dict[str, float] = {}


def forget() -> None:
    """Сбрасывает всё, что помнится про вход (тестам и ручному перезапуску)."""
    DESK.clear()
    _ASKED.clear()
    _OPENED.clear()


def help_sign_in(config, pages: list, source, notifier) -> None:
    """Сайт не пускает: просим код или руки человека — и сразу идём дальше."""
    site = source.name or source.slug
    if DESK.is_waiting(source.slug):
        LOG.info("%s: ждём код из чата — остальные биржи ищутся как обычно", site)
        return
    cooldown = max(60, config.alert_cooldown_minutes * 60)

    tab = sign_in_tab(pages, source)
    if tab is None:
        _open_lasting_tab(config, source, cooldown)
        return

    if getattr(source, "autologin", False) and _tried_saved_password(config, tab, source, notifier):
        return
    if time.time() - _ASKED.get(source.slug, 0.0) < cooldown:
        LOG.info("%s: про вход уже писали — молчим до следующего раза", site)
        return
    _ASKED[source.slug] = time.time()
    try:
        outcome = request_code(tab, source.login, lambda text: notifier.send(text), site=site)
    except Exception as exc:  # noqa: BLE001 — помощь со входом не должна ронять цикл
        LOG.error("%s: помочь со входом не вышло: %s", site, str(exc).splitlines()[0][:150])
        return
    if outcome == ASKED_CODE:
        DESK.expect(source.slug, site)
    if outcome in NEEDS:
        # Окно покажет уведомление «нужен код» и откроет по нажатию эту вкладку.
        ATTENTION.need(source.slug, site, NEEDS[outcome], url=getattr(tab, "url", "") or "")


def _tried_saved_password(config, tab, source, notifier) -> bool:
    """Автовход: True — бот нажал «Войти» (или ждёт итога), человека звать незачем."""
    state = config.seen_store_path.with_name(autologin.STATE_NAME)
    try:
        outcome = autologin.attempt(tab, source, state, lambda text: notifier.send(text))
    except Exception as exc:  # noqa: BLE001 — автовход не должен ронять цикл
        LOG.error("%s: автовход не сработал: %s", source.name or source.slug,
                  str(exc).splitlines()[0][:150])
        return False
    handled = outcome in autologin.HANDLED
    if handled:
        LOG.info("%s: автовход — %s", source.name or source.slug, outcome)
    else:
        # Почему не нажал — что видно на вкладке (без значений полей).
        LOG.info("%s: автовход — %s (%s)", source.name or source.slug, outcome,
                 autologin.describe(tab))
    return handled


def enter_waiting_code(pages: list, source, notifier) -> bool:
    """Если для сайта пришёл код — вводит его во вкладку входа. True — ввёл."""
    site = DESK.site_of(source.slug) or source.name or source.slug
    code = DESK.take(source.slug)
    if not code:
        return False
    tab = sign_in_tab(pages, source)
    if tab is None:
        _say(notifier, f"⚠️ {site}: код пришёл, но вкладки входа больше нет — "
                       "откройте сайт в браузере бота, бот попросит код заново.")
        return False
    if not enter_code(tab, source.login, code, site=site):
        _say(notifier, f"⚠️ {site}: код ввести не получилось — страница входа "
                       "изменилась. Бот попросит код заново.")
        _ASKED.pop(source.slug, None)
        return False
    _say(notifier, f"✅ {site}: код ввёл, проверяю вход.")
    return True


def sign_in_tab(pages: list, source):
    """Вкладка входа этого сайта: где на экране форма входа, иначе — с адресом входа, иначе —
    главная вкладка биржи (самый короткий адрес).

    2.12 у CH 7 вкладок: бот брал первую — вкладку поиска грузов, формы входа на ней нет,
    и «Войти» не нажимался, хотя соседняя вкладка показывала вход с сохранённым паролем.
    """
    mark = source.login.page_match or ""
    marks = [item for item in (source.url_match, mark) if item]
    mine = [page for page in pages
            if (url := getattr(page, "url", "") or "") and any(item in url for item in marks)]
    if not mine:
        return None
    with_form = autologin.pick_tab(mine)
    if with_form is not None:
        return with_form
    return min(mine, key=lambda page: (not looks_like_login(page.url, mark), len(page.url)))


def _open_lasting_tab(config, source, cooldown: float) -> None:
    """Вкладки сайта нет: открываем её силами браузера — она переживёт цикл.

    Код попросим в следующем цикле, когда вкладка уже будет видна.
    """
    site = source.name or source.slug
    if not (source.find_loads_url and config.cdp_port):
        return
    if time.time() - _OPENED.get(source.slug, 0.0) < cooldown:
        return
    _OPENED[source.slug] = time.time()
    if open_tab(config.cdp_port, source.find_loads_url):
        LOG.info("%s: открыл страницу входа — код попрошу в следующем цикле", site)


def _say(notifier, text: str) -> None:
    try:
        notifier.send(text)
    except Exception as exc:  # noqa: BLE001 — чат недоступен, но опрос продолжается
        LOG.error("Не вышло написать в Telegram: %s", exc)


def _now(now: float | None) -> float:
    return time.time() if now is None else now

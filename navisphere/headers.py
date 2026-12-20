"""Заголовки входа, снятые у запросов самой страницы.

Токен выдаёт Okta в браузере пользователя: на диске его нет, подобрать нельзя.
Поэтому бот слушает, с какими заголовками страница ходит на свой сервер, и
повторяет их в своих запросах. Куки при этом не копируем: их и так подставит
браузер, а в чужих руках они опаснее токена.

На вкладки пользователя бот не рассчитывает: Chrome усыпляет фоновые вкладки, и
Playwright такую вкладку видит без адреса и работать с ней не может. Если живой
вкладки сайта нет, бот открывает свою на пару секунд и закрывает за собой.

Своя вкладка открывается не всегда. Сайт ждёт входа — она попала бы туда же и только
мелькала бы: снова пробуем не раньше чем через минуту. А в программе Navisphere своих вкладок
нет вообще: WebView2 показывает открытую через порт вкладку отдельным окном, поэтому движок
читает только вкладки, которые держит окно программы.

Здесь вход снимают, когда его нет: бот ждёт страницу. Чтобы ждать почти не приходилось, вход
обновляется заранее и в фоне — `login_ahead.py`.
"""

from __future__ import annotations

import base64
import json
import logging
import time
from contextlib import contextmanager
from typing import Iterator, Mapping

from . import embedded
from .errors import FetchError, SessionExpired, SignInNeeded
from .login_pages import looks_like_login

LOG = logging.getLogger(__name__)

# Что переносим в свои запросы: вход и то, без чего сервер отвечает 403.
# organization-id нужен Emerge, apikey и x-membership-code — C.H. Robinson,
# x-access-token и x-api-key — Echo: без них их серверы не отвечают.
WANTED = ("authorization", "okta-auth", "organization-id", "apikey", "x-membership-code",
          "x-sourcesystem", "x-access-token", "x-api-key", "origin", "referer", "user-agent")
DEFAULT_WAIT_MS = 12_000
STEP_MS = 250
# Токен живёт около часа; обновляем заметно раньше, но не каждый цикл.
TOKEN_TTL_SECONDS = 1_200

# Не пустил сайт — снова пробуем не раньше чем через минуту: опрос идёт без
# пауз, а каждая попытка перезагружает вкладку и ждёт до 12 секунд.
LOGIN_RETRY_SECONDS = 60
REFUSED_TEXT = "сайт не пускает: войдите в него в браузере бота — бот проверяет вход раз в минуту"
WAITING_TEXT = "сайт ждёт входа: войдите во вкладке входа в браузере бота"
NO_TAB_TEXT = ("вкладка биржи открыта не на сайте биржи: откройте её в программе "
               "(раздел «Браузер») и войдите")
SHOWS_PASSWORD_JS = "() => !!document.querySelector(\"input[type='password']\")"

# Снятые токены держим только в памяти процесса: на диск такое не пишем.
_TOKENS: dict[str, tuple[float, dict[str, str]]] = {}
# Когда сайт последний раз не пустил: до повтора бот вкладку не трогает.
_REFUSED: dict[str, float] = {}
# Сколько прожил прошлый вход сайта: так узнаём срок, если сам вход о нём не говорит.
_LIVED: dict[str, float] = {}
# Кончился раньше — сайт выгнал, а не срок вышел: по такому не судим.
MIN_LIFE_SECONDS = 120
# Вкладки, которые уже идут за свежим входом (`login_ahead.py`), — по имени сайта.
RENEWALS: dict[str, "Overheard"] = {}


def forget_headers(slug: str = "") -> None:
    """Забывает снятый токен — весь или только одного сайта (со всеми его серверами).

    Нужно, когда сервер ответил «не пущу»: значит токен протух раньше срока.
    """
    if not slug:
        _TOKENS.clear()
        _REFUSED.clear()
        _LIVED.clear()
        RENEWALS.clear()
        return
    _REFUSED.pop(slug, None)
    for key in [key for key in list(_TOKENS) if key == slug or key.startswith(slug + "|")]:
        _TOKENS.pop(key, None)


def login_expired(slug: str) -> None:
    """Сервер больше не принимает вход: забываем его и запоминаем, сколько он прожил."""
    cached = _TOKENS.get(slug)
    lived = time.time() - cached[0] if cached else 0.0
    if MIN_LIFE_SECONDS <= lived < TOKEN_TTL_SECONDS:
        _LIVED[slug] = lived
    forget_headers(slug)


def login_left(source) -> float | None:
    """Сколько секунд ещё можно читать с этим входом. None — входа нет.

    Срок называет сам вход (JWT), а если молчит — судим по тому, сколько прожил прошлый.
    """
    slug = source.slug or source.url_match
    cached = _TOKENS.get(slug)
    if not cached or not cached[1]:
        return None
    moment, headers = cached
    sides = [(_TOKENS.get(f"{slug}|{part}") or (0.0, {}))[1] for part in source.graphql.capture_also]
    said = [end for end in map(_said_to_end, (headers, *sides)) if end is not None]
    if not said and slug in _LIVED:
        said = [moment + _LIVED[slug]]
    return min([moment + TOKEN_TTL_SECONDS, *said]) - time.time()


def _said_to_end(headers: Mapping[str, str]) -> float | None:
    """Когда вход кончится — по его же словам (`exp` в JWT). Не сказано — None."""
    ends = []
    for value in headers.values():
        parts = (str(value).split() or [""])[-1].split(".")
        if len(parts) != 3:
            continue
        try:
            said = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
            ends.append(float(said["exp"]))
        except (ValueError, KeyError, TypeError):
            continue            # не JWT или без срока
    return min(ends, default=None)


def cached_headers(source, *, ttl_seconds: int = TOKEN_TTL_SECONDS) -> dict[str, str] | None:
    """Недавно снятый вход сайта — без открытия вкладок. None — свежего нет."""
    cached = _TOKENS.get(source.slug or source.url_match)
    if cached and cached[1] and time.time() - cached[0] < ttl_seconds:
        return dict(cached[1])
    return None


def cached_side_headers(source, *,
                        ttl_seconds: int = TOKEN_TTL_SECONDS) -> dict[str, dict[str, str]] | None:
    """Недавний вход остальных серверов сайта (`capture_also`). None — свежего нет."""
    slug = source.slug or source.url_match
    found: dict[str, dict[str, str]] = {}
    for part in source.graphql.capture_also:
        cached = _TOKENS.get(f"{slug}|{part}")
        if not cached or time.time() - cached[0] >= ttl_seconds:
            return None
        found[part] = dict(cached[1])
    return found


def headers_for_site(context, source, *, ttl_seconds: int = TOKEN_TTL_SECONDS) -> dict[str, str]:
    """Заголовки входа для запросов к этому сайту.

    Сначала смотрим, не снимали ли недавно. Потом — живую вкладку сайта. Если её
    нет, открываем свою, забираем токен и закрываем.
    """
    slug = source.slug or source.url_match
    cached = _TOKENS.get(slug)
    if cached and time.time() - cached[0] < ttl_seconds:
        return dict(cached[1])

    refused = _REFUSED.get(slug)
    if refused is not None and time.time() - refused < LOGIN_RETRY_SECONDS:
        raise SignInNeeded(REFUSED_TEXT)

    going = RENEWALS.pop(slug, None)
    if going is not None:
        # Вкладка уже идёт за свежим входом: вторая перезагрузка сбила бы первую.
        _wait_for(lambda: going.complete, going.page, DEFAULT_WAIT_MS)
        going.stop()
        if going.complete:
            return keep_login(source, going.found)

    parts = login_parts(source)
    live = _live_tab(context, source)
    if (live is None and _login_tab(context, source) is not None) or _on_login_page(live, source):
        # Сайт уже ждёт входа во вкладке: перезагрузка стёрла бы то, что вы вводите.
        _REFUSED[slug] = time.time()
        raise SignInNeeded(WAITING_TEXT)
    try:
        if live is not None:
            found = capture_many(live, parts, trigger=source.graphql.refresh_button)
        else:
            found = _from_own_tab(context, source, parts)
        return keep_login(source, found)
    except SessionExpired as exc:
        _REFUSED[slug] = time.time()
        raise SignInNeeded(str(exc)) from exc


def login_parts(source) -> tuple[str, ...]:
    """По каким запросам страницы снимать вход: основной сервер и остальные (`capture_also`)."""
    return (source.graphql.capture or "/graphql", *source.graphql.capture_also)


def keep_login(source, found: Mapping[str, Mapping[str, str]]) -> dict[str, str]:
    """Запоминает снятый вход сайта (со всеми его серверами) и возвращает основной."""
    slug = source.slug or source.url_match
    main, *others = login_parts(source)
    headers = _signed_in(found[main])
    _REFUSED.pop(slug, None)
    moment = time.time()
    _TOKENS[slug] = (moment, dict(headers))
    for part in others:
        _TOKENS[f"{slug}|{part}"] = (moment, dict(found.get(part) or {}))
    return headers


def tab_to_renew(context, source):
    """Вкладка, которую можно отправить за свежим входом. На странице входа её не трогаем:
    перезагрузка стёрла бы то, что вводит человек."""
    live = _live_tab(context, source)
    return None if live is None or _on_login_page(live, source) else live


def side_headers(context, source, *,
                 ttl_seconds: int = TOKEN_TTL_SECONDS) -> dict[str, dict[str, str]]:
    """Вход для остальных серверов сайта (`capture_also`), снятый вместе с основным.

    У Echo поиск и цены живут на разных серверах: токен общий, а ключ свой.
    Сервер, к которому страница не обратилась, получает пустые заголовки —
    без него бот обходится (у Echo — присылает грузы без цены).
    """
    parts = source.graphql.capture_also
    if not parts:
        return {}
    slug = source.slug or source.url_match
    keys = {part: f"{slug}|{part}" for part in parts}
    fresh = all(key in _TOKENS and time.time() - _TOKENS[key][0] < ttl_seconds
                for key in keys.values())
    if not fresh:
        _TOKENS.pop(slug, None)
        headers_for_site(context, source, ttl_seconds=ttl_seconds)
    return {part: dict((_TOKENS.get(key) or (0.0, {}))[1]) for part, key in keys.items()}


@contextmanager
def site_page(context, source) -> Iterator:
    """Вкладка сайта для запросов изнутри: живая, а если её нет — своя на время."""
    slug = source.slug or source.url_match
    live = _live_tab(context, source)
    if live is not None:
        _REFUSED.pop(slug, None)
        yield live
        return
    if _login_tab(context, source) is not None:
        raise SignInNeeded(WAITING_TEXT)
    refused = _REFUSED.get(slug)
    if refused is not None and time.time() - refused < LOGIN_RETRY_SECONDS:
        raise SignInNeeded(REFUSED_TEXT)
    _refuse_own_tab_in_the_program()
    LOG.info("%s: открываю свою вкладку для запроса", source.name or source.slug)
    page = context.new_page()
    try:
        page.goto(source.find_loads_url, wait_until="domcontentloaded")
        yield page
    except SessionExpired as exc:
        # Только что открытую вкладку сайт не пустил: это не протухший токен, а просьба войти.
        _REFUSED[slug] = time.time()
        raise SignInNeeded(str(exc)) from exc
    finally:
        try:
            page.close()
        except Exception as exc:  # noqa: BLE001 — вкладку мог закрыть кто-то ещё
            LOG.debug("Свою вкладку не закрыли: %s", exc)


def _refuse_own_tab_in_the_program() -> None:
    """В программе вкладки создаёт только окно: иначе они всплывали бы отдельными окнами.

    Это не просьба войти: вкладка могла просто ещё не открыться, и как только она окажется
    на сайте, чтение пойдёт само. Если так и не окажется, через минуту придёт «не ищет».
    """
    if embedded.active():
        raise FetchError(NO_TAB_TEXT)


def _live_tab(context, source):
    """Вкладка сайта, с которой Playwright действительно может работать.

    У усыплённой вкладки адрес пустой — такая не годится. Из живых — вкладка биржи (самый
    короткий адрес, без фильтров направления): вкладки направлений окно освежает в фоне, а
    30.11 одну усыпило посреди запроса Uber («Target page… has been closed»).
    Вкладки на странице входа — в последнюю очередь: 2.12 вкладка CH на `/login` (самый
    короткий адрес) после удачного автовхода 5 минут держала CH в «ждёт входа».
    """
    match = source.url_match or ""
    mark = getattr(getattr(source, "login", None), "page_match", "") or ""
    live = [page for page in list(getattr(context, "pages", []) or [])
            if match and match in (getattr(page, "url", "") or "")]
    if not live:
        return None
    return min(live, key=lambda page: (looks_like_login(page.url, mark), len(page.url)))


def _on_login_page(page, source) -> bool:
    """Вкладка сайта на деле показывает вход: адрес у Playwright бывает старым, а у некоторых
    бирж вход живёт на их же адресе — тогда узнаём его по полю пароля."""
    mark = getattr(getattr(source, "login", None), "page_match", "") or ""
    if page is None:
        return False
    try:
        if mark and mark in str(page.evaluate("() => location.href") or ""):
            return True
        return page.evaluate(SHOWS_PASSWORD_JS) is True
    except Exception as exc:  # noqa: BLE001 — не узнали — значит, не на входе
        LOG.debug("Адрес вкладки не прочитался: %s", exc)
        return False


def _login_tab(context, source):
    """Открытая страница входа этого сайта (Okta, Auth0 и т. п.), если она есть."""
    mark = getattr(getattr(source, "login", None), "page_match", "") or ""
    if not mark:
        return None
    for page in list(getattr(context, "pages", []) or []):
        if mark in (getattr(page, "url", "") or ""):
            return page
    return None


def _from_own_tab(context, source, parts: tuple[str, ...]) -> dict[str, dict[str, str]]:
    """Открывает свою вкладку сайта, снимает токен и закрывает её."""
    _refuse_own_tab_in_the_program()
    LOG.info("%s: открываю свою вкладку, чтобы войти", source.name or source.slug)
    page = context.new_page()
    try:
        return capture_many(
            page, parts, nudge=False,
            start=lambda: page.goto(source.find_loads_url, wait_until="domcontentloaded"),
        )
    finally:
        try:
            page.close()
        except Exception as exc:  # noqa: BLE001 — вкладку мог закрыть кто-то ещё
            LOG.debug("Свою вкладку не закрыли: %s", exc)


class Overheard:
    """Слушает запросы страницы, пока не снимет заголовки каждого сервера из `parts`."""

    def __init__(self, page, parts: tuple[str, ...]) -> None:
        self.page = page
        self.started = time.time()
        self.found: dict[str, dict[str, str]] = {part: {} for part in parts}
        # Пока заголовки одного запроса читаются, страница успевает послать ещё —
        # второй раз тот же сервер не читаем.
        self._asking: set[str] = set()
        self._over = False
        page.on("request", self._remember)

    @property
    def complete(self) -> bool:
        return all(headers.get("authorization") for headers in self.found.values())

    def stop(self) -> None:
        """Больше не слушаем: запросы, пришедшие после, не трогаем."""
        self._over = True
        try:
            self.page.remove_listener("request", self._remember)
        except Exception as exc:  # noqa: BLE001 — вкладку могли закрыть
            LOG.debug("Слушателя не сняли: %s", exc)

    def _remember(self, request) -> None:
        url = getattr(request, "url", "") or ""
        waiting = [part for part, headers in self.found.items()
                   if part in url and not headers and part not in self._asking]
        if self._over or not waiting:
            return
        self._asking.update(waiting)
        try:
            headers = request.all_headers()
        except Exception as exc:  # noqa: BLE001 — подслушивание не должно ломать опрос
            LOG.debug("Заголовки запроса не прочитались: %s", exc)
            self._asking.difference_update(waiting)
            return
        for part in waiting:
            self.found[part] = {name: value for name, value in headers.items() if name in WANTED}


def capture_headers(page, url_part: str, *, trigger: str = "",
                    wait_ms: int = DEFAULT_WAIT_MS, nudge: bool = True,
                    start=None) -> dict[str, str]:
    """Ждёт запрос страницы на `url_part` и возвращает его заголовки."""
    found = capture_many(page, (url_part,), trigger=trigger, wait_ms=wait_ms,
                         nudge=nudge, start=start)
    return _signed_in(found[url_part])


def capture_many(page, parts: tuple[str, ...], *, trigger: str = "",
                 wait_ms: int = DEFAULT_WAIT_MS, nudge: bool = True,
                 start=None) -> dict[str, dict[str, str]]:
    """Ждёт запросы страницы на каждый из `parts` и возвращает их заголовки.

    Всё снимается за одну перезагрузку: страница сама ходит на все свои серверы.

    :param trigger: кнопка, которой страницу просят сходить на сервер. Если её
        нет, страница просто перезагружается.
    :param nudge: False — ничего не нажимать: своя, только что открытая вкладка
        и так сходит на сервер при загрузке.
    :param start: что сделать после подписки, чтобы страница пошла на сервер
        (например открыть адрес). Подписываться надо раньше — иначе первый же
        запрос пролетит мимо.
    """
    heard = Overheard(page, parts)
    try:
        if start is not None:
            start()
        if nudge:
            _nudge(page, trigger)
        _wait_for(lambda: heard.complete, page, wait_ms)
    finally:
        heard.stop()
    return {part: dict(headers) for part, headers in heard.found.items()}


def _signed_in(headers: Mapping[str, str]) -> dict[str, str]:
    """Заголовки входа; без токена — это просьба войти, а не сбой."""
    if not headers.get("authorization"):
        raise SessionExpired(
            "сайт не дал войти: откройте его в браузере, где работает бот, и войдите заново"
        )
    return dict(headers)


def _nudge(page, trigger: str) -> None:
    """Просит страницу сходить на сервер — кнопкой обновления или перезагрузкой."""
    if trigger:
        try:
            button = page.locator(trigger).first
            if button.count():
                button.click(timeout=8_000)
                return
        except Exception as exc:  # noqa: BLE001 — кнопки нет или она занята
            LOG.debug("Кнопка обновления не нажалась: %s", exc)
    try:
        page.reload(wait_until="domcontentloaded")
    except Exception as exc:  # noqa: BLE001 — перезагрузка тоже не обязана удаться
        LOG.debug("Страница не перезагрузилась: %s", exc)


def _wait_for(ready, page, wait_ms: int) -> None:
    deadline = time.monotonic() + wait_ms / 1000
    while not ready() and time.monotonic() < deadline:
        try:
            page.wait_for_timeout(STEP_MS)
        except Exception:  # noqa: BLE001 — вкладка не отвечает, ждать нечего
            return

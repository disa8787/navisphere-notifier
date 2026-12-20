"""Google Chat: груз в рабочий чат одним нажатием в Telegram.

Под уведомлением о грузе включённой биржи есть кнопка «💬 В G-chat». Нажали — в чат
Google Chat уходит текст по шаблону биржи («<номер> - d», ссылка на груз или оба), от
вашего имени. Пишет расширение в вашем обычном браузере, где Google Chat у вас и так
открыт (`gchat_relay.py`, `gchat_extension.py`); запасной путь — из Chrome бота
(`"via": "bot_browser"`). Паролей и кук Google у бота нет. Сообщение уходит по нажатию
кнопки или автоотправкой, если её включили.

Настройка — в search.json, блок `gchat`, или во вкладке «G-chat» меню:
{"url": "https://chat.google.com/room/…", "template": "{load_id} - d", "boards": ["ch", "uber"],
 "chats": {"uber": {"url": "https://chat.google.com/room/…", "template": "{link}"}}}
В шаблоне: {load_id}, {link}, {route}, {rate}, {board}. Общий чат — командой `/gchat <ссылка>`.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import re
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Mapping

from . import history
from .editing import EDITS
from .errors import ConfigError

LOG = logging.getLogger(__name__)

DEFAULT_TEMPLATE = "{load_id} - d"
DEFAULT_BOARDS = ("ch", "echo")
# Что можно отправлять в чат само: у CH — по способу брони, у остальных — всё с биржи.
CH_CONTACT = "ch_contact"
CH_ONLINE = "ch_online"
ECHO = "echo"
UBER = "uber"
EMERGE = "emerge"
ARRIVE = "arrive"
CHANNELS = (CH_CONTACT, CH_ONLINE, ECHO, UBER, EMERGE, ARRIVE)
CHANNEL_NAMES = {CH_CONTACT: "CH — Contact CHR", CH_ONLINE: "CH — Online only", ECHO: "Echo",
                 UBER: "Uber", EMERGE: "Emerge", ARRIVE: "Arrive"}
# Биржа → её канал автоотправки (у CH их два, по способу брони).
BOARD_CHANNELS = {"echo": ECHO, "uber": UBER, "emerge": EMERGE, "arrive": ARRIVE}
CALLBACK_PREFIX = "gchat:"
CHAT_URL = re.compile(r"^https://(chat\.google\.com|mail\.google\.com/chat)/\S*$", re.I)
CHAT_LINK_HINT = ("нужна ссылка на чат из адресной строки Google Chat: "
                  "https://chat.google.com/room/… или https://chat.google.com/dm/…")
# Номер чата в адресе: «…/room/AAA», «…/dm/AAA», «…/app/chat/AAA», «#chat/space/AAA».
CHAT_KEY = re.compile(r"/(room|dm|space|chat)/([A-Za-z0-9_-]{6,})")
BOARD_SLUG = re.compile(r"^[a-z0-9_-]{1,24}$")
# Что можно вставить в текст сообщения.
PLACEHOLDERS = ("load_id", "link", "route", "rate", "board")
MAX_TEMPLATE_LENGTH = 300
SIGN_IN_HOST = "accounts.google.com"
# Поле ввода Google Chat — редактируемый блок; ищем его во всех фреймах страницы.
COMPOSE = ('div[role="textbox"][contenteditable="true"]',
           '[contenteditable="true"][aria-label]')
PAGE_WAIT_MS = 30_000
BOX_WAIT_MS = 20_000
SENT_WAIT_MS = 6_000
STEP_MS = 250
# Второе нажатие на ту же кнопку вскоре после первого — скорее случайность: брокеру
# второй такой же номер не нужен.
REPEAT_SECONDS = 10 * 60
# Сколько последних грузов помнить со ссылкой и маршрутом — чтобы нажатие не читало ленту.
KNOWN_LOADS = 2000
# Столько чатов расширение держит открытыми: каждый — вкладка Google Chat в памяти.
MAX_OPEN_CHATS = 8
BUTTON_TEXT = "💬 В G-chat"
SENT_TEXT = "✅ Отправлено в G-chat"


class GChatError(Exception):
    """Не вышло написать в чат — текст причины уходит человеку."""


VIA_EXTENSION = "extension"
VIA_BOT_BROWSER = "bot_browser"


@dataclass(frozen=True)
class BoardChat:
    """Свой чат и свой текст биржи. Пустое — берётся общее."""

    url: str = ""
    template: str = ""


@dataclass(frozen=True)
class GChatSettings:
    url: str = ""
    template: str = DEFAULT_TEMPLATE
    boards: tuple[str, ...] = DEFAULT_BOARDS
    # Кто печатает: расширение в вашем браузере или Chrome бота.
    via: str = VIA_EXTENSION
    # Автоотправка: какие грузы уходят в чат сами (CHANNELS). По умолчанию — никакие.
    autosend: frozenset = frozenset()
    # Свои чаты и тексты бирж: (биржа, BoardChat) — например Uber в отдельный чат ссылкой.
    chats: tuple[tuple[str, BoardChat], ...] = ()

    @classmethod
    def parse(cls, raw: Any) -> "GChatSettings":
        data = raw if isinstance(raw, Mapping) else {}
        boards = data.get("boards")
        return cls(
            url=str(data.get("url") or "").strip(),
            template=str(data.get("template") or DEFAULT_TEMPLATE),
            boards=(tuple(str(slug).strip().lower() for slug in boards if str(slug).strip())
                    if isinstance(boards, (list, tuple)) else DEFAULT_BOARDS),
            via=(VIA_BOT_BROWSER if str(data.get("via") or "").strip() == VIA_BOT_BROWSER
                 else VIA_EXTENSION),
            autosend=_channels(data.get("autosend")),
            chats=_board_chats(data.get("chats")),
        )

    def chat_of(self, slug: str) -> BoardChat:
        return dict(self.chats).get(str(slug or "").lower(), BoardChat())

    def url_for(self, slug: str = "") -> str:
        """Куда писать про груз этой биржи: её чат, а если своего нет — общий."""
        return self.chat_of(slug).url or self.url

    def template_for(self, slug: str = "") -> str:
        return self.chat_of(slug).template or self.template

    def offered_for(self, slug: str) -> bool:
        """Показывать ли кнопку под грузом этой биржи."""
        return str(slug or "").lower() in self.boards

    def open_chats(self) -> tuple[str, ...]:
        """Чаты, которые расширению держать открытыми: куда пишут кнопки (без повторов)."""
        if self.via != VIA_EXTENSION:
            return ()
        chats = {chat_key(url): url for url in map(self.url_for, reversed(self.boards))
                 if chat_key(url)}
        return tuple(reversed(chats.values()))[:MAX_OPEN_CHATS]

    def wants(self, load) -> bool:
        """Уходит ли этот груз в чат сам."""
        channel = channel_of(load)
        return bool(channel) and channel in self.autosend and self.offered_for(load.source)

    def text_for(self, load_id: str, *, slug: str = "", link: str = "", route: str = "",
                 rate: str = "", board: str = "") -> str:
        """Текст сообщения по шаблону биржи: «{load_id} - d», «{link}» и так далее."""
        template = self.template_for(slug)
        if "{link}" in template and not link:
            # Ссылки нет (старая кнопка, груз давно ушёл из ленты) — хотя бы номер.
            template = template.replace("{link}", "" if "{load_id}" in template else "{load_id}")
        values = {"load_id": str(load_id).strip(), "link": link, "route": route,
                  "rate": rate, "board": board}
        for name, value in values.items():
            template = template.replace("{" + name + "}", str(value or ""))
        return " ".join(template.split())

    def as_dict(self) -> dict:
        return {"url": self.url, "template": self.template, "boards": list(self.boards),
                "via": self.via,
                "autosend": {channel: channel in self.autosend for channel in CHANNELS},
                "chats": {slug: {"url": chat.url, "template": chat.template}
                          for slug, chat in self.chats if chat.url or chat.template}}


def channel_of(load) -> str:
    """CH различаем по способу брони; груз CH без пометки считаем Contact CHR."""
    source = str(getattr(load, "source", "") or "").lower()
    if source == "ch":
        return CH_ONLINE if getattr(load, "kind", "") == "online" else CH_CONTACT
    return BOARD_CHANNELS.get(source, "")


def _board_of(channel: str) -> str:
    return "ch" if channel in (CH_CONTACT, CH_ONLINE) else channel


def _channels(raw: Any) -> frozenset:
    """Старый формат «autosend: true» значил «все грузы CH»."""
    if raw is True:
        return frozenset({CH_CONTACT, CH_ONLINE})
    if isinstance(raw, Mapping):
        return frozenset(channel for channel in CHANNELS if raw.get(channel) is True)
    if isinstance(raw, (list, tuple)):
        return frozenset(channel for channel in CHANNELS if channel in raw)
    return frozenset()


def _board_chats(raw: Any) -> tuple[tuple[str, BoardChat], ...]:
    """Свои чаты бирж из search.json; чужие адреса молча не берём."""
    if not isinstance(raw, Mapping):
        return ()
    found = []
    for slug, chat in raw.items():
        name = str(slug or "").strip().lower()
        if not BOARD_SLUG.match(name) or not isinstance(chat, Mapping):
            continue
        url = str(chat.get("url") or "").strip()
        board = BoardChat(url=url if CHAT_URL.match(url) else "",
                          template=str(chat.get("template") or "").strip()[:MAX_TEMPLATE_LENGTH])
        if board.url or board.template:
            found.append((name, board))
    return tuple(sorted(found))


def chat_key(url: str) -> str:
    """Номер чата из адреса: по нему узнаём один и тот же чат в разных ссылках."""
    found = CHAT_KEY.search(str(url or ""))
    return found.group(2) if found else ""


def read_settings(search_path: Path) -> GChatSettings:
    """Настройки G-chat из search.json. Файл не читается — кнопки просто не будет."""
    try:
        data = json.loads(Path(search_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return GChatSettings()
    return GChatSettings.parse(data.get("gchat") if isinstance(data, Mapping) else None)


def brokers(search_path: Path) -> list[dict]:
    """Биржи и чат каждой: куда уйдёт её груз, свой это чат или общий, есть ли кнопка."""
    try:
        data = json.loads(Path(search_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    settings = GChatSettings.parse(data.get("gchat"))
    found = []
    for source in data.get("sources") or []:
        slug = str(source.get("slug") or "").lower()
        if not slug:
            continue
        url = settings.url_for(slug)
        found.append({"slug": slug, "name": str(source.get("name") or slug), "url": url,
                      "key": chat_key(url), "own": bool(settings.chat_of(slug).url),
                      "button": settings.offered_for(slug)})
    return found


def set_url(search_path: Path, url: str) -> GChatSettings:
    """Запоминает, в какой чат писать. Перед правкой — снимок для отката."""
    return _change(search_path, "G-chat: новый чат", url=_chat_link(url))


def set_autosend(search_path: Path, on: bool, channel: str = "") -> GChatSettings:
    """Включает или выключает автоотправку — одного вида или всех. Перед правкой — снимок."""
    if channel and channel not in CHANNELS:
        raise ConfigError(f"не знаю, что такое «{channel}»: есть {', '.join(CHANNELS)}")
    settings = read_settings(search_path)
    current = settings.autosend
    if channel:
        wanted = {channel}
    elif on:
        # «Все» — это биржи, под чьими грузами есть кнопка: остальные чат и не видит.
        wanted = {name for name in CHANNELS if settings.offered_for(_board_of(name))}
    else:
        wanted = set(CHANNELS)
    chosen = frozenset(current | wanted) if on else frozenset(current - wanted)
    what = CHANNEL_NAMES[channel] if channel else "все"
    reason = f"G-chat: автоотправка ({what}) " + ("включена" if on else "выключена")
    return _change(search_path, reason, autosend=chosen)


def update(search_path: Path, changes: Mapping[str, Any]) -> GChatSettings:
    """Правка из меню: общий чат и текст, биржи с кнопкой, свои чаты бирж, автоотправка.

    Всё проверяется до записи: неверная ссылка не портит остальные настройки.
    """
    current = read_settings(search_path)
    fields: dict[str, Any] = {}
    said: list[str] = []
    if "url" in changes:
        fields["url"] = _chat_link(changes.get("url"), allow_empty=True)
        said.append("общий чат")
    if "template" in changes:
        fields["template"] = _template(changes.get("template")) or DEFAULT_TEMPLATE
        said.append("текст")
    if "boards" in changes:
        fields["boards"] = _slugs(changes.get("boards"))
        said.append("биржи с кнопкой")
    if "chats" in changes:
        fields["chats"] = _merged_chats(current, changes.get("chats"))
        said.append("чаты бирж")
        # Выбрали бирже чат — значит, туда и пишем: кнопка под её грузами появляется сама.
        chosen = [str(slug).strip().lower() for slug, chat in changes["chats"].items()
                  if str(chat.get("url") or "").strip()]
        if chosen and "boards" not in changes:
            fields["boards"] = tuple(dict.fromkeys((*current.boards, *chosen)))
    if "autosend" in changes:
        fields["autosend"] = _merged_autosend(current, changes.get("autosend"))
        said.append("автоотправка")
    if not fields:
        raise ConfigError("нечего менять")
    return _change(search_path, "G-chat: " + ", ".join(said), **fields)


def _chat_link(value: Any, *, allow_empty: bool = False) -> str:
    link = str(value or "").strip()
    if allow_empty and not link:
        return ""
    if not CHAT_URL.match(link):
        raise ConfigError(CHAT_LINK_HINT)
    return link


def _template(value: Any) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > MAX_TEMPLATE_LENGTH:
        raise ConfigError(f"текст длиннее {MAX_TEMPLATE_LENGTH} знаков")
    return text


def _slugs(value: Any) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise ConfigError("биржи — списком")
    slugs = tuple(dict.fromkeys(str(slug or "").strip().lower() for slug in value))
    wrong = [slug for slug in slugs if not BOARD_SLUG.match(slug)]
    if wrong:
        raise ConfigError(f"непонятная биржа: {wrong[0][:30]}")
    return slugs


def _merged_chats(current: GChatSettings, value: Any) -> tuple[tuple[str, BoardChat], ...]:
    """Меняются только названные биржи; пустая ссылка — снова общий чат."""
    if not isinstance(value, Mapping):
        raise ConfigError("чаты бирж — объектом {биржа: {url, template}}")
    chats = dict(current.chats)
    for slug, change in value.items():
        name = str(slug or "").strip().lower()
        if not BOARD_SLUG.match(name) or not isinstance(change, Mapping):
            raise ConfigError(f"непонятная биржа: {str(slug)[:30]}")
        before = chats.get(name, BoardChat())
        board = BoardChat(
            url=(_chat_link(change.get("url"), allow_empty=True) if "url" in change
                 else before.url),
            template=_template(change.get("template")) if "template" in change
            else before.template)
        if board.url or board.template:
            chats[name] = board
        else:
            chats.pop(name, None)
    return tuple(sorted(chats.items()))


def _merged_autosend(current: GChatSettings, value: Any) -> frozenset:
    if not isinstance(value, Mapping):
        raise ConfigError("автоотправка — объектом {канал: да/нет}")
    chosen = set(current.autosend)
    for channel, on in value.items():
        if channel not in CHANNELS:
            raise ConfigError(f"не знаю, что такое «{str(channel)[:30]}»")
        if on is True:
            chosen.add(channel)
        else:
            chosen.discard(channel)
    return frozenset(chosen)


def _change(search_path: Path, reason: str, **changes) -> GChatSettings:
    path = Path(search_path)
    with EDITS:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ConfigError(f"search.json не читается: {exc}") from exc
        updated = replace(GChatSettings.parse(data.get("gchat")), **changes)
        history.snapshot(path, reason)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps({**data, "gchat": updated.as_dict()},
                                        ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    return updated


def callback_data(load_id: str, slug: str = "") -> str:
    """Что кнопка присылает боту: биржа и номер. Telegram ограничивает это 64 байтами."""
    board = str(slug or "").strip().lower()
    data = CALLBACK_PREFIX + (f"{board}:" if board else "") + str(load_id).strip()
    return data if len(data.encode("utf-8")) <= 64 else ""


def parse_callback(data: str) -> tuple[str, str]:
    """«gchat:uber:2219733» → («uber», «2219733»); старая «gchat:514873219» — без биржи."""
    rest = str(data or "")[len(CALLBACK_PREFIX):]
    slug, _, number = rest.partition(":")
    if number and BOARD_SLUG.match(slug):
        return slug, number
    return "", rest


def sent_markup(message: Mapping[str, Any] | None, data: str, at: str) -> dict | None:
    """Кнопки того же сообщения, где нажатая говорит «✅ Отправлено». None — её там нет."""
    rows = ((message or {}).get("reply_markup") or {}).get("inline_keyboard") or []
    if not any(button.get("callback_data") == data for row in rows for button in row):
        return None
    return {"inline_keyboard": [
        [{**button, "text": f"{SENT_TEXT} · {at}"} if button.get("callback_data") == data
         else dict(button) for button in row] for row in rows]}


@dataclass(frozen=True)
class _Send:
    """Одна отправка: что, куда и под каким сообщением Telegram нажали."""

    key: str
    url: str
    text: str
    auto: bool
    data: str = ""
    message: Mapping[str, Any] | None = None
    asked_at: float = 0.0


class GChatPoster:
    """Отправки в G-chat — в своих потоках: у каждого чата своя очередь.

    Основной цикл занят биржами и G-chat не ждёт, а чат одного брокера не ждёт чата
    другого: нажали — номер уходит сразу. В одном чате порядок сохраняется.
    """

    def __init__(self, *, settings: Callable[[], GChatSettings], tell: Callable[[str], None],
                 write: Callable[[str, str], None],
                 lookup: Callable[[str, str], Mapping[str, Any]] | None = None,
                 mark: Callable[[int, dict], bool] | None = None,
                 line_of: Callable[[str], str] | None = None,
                 warm: Callable[[], None] | None = None) -> None:
        """
        :param mark: поменять кнопки под сообщением Telegram (номер сообщения, кнопки).
        :param line_of: в какой очереди писать в этот чат; по умолчанию у чата — своя.
        :param warm: груз с кнопкой показан — вкладкам чатов пора быть наготове.
        """
        self._settings = settings
        self._tell = tell
        self._write = write
        self._mark = mark
        self._line_of = line_of or (lambda url: chat_key(url) or url)
        self._warm = warm
        # Что известно о грузе по бирже и номеру (ссылка, маршрут) — из ленты отправленного.
        self._lookup = lookup
        self._known: OrderedDict[tuple[str, str], dict] = OrderedDict()
        self._lines: dict[str, queue.Queue] = {}
        self._recent: dict[str, float] = {}
        self._lock = threading.Lock()
        self._told_no_chat = False
        # Последние отправки — их показывает окошко расширения.
        self._history: deque = deque(maxlen=10)

    @property
    def recent(self) -> list[dict]:
        """Последние отправки, свежие сверху: время, текст, ушло ли, сама или кнопкой."""
        with self._lock:
            return list(reversed(self._history))

    def _log(self, text: str, *, ok: bool, auto: bool, reason: str = "") -> None:
        with self._lock:
            self._history.append({"at": time.strftime("%H:%M"), "text": text, "ok": ok,
                                  "auto": auto, "reason": reason[:120]})

    def remember(self, load_id: str, details: Mapping[str, Any]) -> None:
        """Груз показан с кнопкой: его ссылка и маршрут — под рукой, лента не нужна."""
        with self._lock:
            self._known[(str(details.get("slug") or "").lower(), str(load_id))] = dict(details)
            while len(self._known) > KNOWN_LOADS:
                self._known.popitem(last=False)

    def warm(self) -> None:
        """Сейчас могут нажать кнопку — чаты брокеров должны быть открыты."""
        if self._warm is None:
            return
        try:
            self._warm()
        except Exception as exc:  # noqa: BLE001 — не готовы — откроются по нажатию
            LOG.debug("G-chat: вкладки не проверились: %s", exc)

    def submit(self, load_id: str, *, slug: str = "", auto: bool = False,
               details: Mapping[str, Any] | None = None, now: float | None = None,
               message: Mapping[str, Any] | None = None) -> str:
        """Ставит груз в очередь. Возвращает короткий ответ для всплывашки в Telegram.

        :param slug: биржа груза — от неё зависят чат и текст.
        :param auto: это автоотправка, а не нажатие: об удаче бот молчит (груз и так
            пришёл уведомлением), об ошибке — пишет.
        :param details: ссылка, маршрут, ставка — для текста по шаблону.
        :param message: сообщение Telegram, под которым нажали: после отправки его кнопка
            скажет «✅ Отправлено».
        """
        asked_at = time.monotonic()
        settings = self._settings()
        load = str(load_id or "").strip()
        if not load:
            return "У груза нет номера — писать нечего."
        info = dict(details or {}) or self._found(slug, load)
        # Старая кнопка без биржи: её биржу знает лента отправленного.
        slug = str(slug or info.get("slug") or "").lower()
        url = settings.url_for(slug)
        if not url:
            if auto:
                if not self._told_no_chat:
                    self._told_no_chat = True
                    self._say("⚠️ Автоотправка в G-chat включена, но чат не задан — "
                              "пришлите боту /gchat ссылка")
                return ""
            return "Сначала пришлите боту ссылку на чат: /gchat ссылка"
        text = settings.text_for(load, slug=slug, link=str(info.get("link") or ""),
                                 route=str(info.get("route") or ""),
                                 rate=str(info.get("rate") or ""),
                                 board=str(info.get("board") or ""))
        key = f"{slug}:{load}"
        moment = time.time() if now is None else now
        with self._lock:
            if moment - self._recent.get(key, 0.0) < REPEAT_SECONDS:
                return "" if auto else f"«{text}» уже отправлял только что."
            self._recent[key] = moment
            self._line(self._line_of(url)).put(_Send(
                key=key, url=url, text=text, auto=auto, message=message, asked_at=asked_at,
                data=_pressed_data(message, load)))
        return f"Пишу в G-chat: {text}"

    def _found(self, slug: str, load_id: str) -> dict:
        with self._lock:
            known = self._known.get((str(slug or "").lower(), load_id))
        if known is not None:
            return dict(known)
        if self._lookup is None:
            return {}
        try:
            return dict(self._lookup(slug, load_id) or {})
        except Exception as exc:  # noqa: BLE001 — без ссылки напишем номер
            LOG.debug("G-chat: груз %s в ленте не нашёлся: %s", load_id, exc)
            return {}

    def _line(self, name: str) -> queue.Queue:
        """Очередь чата; первая отправка заводит ей поток."""
        jobs = self._lines.get(name)
        if jobs is None:
            jobs = self._lines[name] = queue.Queue()
            threading.Thread(target=self._work, args=(jobs,), name="gchat", daemon=True).start()
        return jobs

    def _work(self, jobs: queue.Queue) -> None:
        while True:
            self._send(jobs.get())

    def _send(self, job: _Send) -> None:
        label = "Автоотправка G-chat" if job.auto else "G-chat"
        try:
            self._write(job.url, job.text)
        except Exception as exc:  # noqa: BLE001 — человеку причину, боту работать дальше
            reason = str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__
            LOG.error("%s: «%s» не отправил: %s", label, job.text, reason)
            with self._lock:
                self._recent.pop(job.key, None)     # можно нажать ещё раз
            self._log(job.text, ok=False, auto=job.auto, reason=reason)
            self._say(f"⚠️ {label}: «{job.text}» не отправил — {reason}")
            return
        LOG.info("%s: отправил «%s» — в чате через %.2f с", label, job.text,
                 time.monotonic() - job.asked_at)
        self._log(job.text, ok=True, auto=job.auto)
        if not job.auto and not self._button_says_sent(job):
            self._say(f"💬 G-chat: «{job.text}» отправлено.")

    def _button_says_sent(self, job: _Send) -> bool:
        """«✅ Отправлено» — на самой кнопке: отдельное сообщение только засоряло бы чат."""
        markup = sent_markup(job.message, job.data, time.strftime("%H:%M"))
        message_id = (job.message or {}).get("message_id")
        if self._mark is None or markup is None or not message_id:
            return False
        try:
            return bool(self._mark(int(message_id), markup))
        except Exception as exc:  # noqa: BLE001 — скажем отдельным сообщением
            LOG.debug("Кнопка под грузом не поменялась: %s", exc)
            return False

    def _say(self, text: str) -> None:
        try:
            self._tell(text)
        except Exception as exc:  # noqa: BLE001 — не сказали, но в журнале есть
            LOG.debug("Ответ про G-chat не ушёл: %s", exc)


class ChromeChat:
    """Пишет в Google Chat из вкладки Chrome бота. Живёт в потоке GChatPoster."""

    def __init__(self, port: int, *, playwright_factory=None) -> None:
        self.port = int(port)
        self._factory = playwright_factory
        self._playwright = None
        self._browser = None

    def __call__(self, url: str, text: str) -> None:
        page = self._page_for(url)
        if SIGN_IN_HOST in (page.url or ""):
            raise GChatError("в браузере бота не выполнен вход в Google — откройте "
                             "chat.google.com в нём и войдите")
        box = _compose_box(page)
        box.click(timeout=BOX_WAIT_MS)
        box.fill(text, timeout=BOX_WAIT_MS)
        if text not in (box.inner_text(timeout=BOX_WAIT_MS) or ""):
            box.press("Control+A")
            page.keyboard.type(text)
        box.press("Enter")
        _wait_until_sent(page, box)

    def _page_for(self, url: str):
        context = self._context()
        wanted = chat_key(url)
        for page in list(context.pages):
            if wanted and chat_key(page.url or "") == wanted:
                return page
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=PAGE_WAIT_MS)
        return page

    def _context(self):
        if self._browser is None or not self._browser.is_connected():
            if self._playwright is None:
                factory = self._factory
                if factory is None:
                    from playwright.sync_api import sync_playwright  # noqa: PLC0415

                    factory = sync_playwright
                self._playwright = factory().start()
            self._browser = self._playwright.chromium.connect_over_cdp(
                f"http://127.0.0.1:{self.port}", timeout=PAGE_WAIT_MS)
        contexts = self._browser.contexts
        if not contexts:
            raise GChatError("Chrome бота не отвечает — бот откроет его сам, нажмите позже")
        return contexts[0]


def _pressed_data(message: Mapping[str, Any] | None, load_id: str) -> str:
    """Что было на нажатой кнопке: под сообщением она одна такая с этим номером."""
    rows = ((message or {}).get("reply_markup") or {}).get("inline_keyboard") or []
    return next((str(button.get("callback_data")) for row in rows for button in row
                 if str(button.get("callback_data") or "").startswith(CALLBACK_PREFIX)
                 and parse_callback(button["callback_data"])[1] == load_id), "")


def _compose_box(page):
    """Поле ввода сообщения — в самой странице или в её фрейме."""
    deadline = time.monotonic() + BOX_WAIT_MS / 1000
    while time.monotonic() < deadline:
        for frame in list(page.frames):
            for selector in COMPOSE:
                try:
                    found = frame.locator(selector)
                    for index in range(found.count()):
                        box = found.nth(index)
                        if box.is_visible():
                            return box
                except Exception as exc:  # noqa: BLE001 — фрейм перезагрузился, ищем дальше
                    LOG.debug("Фрейм не ответил: %s", exc)
        page.wait_for_timeout(STEP_MS)
    raise GChatError("не нашёл поле ввода в чате — проверьте ссылку и что в браузере "
                     "бота выполнен вход в Google")


def _wait_until_sent(page, box) -> None:
    """После Enter поле пустеет — значит, сообщение ушло."""
    deadline = time.monotonic() + SENT_WAIT_MS / 1000
    while time.monotonic() < deadline:
        try:
            if not (box.inner_text(timeout=SENT_WAIT_MS) or "").strip():
                return
        except Exception as exc:  # noqa: BLE001 — поле перерисовалось: считаем, что ушло
            LOG.debug("Поле ввода перерисовалось: %s", exc)
            return
        page.wait_for_timeout(STEP_MS)
    raise GChatError("сообщение осталось в поле ввода — Google Chat его не принял")

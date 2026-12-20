"""Команды бота в чате и кнопка, открывающая меню.

Меню живёт на самом компьютере, где работает бот. Telegram умеет открывать его
прямо в себе (мини-приложением), но для этого нужен адрес, доступный из
интернета. Если такого адреса нет, бот честно присылает ссылку — её открывают в
браузере на том же компьютере.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .ask import looks_like_code
from . import journal
from .errors import ConfigError
from .gchat import CALLBACK_PREFIX as GCHAT_PREFIX, read_settings as gchat_settings
from .gchat import ARRIVE, CH_CONTACT, CH_ONLINE, CHANNEL_NAMES, CHANNELS, ECHO, EMERGE, UBER
from .gchat import parse_callback as gchat_callback
from .gchat import brokers as gchat_brokers, set_autosend, set_url as set_gchat_url
from .gchat import update as update_gchat
from . import lane_chat, rules_chat
from .lane_editor import add_lane
from .pause import describe as pause_note, parse_hours, pause, resume
from .routes import add_request, parse_route
from .signin import DESK as CODES
from .status import load_status
from .telegram import escape

LOG = logging.getLogger(__name__)

HELP = (
    "Что я умею:\n"
    "/lanes — маршруты кнопками: на каких биржах искать, радиус, пауза, обратный, "
    "удалить\n"
    "/add Joliet, IL - Laredo, TX — новый маршрут на всех биржах (или ссылка)\n"
    "/rules — вес, ставка, порог 🔥, тихие часы — кнопками\n"
    "/menu — меню бота (правила, тихие часы, история правок)\n"
    "/status — что было в последнем цикле\n"
    "/log — последние ошибки и журнал файлом\n"
    "/pause 2ч — не присылать грузы (без числа — до /resume)\n"
    "/resume — снова присылать\n"
    "/gchat uber ссылка — чат брокера для кнопки «💬 В G-chat» (ch, uber, echo, emerge, "
    "arrive); /gchat ссылка — общий чат для остальных\n"
    "/autosend contact|online|echo|uber вкл|выкл — какие грузы сами уходят в G-chat "
    "(без вида — все биржи с кнопкой; по умолчанию выкл)\n\n"
    "Маршрут можно написать и просто сообщением: «Joliet, IL - Laredo, TX».\n"
    "Код для входа присылайте обычным сообщением, без команды."
)


# Команды в меню «/» Telegram — бот ставит их сам при запуске.
COMMANDS = [
    ("lanes", "маршруты: биржи, радиус, пауза, удалить"),
    ("add", "новый маршрут: /add Joliet, IL - Laredo, TX"),
    ("rules", "вес, ставка, порог 🔥, тихие часы"),
    ("status", "что было в последнем цикле"),
    ("pause", "не присылать грузы: /pause 2ч"),
    ("resume", "снова присылать грузы"),
    ("menu", "меню бота: правила, тихие часы"),
    ("log", "последние ошибки и журнал"),
    ("gchat", "чаты брокеров для кнопки «В G-chat»: /gchat uber ссылка"),
    ("autosend", "какие грузы сами уходят в G-chat"),
    ("help", "что умеет бот"),
]

# Сколько Telegram держит запрос открытым, пока не придёт сообщение или нажатие.
LONG_POLL_SECONDS = 25


class ChatListener:
    """Читает чат в своём потоке: команды и кнопки срабатывают сразу, а не после цикла.

    Опрос бирж идёт без остановки, и ждать его конца ради нажатия кнопки нельзя.
    Пока слушатель работает, основной цикл сам getUpdates не зовёт — два чтения
    одного бота Telegram не любит (HTTP 409).
    """

    def __init__(self, commands, *, long_poll_seconds: int = LONG_POLL_SECONDS) -> None:
        self.commands = commands
        self.long_poll_seconds = long_poll_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> "ChatListener":
        self.commands.listening = True
        self._thread = threading.Thread(target=self._run, name="chat", daemon=True)
        self._thread.start()
        return self

    def close(self) -> None:
        self._stop.set()
        self.commands.listening = False

    def _run(self) -> None:
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                got = self.commands.poll(timeout_seconds=self.long_poll_seconds)
            except Exception as exc:  # noqa: BLE001 — слушатель не должен умирать
                LOG.error("Чат не прочитался: %s", exc)
                got = 0
            # Сеть упала и ответ пришёл мгновенно — не крутимся вхолостую. Пришло нажатие —
            # сразу ждём следующее: 17.12 второе подряд стояло здесь лишнюю секунду.
            if not got and time.monotonic() - started < 1:
                self._stop.wait(1)


def menu_message(menu_url: str, public_url: str = "") -> tuple[str, dict | None]:
    """Текст и кнопка меню.

    Кнопку Telegram показывает только для адреса из интернета: на localhost она
    просто не откроется, поэтому в этом случае отдаём ссылку текстом.
    """
    if public_url:
        return ("Меню бота — направления, режим и состояние сайтов.",
                {"inline_keyboard": [[{"text": "Открыть меню",
                                       "web_app": {"url": public_url}}]]})
    return (
        "Меню бота открывается на том компьютере, где он работает:\n"
        f"{menu_url}\n\n"
        "Чтобы меню открывалось прямо здесь, в Telegram, нужен адрес из "
        "интернета — пропишите его в MINI_APP_URL.",
        None,
    )


CHANNEL_WORDS = {"contact": CH_CONTACT, "contact chr": CH_CONTACT, "chr": CH_CONTACT,
                 "online": CH_ONLINE, "echo": ECHO, "эхо": ECHO, "uber": UBER, "убер": UBER,
                 "emerge": EMERGE, "arrive": ARRIVE}
# Брокер в «/gchat uber ссылка».
BROKER_WORDS = {"uber": UBER, "убер": UBER, "echo": ECHO, "эхо": ECHO, "ch": "ch", "chr": "ch",
                "emerge": EMERGE, "arrive": ARRIVE}
COMMON_CHAT_WORDS = ("общий", "-", "common", "нет", "убрать")
ON_WORDS = {"вкл": True, "on": True, "да": True, "включить": True,
            "выкл": False, "off": False, "нет": False, "выключить": False}


def _autosend_state(chosen) -> str:
    """«Автоотправка в G-chat: CH — Contact CHR ✅ · CH — Online only ⛔ · Echo ⛔»."""
    marks = " · ".join(f"{CHANNEL_NAMES[channel]} {'✅' if channel in chosen else '⛔'}"
                       for channel in CHANNELS)
    return f"Автоотправка в G-chat: {marks}"


@dataclass
class BotCommands:
    """Разбирает команды из чата и отвечает на них."""

    inbox: object
    chat_id: str
    search_path: Path
    status_path: Path
    menu_url: str = ""
    public_url: str = ""
    # Очередь отправок в Google Chat (GChatPoster); None — кнопка ничего не делает.
    gchat: object = None
    # Чат читает отдельный поток — основной цикл тогда сам getUpdates не зовёт.
    listening: bool = False

    def poll(self, timeout_seconds: int = 0) -> int:
        """Читает новые сообщения и отвечает на команды. Возвращает их число."""
        handled = 0
        for update in self._updates(timeout_seconds):
            if update.get("callback_query"):
                self._button(update["callback_query"])
                handled += 1
                continue
            text = self._command_of(update)
            if not text:
                self._take_code(self._text_of(update))
                continue
            try:
                self._run(text)
                handled += 1
            except Exception as exc:  # noqa: BLE001 — команда не должна ронять бота
                LOG.error("Команда «%s» не выполнилась: %s", text.split()[0], exc)
                self._say(f"Не получилось: {exc}")
        return handled

    # ------------------------------------------------------------- разбор

    def _updates(self, timeout_seconds: int) -> list:
        reader = getattr(self.inbox, "updates_since", None)
        if not callable(reader):
            return []
        try:
            return reader(0, timeout_seconds=timeout_seconds) or []
        except Exception as exc:  # noqa: BLE001 — нет сети, попробуем позже
            LOG.debug("Команды не прочитались: %s", exc)
            return []

    def _command_of(self, update: Mapping) -> str:
        """Текст команды из нужного чата. Обычные сообщения — не команды."""
        text = self._text_of(update)
        return text if text.startswith("/") else ""

    def _text_of(self, update: Mapping) -> str:
        """Текст сообщения из нужного чата; чужие чаты не слушаем."""
        try:
            message = update.get("message") or update.get("channel_post") or {}
            if str((message.get("chat") or {}).get("id", "")) != str(self.chat_id):
                return ""
            return str(message.get("text") or "").strip()
        except Exception as exc:  # noqa: BLE001 — неожиданный формат
            LOG.debug("Сообщение не разобралось: %s", exc)
            return ""

    def _button(self, query: Mapping) -> None:
        """Нажатие кнопки под уведомлением. Отвечаем сразу — дело делается в фоне."""
        query_id = str(query.get("id") or "")
        chat = ((query.get("message") or {}).get("chat") or {}).get("id", "")
        data = str(query.get("data") or "")
        if str(chat) != str(self.chat_id):
            self._answer(query_id, "")
            return
        if data.startswith(lane_chat.CALLBACK_PREFIX):
            self._screen_button(query, query_id, lambda: lane_chat.press(
                self.search_path, self.routes_path, data))
            return
        if data.startswith(rules_chat.CALLBACK_PREFIX):
            self._screen_button(query, query_id,
                                lambda: rules_chat.press(self.search_path, data))
            return
        if data.startswith(GCHAT_PREFIX):
            slug, load_id = gchat_callback(data)
            if self.gchat is None:
                self._answer(query_id, "G-chat сейчас недоступен")
                return
            try:
                text = self.gchat.submit(load_id, slug=slug, message=query.get("message"))
            except Exception as exc:  # noqa: BLE001 — нажатие не должно ронять бота
                LOG.error("G-chat: нажатие не обработано: %s", exc)
                text = "Не получилось — попробуйте ещё раз"
            self._answer(query_id, text)
            return
        self._answer(query_id, "")

    def _screen_button(self, query: Mapping, query_id: str, act) -> None:
        """Кнопка маршрутов или правил: делаем, что просят, и меняем экран на месте."""
        try:
            screen = act()
        except ConfigError as exc:
            self._answer(query_id, str(exc)[:190])
            return
        except Exception as exc:  # noqa: BLE001 — нажатие не должно ронять бота
            LOG.exception("Нажатие «%s» не обработано: %s", query.get("data"), exc)
            self._answer(query_id, "Не получилось — попробуйте ещё раз")
            return
        self._answer(query_id, screen.note)
        message_id = (query.get("message") or {}).get("message_id")
        self._show(screen, message_id=message_id)

    def _show(self, screen, *, message_id=None) -> None:
        """Экран — в то же сообщение, если можно, иначе новым."""
        editor = getattr(self.inbox, "edit", None)
        if message_id and callable(editor) and editor(message_id, screen.text,
                                                      reply_markup=screen.markup):
            return
        self._say(screen.text, reply_markup=screen.markup, html=True)

    @property
    def routes_path(self) -> Path:
        return Path(self.search_path).with_name("routes.json")

    def _answer(self, query_id: str, text: str) -> None:
        answer = getattr(self.inbox, "answer_callback", None)
        if callable(answer) and query_id:
            answer(query_id, text)

    def _gchat(self, argument: str) -> str:
        """/gchat ссылка — общий чат; /gchat uber ссылка — чат брокера; без ссылки — что
        сейчас настроено."""
        word, _, rest = argument.strip().partition(" ")
        slug = BROKER_WORDS.get(word.lower())
        if slug:
            return self._broker_chat(slug, rest.strip())
        if argument:
            try:
                settings = set_gchat_url(self.search_path, argument)
            except ConfigError as exc:
                return str(exc)
            return ("💬 Запомнил чат. Теперь кнопка «💬 В G-chat» под грузами "
                    f"{', '.join(slug.upper() for slug in settings.boards)} пишет туда "
                    f"«{settings.text_for('номер')}». В браузере бота должен быть выполнен "
                    "вход в Google.")
        settings = gchat_settings(self.search_path)
        hint = getattr(self.gchat, "setup_hint", None)
        extra = ("\n\n" + hint()) if callable(hint) and hint() else ""
        extra += "\n" + _autosend_state(settings.autosend) + \
            "\n(/autosend или переключатели в окошке расширения)"
        own = "".join(f"\n{broker['name']} → {broker['url']}"
                      for broker in gchat_brokers(self.search_path) if broker["own"])
        if not settings.url and not own:
            return ("Чат для кнопки «💬 В G-chat» ещё не задан. Откройте нужный чат на "
                    "chat.google.com, скопируйте ссылку из адресной строки и пришлите: "
                    "/gchat ссылка — или /gchat uber ссылка, если у брокера свой чат" + extra)
        common = (f"Кнопка «💬 В G-chat» пишет в {settings.url}\nТекст: "
                  f"«{settings.text_for('номер')}». Сменить чат: /gchat новая_ссылка"
                  if settings.url else "Общего чата нет: у каждого брокера свой.")
        return (common + (f"\nСвои чаты:{own}" if own else "")
                + "\nСвой чат брокера: /gchat uber ссылка" + extra)

    def _broker_chat(self, slug: str, argument: str) -> str:
        """«/gchat uber ссылка» — грузы Uber в свой чат; «/gchat uber общий» — снова в общий."""
        name = next((broker["name"] for broker in gchat_brokers(self.search_path)
                     if broker["slug"] == slug), "")
        if not name:
            return "Такой биржи в настройках нет."
        if not argument:
            return f"Пришлите ссылку на чат: /gchat {slug} https://chat.google.com/…"
        common = argument.lower() in COMMON_CHAT_WORDS
        try:
            settings = update_gchat(self.search_path,
                                    {"chats": {slug: {"url": "" if common else argument}}})
        except ConfigError as exc:
            return str(exc)
        if common:
            return f"💬 {name}: снова общий чат."
        return (f"💬 {name}: запомнил чат. Кнопка «💬 В G-chat» под его грузами пишет туда "
                f"«{settings.text_for('номер', slug=slug)}».")

    def _autosend(self, argument: str) -> str:
        """/autosend [contact|online|echo] вкл|выкл — без аргументов показывает, что сейчас."""
        words = argument.strip().lower().split()
        channel = next((CHANNEL_WORDS[word] for word in words if word in CHANNEL_WORDS), "")
        on = next((ON_WORDS[word] for word in words if word in ON_WORDS), None)
        if on is None:
            return (_autosend_state(gchat_settings(self.search_path).autosend)
                    + "\nПример: /autosend contact вкл · /autosend online выкл · "
                      "/autosend echo вкл · /autosend выкл (все)")
        try:
            settings = set_autosend(self.search_path, on, channel)
        except ConfigError as exc:
            return str(exc)
        note = "" if settings.url or not on else "\nЧат ещё не задан — пришлите /gchat ссылка."
        return _autosend_state(settings.autosend) + note

    def _take_code(self, text: str) -> None:
        """Обычное сообщение: маршрут «откуда — куда» или код для входа."""
        route = parse_route(text)
        if route is not None:
            self._say(self._route(*route))
            return
        if not looks_like_code(text):
            return
        waiting = CODES.offer(text)
        if waiting is None:
            self._say("Сейчас ни одна биржа код не ждёт. Если вход ещё нужен, "
                      "бот попросит код сам.")
            return
        self._say(f"👌 Код для {waiting.site} принял — ввожу.")

    def _run(self, text: str) -> None:
        name, _, argument = text.partition(" ")
        name = name.split("@")[0].lower()        # «/menu@my_bot» — тоже /menu
        argument = argument.strip()

        if name == "/menu":
            message, markup = menu_message(self.menu_url, self.public_url)
            self._say(message, reply_markup=markup)
        elif name == "/status":
            self._say(self._status_text())
        elif name in ("/lanes", "/routes"):
            self._show(lane_chat.list_screen(self.search_path, self.routes_path))
        elif name == "/rules":
            self._show(rules_chat.screen(self.search_path))
        elif name == "/add":
            self._say(self._add(argument))
        elif name == "/log":
            self._log()
        elif name == "/pause":
            self._say(self._pause(argument))
        elif name == "/resume":
            self._say(self._resume())
        elif name == "/gchat":
            self._say(self._gchat(argument))
        elif name == "/autosend":
            self._say(self._autosend(argument))
        else:
            self._say(HELP)

    # ------------------------------------------------------------- ответы

    def _status_text(self) -> str:
        status = load_status(self.status_path)
        if not status:
            return "Цикла ещё не было — бот только запустился."

        minutes = max(0, int((time.time() - float(status.get("at", 0))) // 60))
        when = "только что" if minutes < 1 else f"{minutes} мин назад"
        lines = [f"Последний цикл {when}: всего {status.get('total', 0)} груз(ов), "
                 f"новых {status.get('new', 0)}, отправлено {status.get('sent', 0)}."]

        for name, count in (status.get("by_source") or {}).items():
            mark = "⚠️" if count == 0 else "•"
            lines.append(f"{mark} {name}: {count}")
        if status.get("failed"):
            lines.append("Не читается: " + ", ".join(status["failed"]))
        if status.get("mode"):
            lines.append(f"Режим: {status['mode']}")
        note = pause_note(self.pause_path)
        if note:
            lines.append(note)
        return "\n".join(lines)

    def _log(self) -> None:
        """Последние предупреждения и ошибки, а журнал — файлом."""
        problems = journal.recent(15)
        if problems:
            self._say("Последние предупреждения и ошибки:\n" + "\n".join(problems))
        else:
            self._say("✅ Ошибок и предупреждений с запуска нет.")
        content = journal.tail(lines=400)
        if not content:
            return
        sender = getattr(self.inbox, "send_document", None)
        if not callable(sender):
            return
        try:
            sender("navisphere-log.txt", content.encode("utf-8"),
                   caption="Журнал бота — последние строки")
        except Exception as exc:  # noqa: BLE001 — не ушёл файл, текст уже ушёл
            LOG.error("Журнал файлом не ушёл: %s", exc)

    def _route(self, origin: str, destination: str) -> str:
        """Маршрут городами — в очередь; цикл начнётся сразу и поставит его на все биржи."""
        try:
            item = add_request(Path(self.search_path).with_name("routes.json"),
                               origin=origin, destination=destination)
        except ConfigError as exc:
            return str(exc)
        return (f"🔎 Принял: {item['origin']} → {item['destination']}. Ставлю на все биржи — "
                "через минуту пришлю, что нашлось.")

    def _add(self, argument: str) -> str:
        if not argument:
            return "Напишите маршрут или ссылку: /add Joliet, IL - Laredo, TX"
        if not argument.lower().startswith("http"):
            route = parse_route(argument)
            if route is None:
                return "Не понял маршрут. Пример: /add Joliet, IL - Laredo, TX"
            return self._route(*route)
        try:
            added = add_lane(self.search_path, url=argument)
        except ConfigError as exc:
            return str(exc)
        return f"Добавил «{added['lane']['name']}». Начну искать со следующего цикла."

    @property
    def pause_path(self) -> Path:
        return Path(self.status_path).with_name("pause.json")

    def _pause(self, argument: str) -> str:
        try:
            hours = parse_hours(argument)
        except ConfigError as exc:
            return str(exc)
        pause(self.pause_path, hours=hours)
        return (pause_note(self.pause_path) + ".\nБиржи читаю дальше и запоминаю грузы — "
                "после паузы придут только новые.")

    def _resume(self) -> str:
        if not resume(self.pause_path):
            return "Паузы не было — грузы и так приходят."
        return "▶️ Пауза снята — снова присылаю новые грузы."

    def _say(self, text: str, reply_markup: dict | None = None, *, html: bool = False) -> None:
        """Ответ в чат. Обычный текст экранируем: «<» в маршруте или ошибке иначе
        ломает разметку, и Telegram не принимает сообщение вовсе."""
        text = text if html else escape(text)
        try:
            if reply_markup is None:
                self.inbox.send(text)
            else:
                self.inbox.send(text, reply_markup=reply_markup)
        except Exception as exc:  # noqa: BLE001 — не ответили, и ладно
            LOG.error("Ответ в чат не ушёл: %s", exc)

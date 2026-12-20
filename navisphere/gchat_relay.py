"""Мост к расширению «109 Bot → Google Chat» в обычном браузере человека.

Google Chat открыт у человека во вкладке его собственного браузера — туда бот и
пишет. В тот браузер один раз ставится маленькое расширение (папка
`gchat-extension`, её бот создаёт сам). Расширение держит соединение с ботом по
адресу 127.0.0.1 и, получив номер груза, печатает его в открытый чат от имени
человека. Паролей и кук Google бот не видит и не хранит.

Номер уходит расширению сразу, прямо из потока, где нажали кнопку; разные чаты пишутся
одновременно, ответы узнаются по номеру задания. Вкладки чатов брокеров расширение держит
наготове (`keep_ready`) и рассказывает, какие чаты открыты (`tabs`) — из них человек
выбирает чат брокера в меню.

Защита: сервер слушает только этот компьютер, пускает только расширения (не сайты)
и только с ключом из `gchat_key.txt`.
"""

from __future__ import annotations

import hmac
import itertools
import json
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from .gchat import CHAT_URL, GChatError, chat_key
from .gchat_extension import VERSION as EXTENSION_VERSION

LOG = logging.getLogger(__name__)

DEFAULT_PORT = 8766
# Расширение просыпается не реже раза в 30 секунд и само переподключается.
CONNECT_WAIT_SECONDS = 35
ANSWER_SECONDS = 45
PING_SECONDS = 20
HELLO_SECONDS = 5
# Что расширение может спросить или поменять (окошко расширения).
CONTROL_TYPES = ("state", "autosend", "assign")
# Чужие сайты сюда не пускаем: у их запросов Origin — http(s)://…
ALLOWED_ORIGINS = ("chrome-extension://", "moz-extension://", "extension://")
# Сколько открытых чатов помним и какой длины бывает их имя.
MAX_TABS = 40
MAX_TITLE = 80
# Что с чатом: готов; открывается; выгружен браузером; Google просит войти; вместо чата
# другая страница. Число — насколько браузер годится, чтобы писать в этот чат.
TAB_STATES = {"ready": 0, "loading": 1, "asleep": 1, "login": 3, "lost": 3}
NOT_OPEN = 2
LOST_TEXT = ("связь с расширением оборвалась на полпути — проверьте чат: сообщение могло "
             "уйти, а могло и нет")


def relay_key(path: Path) -> str:
    """Ключ расширения: создаётся один раз и дальше не меняется."""
    target = Path(path)
    try:
        key = target.read_text(encoding="utf-8").strip()
        if len(key) >= 20:
            return key
    except OSError:
        pass
    key = secrets.token_urlsafe(24)
    target.write_text(key + "\n", encoding="utf-8")
    return key


@dataclass(eq=False)
class _Client:
    """Подключённое расширение: один браузер (или один его профиль)."""

    connection: Any
    tabs: tuple[dict, ...] = ()
    # Какие чаты этот браузер уже держит открытыми по нашей просьбе.
    asked: tuple[str, ...] | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def send(self, message: dict) -> None:
        with self.lock:
            self.connection.send(json.dumps(message, ensure_ascii=False))

    def rank(self, key: str) -> int:
        """Насколько этот браузер годится для чата: меньше — лучше."""
        return min((TAB_STATES[tab["state"]] for tab in self.tabs if tab["key"] == key),
                   default=NOT_OPEN)


@dataclass(eq=False)
class _Job:
    """Одно сообщение, ушедшее расширению: ждём, чем кончилось."""

    id: str
    client: _Client
    done: threading.Event = field(default_factory=threading.Event)
    ok: bool = False
    reason: str = ""

    def finish(self, ok: bool, reason: str = "") -> None:
        self.ok, self.reason = ok, reason
        self.done.set()


class ExtensionRelay:
    """Пишет в Google Chat руками расширения. Вызывается как writer(url, text)."""

    def __init__(self, *, port: int, key: str, folder: Path | None = None,
                 on_first_connect: Callable[[], None] | None = None,
                 on_outdated: Callable[[str], None] | None = None,
                 on_control: Callable[[dict], dict] | None = None,
                 on_change: Callable[[], None] | None = None,
                 connect_wait: float = CONNECT_WAIT_SECONDS,
                 answer_wait: float = ANSWER_SECONDS) -> None:
        self.port = int(port)
        self._key = key
        self._folder = folder
        self._on_first_connect = on_first_connect
        self._on_outdated = on_outdated
        self._on_control = on_control
        # Подключилось, ушло, открыли или закрыли чат — меню покажет новое.
        self.on_change = on_change
        self._outdated_told = False
        self._connect_wait = connect_wait
        self._answer_wait = answer_wait
        # Подключённые расширения, свежие в конце.
        self._clients: list[_Client] = []
        self._waiting: dict[str, _Job] = {}
        self._wanted: tuple[str, ...] = ()
        self._ever_connected = False
        self._ready = threading.Event()
        self._lock = threading.RLock()
        self._ids = itertools.count(1)
        self._server = None
        self.problem = ""

    # ------------------------------------------------------------- сервер

    def start(self) -> "ExtensionRelay":
        from websockets.sync.server import serve  # noqa: PLC0415 — тяжёлый импорт по месту

        try:
            self._server = serve(self._handle, "127.0.0.1", self.port)
        except OSError as exc:
            self.problem = f"порт {self.port} занят ({exc})"
            LOG.error("G-chat: мост к расширению не поднялся — %s", self.problem)
            return self
        threading.Thread(target=self._server.serve_forever, name="gchat-relay",
                         daemon=True).start()
        LOG.info("G-chat: жду расширение на 127.0.0.1:%s", self.port)
        return self

    def close(self) -> None:
        if self._server is not None:
            self._server.shutdown()

    @property
    def connected(self) -> bool:
        return self._ready.is_set()

    @property
    def tabs(self) -> list[dict]:
        """Открытые чаты Google Chat во всех подключённых браузерах."""
        with self._lock:
            tabs = [tab for client in self._clients for tab in client.tabs]
        # Чат открыт дважды — показываем тот, что готовее: в него и пойдёт номер.
        best: dict[str, dict] = {}
        for tab in sorted(tabs, key=lambda item: TAB_STATES[item["state"]]):
            best.setdefault(tab["key"], tab)
        keys = dict.fromkeys(tab["key"] for tab in tabs)
        return [dict(best[key]) for key in keys]

    # ------------------------------------------------------------- отправка

    def __call__(self, url: str, text: str) -> None:
        if self.problem:
            raise GChatError(f"мост к расширению не работает: {self.problem}")
        job = self._hand_over(url, text)
        try:
            if not job.done.wait(self._answer_wait):
                raise GChatError("расширение не ответило — вкладка Google Chat открыта?")
        finally:
            with self._lock:
                self._waiting.pop(job.id, None)
        if not job.ok:
            raise GChatError(job.reason or "не отправилось")

    def _hand_over(self, url: str, text: str) -> _Job:
        """Отдаёт сообщение браузеру, где открыт этот чат. Ушёл браузер — другому."""
        from websockets.exceptions import ConnectionClosed  # noqa: PLC0415

        deadline = time.monotonic() + self._connect_wait
        while True:
            if not self._ready.wait(max(0.0, deadline - time.monotonic())):
                raise GChatError(self._why_offline())
            client = self._client_for(url)
            if client is None:
                continue
            job = _Job(id=str(next(self._ids)), client=client)
            with self._lock:
                self._waiting[job.id] = job
            try:
                client.send({"type": "post", "id": job.id, "url": url, "text": text})
                return job
            except ConnectionClosed:
                # Отдать не успели — сообщение точно не ушло, можно другому подключению.
                with self._lock:
                    self._waiting.pop(job.id, None)
                self._left(client)

    def _client_for(self, url: str) -> _Client | None:
        """Браузер, где этот чат готов; не открыт нигде — последний подключённый."""
        key = chat_key(url)
        with self._lock:
            return min(reversed(self._clients), key=lambda client: client.rank(key),
                       default=None)

    def keep_ready(self, urls: Sequence[str]) -> None:
        """Какие чаты держать открытыми и наготове. Ушло и новым подключениям тоже."""
        wanted = tuple(dict.fromkeys(url for url in urls if url))
        with self._lock:
            self._wanted = wanted
        self._share_out(again=True)

    def _share_out(self, *, again: bool = False) -> None:
        """Каждому браузеру — его чаты: два браузера не открывают один чат дважды.

        :param again: сказать и тем, у кого ничего не поменялось, — пусть проверят вкладки.
        """
        with self._lock:
            news = []
            for client in self._clients:
                mine = tuple(url for url in self._wanted if self._client_for(url) is client)
                if mine != (client.asked or ()) or (again and mine):
                    client.asked = mine
                    news.append((client, mine))
        for client, mine in news:
            try:
                client.send({"type": "chats", "urls": list(mine)})
            except Exception as exc:  # noqa: BLE001 — ушло; вернётся — скажем снова
                LOG.debug("G-chat: чаты наготове не попросили: %s", exc)

    def _why_offline(self) -> str:
        """Расширения нет на связи: ни разу не было — значит, не поставлено."""
        if not self._ever_connected and self._folder is not None:
            return ("расширение для Google Chat ещё не на связи. Поставьте его один раз в "
                    "браузер, где открыт Google Chat: chrome://extensions (edge://extensions) "
                    "→ «Режим разработчика» → «Загрузить распакованное» → папка "
                    f"{self._folder}")
        return ("расширение для Google Chat в браузере не на связи — откройте браузер, где "
                "стоит расширение и открыт Google Chat")

    # ------------------------------------------------------------- соединение

    def _handle(self, connection) -> None:
        from websockets.exceptions import ConnectionClosed  # noqa: PLC0415

        origin = str(connection.request.headers.get("Origin") or "")
        if not origin.startswith(ALLOWED_ORIGINS):
            LOG.warning("G-chat: отказал подключению не от расширения (%s)", origin[:60])
            connection.close(1008, "only the extension")
            return
        if not self._hello(connection):
            connection.close(1008, "bad key")
            return
        client = _Client(connection)
        try:
            # Версия файлов на диске: устаревшее расширение перезагрузит себя само.
            client.send({"type": "welcome", "version": EXTENSION_VERSION})
            self._joined(client)
            self._listen(client)
        except ConnectionClosed:
            pass
        finally:
            self._left(client)

    def _hello(self, connection) -> bool:
        try:
            hello = json.loads(connection.recv(timeout=HELLO_SECONDS))
        except Exception:  # noqa: BLE001 — тишина, мусор или обрыв — не наш клиент
            return False
        key = str(hello.get("key") or "") if isinstance(hello, dict) else ""
        good = hmac.compare_digest(key.encode("utf-8"), self._key.encode("utf-8"))
        if not good:
            LOG.warning("G-chat: расширение с неверным ключом — переустановите его из "
                        "папки gchat-extension")
            return False
        # 1.0.0 версию не сообщала и сама обновиться не умеет — её надо обновить руками.
        version = str(hello.get("version") or "1.0.0")
        LOG.info("G-chat: расширение версии %s (на диске %s)", version, EXTENSION_VERSION)
        if "version" not in hello and not self._outdated_told and self._on_outdated:
            self._outdated_told = True
            try:
                self._on_outdated(version)
            except Exception as exc:  # noqa: BLE001 — не сказали, и ладно
                LOG.debug("Про старое расширение не сказали: %s", exc)
        return True

    def _listen(self, client: _Client) -> None:
        """Сообщения расширения — по мере прихода; тихо — пинг, чтобы Chrome его не усыпил."""
        while True:
            try:
                raw = client.connection.recv(timeout=PING_SECONDS)
            except TimeoutError:
                client.send({"type": "ping"})
                self._changed()                 # жив — меню видит свежую отметку
                continue
            self._incoming(client, raw)

    def _incoming(self, client: _Client, raw) -> None:
        try:
            message = json.loads(raw)
        except ValueError:
            return
        if not isinstance(message, dict):
            return
        kind = message.get("type")
        if kind == "done":
            self._finished(message)
        elif kind == "tabs":
            self._open_chats(client, message.get("items"))
        elif kind in CONTROL_TYPES:
            self._control(client, message)

    def _finished(self, message: dict) -> None:
        with self._lock:
            job = self._waiting.pop(str(message.get("id")), None)
        if job is not None:
            job.finish(bool(message.get("ok")), str(message.get("reason") or ""))

    def _open_chats(self, client: _Client, items) -> None:
        tabs = tuple(tab for tab in map(_tab_of, items if isinstance(items, list) else [])
                     if tab)[:MAX_TABS]
        with self._lock:
            same = client.tabs == tabs
            client.tabs = tabs
        if not same:
            self._share_out()
            self._changed()

    def _control(self, client: _Client, message: dict) -> None:
        """Вопросы и переключатели окошка расширения — отвечаем сразу."""
        reply = {"type": "state"}
        if self._on_control is not None:
            try:
                reply.update(self._on_control(message) or {})
            except Exception as exc:  # noqa: BLE001 — окошку причину, мосту работать
                LOG.error("G-chat: команда расширения не выполнилась: %s", exc)
                reply["error"] = str(exc)[:200]
        reply["id"] = message.get("id")
        client.send(reply)

    def _joined(self, client: _Client) -> None:
        with self._lock:
            self._clients.append(client)
            self._ready.set()
            first = not self._ever_connected
            self._ever_connected = True
        LOG.info("G-chat: расширение подключилось")
        self._share_out()
        self._changed()
        if first and self._on_first_connect is not None:
            try:
                self._on_first_connect()
            except Exception as exc:  # noqa: BLE001 — не сказали, и ладно
                LOG.debug("Про расширение не сказали: %s", exc)

    def _left(self, client: _Client) -> None:
        """Расширение ушло: его недописанные сообщения — не ждём, говорим сразу."""
        with self._lock:
            if client not in self._clients:
                return
            self._clients.remove(client)
            if not self._clients:
                self._ready.clear()
            lost = [job for job in self._waiting.values() if job.client is client]
        for job in lost:
            job.finish(False, LOST_TEXT)
        self._share_out()
        self._changed()

    def _changed(self) -> None:
        if self.on_change is None:
            return
        try:
            self.on_change()
        except Exception as exc:  # noqa: BLE001 — меню подождёт следующего раза
            LOG.debug("О чатах не сказали: %s", exc)


def _tab_of(item) -> dict | None:
    """Открытый чат из рассказа расширения; чужое и мусор не берём."""
    if not isinstance(item, dict):
        return None
    url = str(item.get("url") or "").strip()
    key = chat_key(url)
    if not key or not CHAT_URL.match(url):
        return None
    title = " ".join(str(item.get("title") or "").split())[:MAX_TITLE]
    state = str(item.get("state") or "")
    return {"key": key, "url": url, "title": title,
            "state": state if state in TAB_STATES else "loading"}

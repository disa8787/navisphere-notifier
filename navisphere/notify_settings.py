"""Куда и что присылать о грузах: свои чаты, какие грузы, какие строки в сообщении.

Лежит в search.json, в разделе `notify`, рядом с правилами и G-chat: меню правит его с
копией для отката, а бот читает при каждой отправке — перезапуск не нужен.

* Основной чат (TELEGRAM_CHAT_ID из .env) получает и грузы, и служебное: команды,
  коды входа, предупреждения. Грузы туда можно отключить или оставить только 🔥.
* Дополнительные чаты (группы диспетчеров, канал, второй телефон) получают только
  грузы — у каждого свои биржи, «только 🔥», «без звука» и «смена статуса». Кнопок
  с ответом боту («💬 В G-chat») в них нет: нажать их могли бы чужие люди.
* Вид сообщения: какие строки и кнопки показывать. Маршрут и заголовок есть всегда.

Добавлять и менять чаты можно только в окне на этом компьютере (`admin`): через
Telegram и Vercel меню видно из интернета, а список получателей — это то, куда утекут
грузы.
"""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from . import history
from .editing import EDITS
from .errors import ConfigError

SECTION = "notify"
MAX_CHATS = 10
MAX_NAME = 60
CHAT_ID = re.compile(r"^(-?\d{1,20}|@[A-Za-z][A-Za-z0-9_]{4,31})$")
CHAT_ID_HINT = ("это не чат Telegram: номер (у группы — с минусом, например -1001234567890) "
                "или @имя канала")
SLUG = re.compile(r"^[a-z0-9_-]{1,24}$")
CONFIRM_RANGE = (1, 5)
COOLDOWN_RANGE = (0, 240)
TEST_TIMEOUT_SECONDS = 10
TEST_TEXT = ("✅ Navisphere: этот чат подключён. Сюда будут приходить грузы"
             " — {what}.")

# Строки и кнопки сообщения о грузе — в том порядке, в каком они в сообщении.
SHOW = (
    ("deadhead", "Подсыл и расстояние от точки"),
    ("dates", "Даты погрузки и выгрузки"),
    ("money", "Ставка, $/mi и мили"),
    ("cargo", "Груз и вес"),
    ("truck", "Трак и стопы"),
    ("requirements", "Требования"),
    ("shipper", "Отправитель"),
    ("booking", "Как бронировать"),
    ("cargo_value", "Стоимость груза"),
    ("age", "Когда выложен и как быстро дошёл"),
    ("load_id", "Номер груза"),
    ("open_button", "Кнопка «🔗 Открыть груз»"),
    ("map_button", "Кнопка «🗺 Маршрут»"),
)
SHOW_KEYS = tuple(key for key, _label in SHOW)


@dataclass(frozen=True)
class ExtraChat:
    """Дополнительный чат для грузов."""

    id: str
    name: str = ""
    enabled: bool = True
    # Пусто — все биржи.
    boards: tuple[str, ...] = ()
    hot_only: bool = False
    silent: bool = False
    changes: bool = True

    def wants(self, load, *, changed: bool = False) -> bool:
        if not self.enabled or (changed and not self.changes):
            return False
        if self.hot_only and not getattr(load, "hot", False):
            return False
        return not self.boards or str(getattr(load, "source", "") or "") in self.boards

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "enabled": self.enabled,
                "boards": list(self.boards), "hot_only": self.hot_only, "silent": self.silent,
                "changes": self.changes}

    @classmethod
    def parse(cls, raw: Any) -> "ExtraChat | None":
        if not isinstance(raw, Mapping):
            return None
        chat_id = str(raw.get("id") or "").strip()
        if not CHAT_ID.match(chat_id):
            return None
        return cls(id=chat_id, name=_name(raw.get("name")),
                   enabled=_flag(raw.get("enabled"), True), boards=_slugs(raw.get("boards")),
                   hot_only=_flag(raw.get("hot_only"), False),
                   silent=_flag(raw.get("silent"), False), changes=_flag(raw.get("changes"), True))


@dataclass(frozen=True)
class NotifySettings:
    """Раздел `notify` из search.json. По умолчанию — как было: всё в основной чат."""

    main: bool = True                    # грузы в основной чат
    main_hot_only: bool = False
    silent: bool = False                 # основной чат — без звука
    send_new: bool = True
    send_again: bool = True
    send_changed: bool = True
    # Смена статуса: сколько чтений подряд подтверждает и как часто про один груз.
    # None — как задумано в боте (2 чтения, 15 минут).
    status_confirm: int | None = None
    status_cooldown: int | None = None
    hidden: frozenset = field(default_factory=frozenset)
    chats: tuple[ExtraChat, ...] = ()
    # Уведомления Windows в программе на компьютере (окно читает ленту присланных).
    desktop: bool = True
    desktop_hot_only: bool = False

    def shows(self, key: str) -> bool:
        return key not in self.hidden

    def sends(self, why: str) -> bool:
        """Присылать ли такой груз вообще: new — новый, again — вернулся, changed — статус."""
        return {"new": self.send_new, "again": self.send_again,
                "changed": self.send_changed}.get(why, True)

    def main_wants(self, load) -> bool:
        return self.main and (not self.main_hot_only or bool(getattr(load, "hot", False)))

    def desktop_wants(self, load) -> bool:
        """Показать ли груз уведомлением на компьютере."""
        return self.desktop and (not self.desktop_hot_only or bool(getattr(load, "hot", False)))

    def chats_for(self, load, *, changed: bool = False) -> list[ExtraChat]:
        return [chat for chat in self.chats if chat.wants(load, changed=changed)]

    def as_dict(self) -> dict:
        return {"main": self.main, "main_hot_only": self.main_hot_only, "silent": self.silent,
                "send_new": self.send_new, "send_again": self.send_again,
                "send_changed": self.send_changed, "status_confirm": self.status_confirm,
                "status_cooldown": self.status_cooldown,
                "hidden": sorted(self.hidden), "chats": [chat.as_dict() for chat in self.chats],
                "desktop": self.desktop, "desktop_hot_only": self.desktop_hot_only}

    @classmethod
    def parse(cls, raw: Any) -> "NotifySettings":
        if not isinstance(raw, Mapping):
            return cls()
        chats = tuple(chat for chat in (ExtraChat.parse(item) for item in raw.get("chats") or [])
                      if chat is not None)[:MAX_CHATS]
        return cls(main=_flag(raw.get("main"), True),
                   main_hot_only=_flag(raw.get("main_hot_only"), False),
                   silent=_flag(raw.get("silent"), False),
                   send_new=_flag(raw.get("send_new"), True),
                   send_again=_flag(raw.get("send_again"), True),
                   send_changed=_flag(raw.get("send_changed"), True),
                   status_confirm=_bounded(raw.get("status_confirm"), *CONFIRM_RANGE),
                   status_cooldown=_bounded(raw.get("status_cooldown"), *COOLDOWN_RANGE),
                   hidden=frozenset(key for key in raw.get("hidden") or [] if key in SHOW_KEYS),
                   chats=_unique(chats),
                   desktop=_flag(raw.get("desktop"), True),
                   desktop_hot_only=_flag(raw.get("desktop_hot_only"), False))


# ------------------------------------------------------------------ чтение

_CACHE: dict[str, tuple[tuple, NotifySettings]] = {}
_CACHE_LOCK = threading.Lock()


def read_settings(search_path: Path) -> NotifySettings:
    """Раздел `notify`. Файл не читается — всё как по умолчанию: грузы не теряются."""
    path = Path(search_path)
    try:
        stamp = _stamp(path)
    except OSError:
        return NotifySettings()
    with _CACHE_LOCK:
        cached = _CACHE.get(str(path))
        if cached and cached[0] == stamp:
            return cached[1]
    settings = _read_fresh(path)
    with _CACHE_LOCK:
        _CACHE[str(path)] = (stamp, settings)
    return settings


def _stamp(path: Path) -> tuple:
    """Узнать, что файл другой. Одного времени мало: две записи в один такт часов
    Windows дают одно время, — поэтому ещё размер и номер файла (os.replace даёт новый)."""
    info = path.stat()
    return info.st_mtime_ns, info.st_size, info.st_ino


def _read_fresh(path: Path) -> NotifySettings:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return NotifySettings()
    return NotifySettings.parse(data.get(SECTION) if isinstance(data, Mapping) else None)


# ------------------------------------------------------------------ правка

FLAGS = ("main", "main_hot_only", "silent", "send_new", "send_again", "send_changed",
         "desktop", "desktop_hot_only")
CHAT_FLAGS = ("enabled", "hot_only", "silent", "changes")


def update(search_path: Path, changes: Mapping[str, Any], *, may_edit_chats: bool) -> NotifySettings:
    """Правка из меню. Всё проверяется до записи; чаты — только из окна на компьютере.

    Читает файл заново и пишет под тем же замком: правка всегда от свежего файла.
    """
    with EDITS:
        return _update(Path(search_path), changes, may_edit_chats=may_edit_chats)


def _update(search_path: Path, changes: Mapping[str, Any], *, may_edit_chats: bool) -> NotifySettings:
    current = _read_fresh(search_path)
    fields: dict[str, Any] = {}
    said: list[str] = []
    for name in FLAGS:
        if name in changes:
            fields[name] = _strict_flag(changes[name], name)
            said.append(name)
    if "status_confirm" in changes:
        fields["status_confirm"] = _number(changes["status_confirm"], *CONFIRM_RANGE,
                                           "подтверждать чтениями")
        said.append("подтверждение статуса")
    if "status_cooldown" in changes:
        fields["status_cooldown"] = _number(changes["status_cooldown"], *COOLDOWN_RANGE,
                                            "статус не чаще, мин")
        said.append("частота статуса")
    if "show" in changes:
        fields["hidden"] = _hidden(current.hidden, changes["show"])
        said.append("вид сообщения")
    chat_keys = {"chat_add", "chat_update", "chat_remove"} & set(changes)
    if chat_keys:
        if not may_edit_chats:
            raise ConfigError("чаты для грузов меняются только в окне на компьютере")
        fields["chats"] = _edited_chats(current.chats, changes)
        said.append("чаты для грузов")
    if not fields:
        raise ConfigError("нечего менять")
    return _change(search_path, "Уведомления: " + ", ".join(said), **fields)


def _edited_chats(chats: tuple[ExtraChat, ...], changes: Mapping[str, Any]) -> tuple:
    chats = tuple(chats)
    if "chat_add" in changes:
        raw = changes["chat_add"] if isinstance(changes["chat_add"], Mapping) else {}
        chat_id = str(raw.get("id") or "").strip()
        if not CHAT_ID.match(chat_id):
            raise ConfigError(CHAT_ID_HINT)
        if any(chat.id == chat_id for chat in chats):
            raise ConfigError("этот чат уже есть в списке")
        if len(chats) >= MAX_CHATS:
            raise ConfigError(f"чатов не больше {MAX_CHATS}")
        chats = chats + (ExtraChat(id=chat_id, name=_name(raw.get("name"))),)
    if "chat_update" in changes:
        raw = changes["chat_update"] if isinstance(changes["chat_update"], Mapping) else {}
        chat_id = str(raw.get("id") or "").strip()
        if not any(chat.id == chat_id for chat in chats):
            raise ConfigError("такого чата нет в списке")
        chats = tuple(_edited_chat(chat, raw) if chat.id == chat_id else chat for chat in chats)
    if "chat_remove" in changes:
        chat_id = str(changes["chat_remove"] or "").strip()
        if not any(chat.id == chat_id for chat in chats):
            raise ConfigError("такого чата нет в списке")
        chats = tuple(chat for chat in chats if chat.id != chat_id)
    return chats


def _edited_chat(chat: ExtraChat, raw: Mapping[str, Any]) -> ExtraChat:
    fields: dict[str, Any] = {}
    for name in CHAT_FLAGS:
        if name in raw:
            fields[name] = _strict_flag(raw[name], name)
    if "name" in raw:
        fields["name"] = _name(raw["name"])
    if "boards" in raw:
        boards = raw["boards"]
        if not isinstance(boards, (list, tuple)) or not all(SLUG.match(str(item))
                                                            for item in boards):
            raise ConfigError("биржи чата — список слагов, например [\"ch\", \"uber\"]")
        fields["boards"] = _slugs(boards)
    return replace(chat, **fields)


def _change(search_path: Path, reason: str, **fields) -> NotifySettings:
    path = Path(search_path)
    with EDITS:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ConfigError(f"search.json не читается: {exc}") from exc
        updated = replace(NotifySettings.parse(data.get(SECTION)), **fields)
        history.snapshot(path, reason)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps({**data, SECTION: updated.as_dict()},
                                        ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)
        with _CACHE_LOCK:
            _CACHE.pop(str(path), None)
    return updated


# ------------------------------------------------------------------ проверка чата

def send_test(token: str, chat: ExtraChat, *, boards: Mapping[str, str] | None = None,
              opener: Callable | None = None) -> dict:
    """Пробное сообщение в чат: видит ли его бот. Токен в ответ не попадает."""
    if not token:
        return {"ok": False, "error": "токен бота не задан — сначала раздел Telegram"}
    names = boards or {}
    what = ("все биржи" if not chat.boards
            else ", ".join(names.get(slug, slug) for slug in chat.boards))
    if chat.hot_only:
        what += ", только 🔥"
    body = json.dumps({"chat_id": chat.id, "text": TEST_TEXT.format(what=what),
                       "disable_notification": chat.silent}).encode("utf-8")
    base = (os.environ.get("TELEGRAM_API_ROOT") or "https://api.telegram.org").rstrip("/")
    request = urllib.request.Request(f"{base}/bot{token}/sendMessage", data=body, method="POST",
                                     headers={"content-type": "application/json"})
    try:
        with (opener or urllib.request.urlopen)(request, timeout=TEST_TIMEOUT_SECONDS) as answer:
            data = json.loads(answer.read() or b"{}")
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 403):
            return {"ok": False, "error": "бот не может писать в этот чат: добавьте его в группу "
                                          "(в канал — администратором) или напишите ему /start"}
        if exc.code in (401, 404):
            return {"ok": False, "error": "Telegram не принял токен бота"}
        return {"ok": False, "error": f"Telegram ответил ошибкой {exc.code}"}
    except (urllib.error.URLError, OSError, ValueError):
        return {"ok": False, "error": "нет связи с Telegram — проверьте интернет"}
    if not data.get("ok"):
        return {"ok": False, "error": "Telegram не принял сообщение"}
    title = ((data.get("result") or {}).get("chat") or {}).get("title") or chat.name or chat.id
    return {"ok": True, "chat": str(title)}


# ------------------------------------------------------------------ мелочи

def _flag(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _strict_flag(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"«{name}» — да или нет")
    return value


def _bounded(value: Any, low: int, high: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(min(max(value, low), high))


def _number(value: Any, low: int, high: int, label: str) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        raise ConfigError(f"«{label}» — число от {low} до {high}") from None
    if not low <= number <= high:
        raise ConfigError(f"«{label}» — число от {low} до {high}")
    return number


def _name(value: Any) -> str:
    return " ".join(str(value or "").split())[:MAX_NAME]


def _slugs(value: Any) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    found: list[str] = []
    for item in value:
        slug = str(item or "").strip().lower()
        if SLUG.match(slug) and slug not in found:
            found.append(slug)
    return tuple(found)


def _hidden(current: frozenset, show: Any) -> frozenset:
    if not isinstance(show, Mapping) or not show:
        raise ConfigError("вид сообщения — какие строки показывать")
    hidden = set(current)
    for key, on in show.items():
        if key not in SHOW_KEYS:
            raise ConfigError(f"нет такой строки: {key}")
        if not isinstance(on, bool):
            raise ConfigError("строку показывают или нет: да или нет")
        (hidden.discard if on else hidden.add)(key)
    return frozenset(hidden)


def _unique(chats: Iterable[ExtraChat]) -> tuple[ExtraChat, ...]:
    seen: set[str] = set()
    kept = []
    for chat in chats:
        if chat.id not in seen:
            seen.add(chat.id)
            kept.append(chat)
    return tuple(kept)

"""Подключения из `.env` для окна настроек на компьютере: Telegram, опрос, меню в Telegram.

Меняется только то, что перечислено в FIELDS, и только после проверки: неверный токен или
перенос строки (им можно было бы дописать в файл чужую настройку) не записываются. Секреты
наружу не отдаются никогда — только «задан» и последние четыре знака. Перед записью
прежний файл кладётся рядом как `.env.bak`. Бот читает `.env` при запуске, поэтому
изменения действуют после его перезапуска.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import quote

from .editing import EDITS
from .errors import ConfigError

ENV_NAME = ".env"
BACKUP_NAME = ".env.bak"
TOKEN_PATTERN = re.compile(r"^\d{6,12}:[A-Za-z0-9_-]{30,}$")
CHAT_PATTERN = re.compile(r"^-?\d{1,20}$")
SECRET_PATTERN = re.compile(r"^\S{6,400}$")
TRUE_WORDS = {"1", "true", "yes", "on", "да", "вкл"}
FALSE_WORDS = {"0", "false", "no", "off", "нет", "выкл"}
CHECK_TIMEOUT_SECONDS = 10


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    kind: str                       # secret | text | number | integer | switch
    group: str
    hint: str = ""
    required: bool = False
    pattern: re.Pattern | None = None
    problem: str = ""
    minimum: float | None = None
    maximum: float | None = None
    default: str = ""


GROUPS = (("telegram", "Telegram"), ("poll", "Опрос и память"), ("menu", "Меню в Telegram"))
FIELDS = (
    Field("TELEGRAM_BOT_TOKEN", "Токен бота", "secret", "telegram",
          hint="выдаёт @BotFather, вида 1234567890:AAH…", required=True, pattern=TOKEN_PATTERN,
          problem="это не токен бота: он вида 1234567890:AAH… (у @BotFather)"),
    Field("TELEGRAM_CHAT_ID", "Чат для грузов", "text", "telegram",
          hint="номер чата; у группы — с минусом, например -1001234567890", required=True,
          pattern=CHAT_PATTERN, problem="это не номер чата: только цифры, у группы — с минусом"),
    Field("POLL_INTERVAL_SECONDS", "Пауза между циклами, с", "number", "poll",
          hint="цикл в основном читает Uber; остальные биржи идут в своём темпе",
          minimum=0.2, maximum=3600, default="300"),
    Field("REPOST_AFTER_MINUTES", "Груз вернулся на борд — прислать снова через, мин", "integer",
          "poll", minimum=0, maximum=1440, default="3"),
    Field("EMPTY_SOURCE_MINUTES", "Биржа пуста дольше — предупредить через, мин", "integer",
          "poll", minimum=1, maximum=1440, default="15"),
    Field("SEARCH_REMIND_MINUTES", "Биржа или направление не ищет — напоминать каждые, мин",
          "integer", "poll", hint="первое сообщение — через 2 мин после сбоя; 0 — без напоминаний",
          minimum=0, maximum=1440, default="15"),
    Field("ALERT_COOLDOWN_MINUTES", "Повторять предупреждения не чаще, мин", "integer", "poll",
          minimum=1, maximum=1440, default="60"),
    Field("POLL_JITTER_SECONDS", "Случайная добавка к паузе, с", "integer", "poll",
          hint="0 — без добавки; добавка делает опрос менее похожим на расписание",
          minimum=0, maximum=600, default="0"),
    Field("SEEN_TTL_DAYS", "Помнить показанные грузы, дней", "integer", "poll",
          hint="груз, которого не видели дольше, придёт снова как новый",
          minimum=1, maximum=60, default="7"),
    Field("TAB_SLEEP_MINUTES", "Усыплять вкладки без просмотра через, мин", "integer", "poll",
          hint="0 — не усыплять: вкладки поиска загружены всегда и освежаются сами. "
               "Число — экономит память: вкладка грузится заново при нажатии; "
               "вкладки бирж не усыпляются",
          minimum=0, maximum=1440, default="0"),
    Field("NOTIFY_ON_FIRST_RUN", "При первом запуске прислать всё, что уже есть", "switch",
          "poll", hint="выключено — первый запуск только запоминает выдачу", default="0"),
    Field("USE_TUNNEL", "Меню открывается из Telegram", "switch", "menu",
          hint="выключите — меню будет только на этом компьютере", default="1"),
    Field("CLOUDFLARE_API_TOKEN", "Cloudflare: постоянный адрес меню", "secret", "menu",
          hint="шаблон «Edit Cloudflare Workers»", pattern=SECRET_PATTERN,
          problem="токен — одна строка без пробелов"),
    Field("VERCEL_TOKEN", "Vercel: страница меню", "secret", "menu", pattern=SECRET_PATTERN,
          problem="токен — одна строка без пробелов"),
)
BY_KEY = {item.key: item for item in FIELDS}


# ------------------------------------------------------------------ чтение

def read_values(root: Path) -> dict[str, str]:
    """Значения из `.env` как есть: KEY=VALUE, комментарии и пустые строки пропускаются."""
    try:
        lines = (Path(root) / ENV_NAME).read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in lines:
        key, value = _split(line)
        if key and key not in values:
            values[key] = value
    return values


def view(root: Path) -> list[dict]:
    """Что показать в окне: по группам, секреты — только маской."""
    values = read_values(root)
    groups = []
    for group, title in GROUPS:
        fields = []
        for item in (field for field in FIELDS if field.group == group):
            raw = values.get(item.key, "")
            fields.append({"key": item.key, "label": item.label, "kind": item.kind,
                           "hint": item.hint, "required": item.required, "set": bool(raw),
                           "value": _shown(item, raw)})
        groups.append({"id": group, "title": title, "fields": fields})
    return groups


def mask(value: str) -> str:
    return "••••" + value[-4:] if len(value) > 8 else "••••"


# ------------------------------------------------------------------ запись

def update(root: Path, changes: Mapping[str, Any]) -> list[str]:
    """Меняет перечисленные настройки. Возвращает, какие правда изменились.

    Секрет: пустая строка — оставить как есть, None — убрать (если он не обязательный).
    Всё проверяется до записи: при любой ошибке файл не трогается.
    """
    if not isinstance(changes, Mapping):
        raise ConfigError("настройки — объектом {имя: значение}")
    path = Path(root) / ENV_NAME
    with EDITS:
        current = read_values(root)
        wanted: dict[str, str | None] = {}
        for key, raw in changes.items():
            item = BY_KEY.get(str(key))
            if item is None:
                raise ConfigError(f"эту настройку отсюда менять нельзя: {str(key)[:40]}")
            value = _checked(item, raw)
            if value is _KEEP or value == current.get(item.key):
                continue
            if value is None and item.key not in current:
                continue
            wanted[item.key] = value
        if not wanted:
            return []
        _write(path, wanted)
    return list(wanted)


_KEEP = object()


def _checked(item: Field, raw: Any):
    """Проверенное значение строкой; None — убрать строку; _KEEP — не трогать."""
    if item.kind == "switch":
        return "1" if _switch(raw) else "0"
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if item.kind == "secret" and raw is not None:
            return _KEEP                # пустое поле пароля — «не менять»
        if item.required:
            raise ConfigError(f"«{item.label}» обязательно")
        return None
    text = str(raw).strip()
    if "\n" in text or "\r" in text:
        raise ConfigError(f"«{item.label}»: значение в одну строку, без переносов")
    if item.kind in ("number", "integer"):
        return _number(item, text)
    if item.pattern is not None and not item.pattern.match(text):
        raise ConfigError(item.problem or f"«{item.label}»: неверное значение")
    return text


def _switch(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    word = str(raw).strip().lower()
    if word in TRUE_WORDS:
        return True
    if word in FALSE_WORDS:
        return False
    raise ConfigError("переключатель — да или нет")


def _number(item: Field, text: str) -> str:
    try:
        number = float(text.replace(",", "."))
    except ValueError as exc:
        raise ConfigError(f"«{item.label}»: нужно число") from exc
    if item.kind == "integer" and not number.is_integer():
        raise ConfigError(f"«{item.label}»: нужно целое число")
    if item.minimum is not None and number < item.minimum:
        raise ConfigError(f"«{item.label}»: не меньше {item.minimum:g}")
    if item.maximum is not None and number > item.maximum:
        raise ConfigError(f"«{item.label}»: не больше {item.maximum:g}")
    return str(int(number)) if number.is_integer() else f"{number:g}"


def _write(path: Path, wanted: Mapping[str, str | None]) -> None:
    """Правит строки на месте: порядок и комментарии остаются, новые — в конец."""
    try:
        original = path.read_text(encoding="utf-8-sig")
    except OSError:
        original = ""
    lines, done = [], set()
    for line in original.splitlines():
        key, _value = _split(line)
        if key in wanted:
            if key in done or wanted[key] is None:
                continue                # дубликат или убранная настройка
            lines.append(f"{key}={wanted[key]}")
            done.add(key)
        else:
            lines.append(line)
    lines.extend(f"{key}={value}" for key, value in wanted.items()
                 if key not in done and value is not None)
    if original:
        (path.parent / BACKUP_NAME).write_text(original, encoding="utf-8")
    temporary = path.with_name(ENV_NAME + ".tmp")
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _split(line: str) -> tuple[str, str]:
    text = line.strip()
    if not text or text.startswith("#") or "=" not in text:
        return "", ""
    key, value = text.split("=", 1)
    key = key.strip()
    if key.startswith("export "):
        key = key[len("export "):].strip()
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return key, value


def _shown(item: Field, raw: str):
    if item.kind == "secret":
        return mask(raw) if raw else ""
    if item.kind == "switch":
        return (raw or item.default).strip().lower() in TRUE_WORDS
    return raw or item.default


# ------------------------------------------------------------------ проверка Telegram

def check_telegram(root: Path, *, token: str = "", chat_id: str = "",
                   opener: Callable | None = None) -> dict:
    """Пускает ли Telegram с этим токеном и видит ли бот чат. Ничего не отправляет.

    Токен в ответ (и в текст ошибки) не попадает: в адресе запроса он есть, а ошибку
    увидит человек на экране.
    """
    values = read_values(root)
    token = (token or values.get("TELEGRAM_BOT_TOKEN", "")).strip()
    chat_id = (chat_id or values.get("TELEGRAM_CHAT_ID", "")).strip()
    if not token:
        return {"ok": False, "error": "токен бота не задан"}
    base = (os.environ.get("TELEGRAM_API_ROOT") or "https://api.telegram.org").rstrip("/")
    ask = opener or urllib.request.urlopen
    try:
        me = _telegram(ask, f"{base}/bot{token}/getMe")
    except urllib.error.HTTPError as exc:
        reason = ("Telegram не принял токен — проверьте его у @BotFather"
                  if exc.code in (401, 404) else f"Telegram ответил ошибкой {exc.code}")
        return {"ok": False, "error": reason}
    except (urllib.error.URLError, OSError, ValueError):
        return {"ok": False, "error": "нет связи с Telegram — проверьте интернет"}
    bot = "@" + str(me.get("username") or "?")
    if not chat_id:
        return {"ok": True, "bot": bot, "chat": ""}
    try:
        chat = _telegram(ask, f"{base}/bot{token}/getChat?chat_id={quote(chat_id)}")
    except urllib.error.HTTPError:
        return {"ok": False, "bot": bot,
                "error": f"{bot} не видит этот чат: добавьте бота в группу или напишите ему /start"}
    except (urllib.error.URLError, OSError, ValueError):
        return {"ok": False, "bot": bot, "error": "нет связи с Telegram — проверьте интернет"}
    title = chat.get("title") or " ".join(part for part in (chat.get("first_name"),
                                                           chat.get("last_name")) if part)
    return {"ok": True, "bot": bot, "chat": str(title or chat.get("username") or chat_id)}


def _telegram(ask: Callable, url: str) -> dict:
    with ask(url, timeout=CHECK_TIMEOUT_SECONDS) as response:
        data = json.loads(response.read() or b"{}")
    if not data.get("ok"):
        raise ValueError("Telegram ответил без ok")
    result = data.get("result")
    return result if isinstance(result, dict) else {}

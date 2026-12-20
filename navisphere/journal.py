"""Журнал бота: файл, последние ошибки для `/log` и отчёт о сбое.

Раньше всё, что знал бот, жило только в окне консоли: закрыли окно — пропало, а
об ошибках вы узнавали по скриншотам. Теперь:

* всё пишется в `logs/navisphere.log` (с ротацией, чтобы файл не рос вечно);
* последние предупреждения и ошибки держатся в памяти для команды `/log`;
* при серьёзном сбое бот сам присылает в чат отчёт-файл.

Всё, что уходит в чат, проходит через `redact`: токены, ключи меню и заголовки
входа на биржи вычищаются.
"""

from __future__ import annotations

import collections
import datetime
import json
import logging
import re
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

FILE_NAME = "navisphere.log"
MAX_BYTES = 2_000_000
BACKUPS = 5
RECENT_LIMIT = 60
FILE_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"

# Что вычищается из текста, уходящего в чат.
SECRETS = (
    (re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{25,}"), "<токен бота>"),
    (re.compile(r"(key=)[A-Za-z0-9_\-]{8,}"), r"\1***"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.I), r"\1***"),
    (re.compile(r"((?:apikey|x-membership-code|okta-auth|authorization|cookie|"
                r"x-csrf-token|organization-id)['\"]?\s*[:=]\s*['\"]?)[^'\"\s,}]+", re.I),
     r"\1***"),
)
ICONS = {"WARNING": "⚠️", "ERROR": "❌", "CRITICAL": "🛑"}


class _Recent(logging.Handler):
    """Последние предупреждения и ошибки — для команды /log."""

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.lines: collections.deque[str] = collections.deque(maxlen=RECENT_LIMIT)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            moment = datetime.datetime.fromtimestamp(record.created).strftime("%H:%M:%S")
            icon = ICONS.get(record.levelname, "•")
            self.lines.append(f"{moment} {icon} {record.getMessage()}")
        except Exception:  # noqa: BLE001 — журнал не должен ронять бота
            self.handleError(record)


_RECENT = _Recent()
_FILE: list[RotatingFileHandler] = []


def attach(log_dir: Path) -> Path:
    """Подключает файл журнала и память ошибок. Повторный вызов ничего не дублирует."""
    target = Path(log_dir)
    target.mkdir(parents=True, exist_ok=True)
    path = target / FILE_NAME
    root = logging.getLogger()
    if _RECENT not in root.handlers:
        root.addHandler(_RECENT)
    if not _FILE:
        handler = RotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=BACKUPS,
                                      encoding="utf-8")
        handler.setFormatter(logging.Formatter(FILE_FORMAT))
        handler.setLevel(logging.INFO)
        root.addHandler(handler)
        _FILE.append(handler)
        if root.level > logging.INFO or root.level == logging.NOTSET:
            root.setLevel(logging.INFO)
    return Path(_FILE[0].baseFilename)


def path() -> Path | None:
    return Path(_FILE[0].baseFilename) if _FILE else None


def flush() -> None:
    for handler in _FILE:
        handler.flush()


def reset() -> None:
    """Отключает журнал (тестам и повторному запуску)."""
    root = logging.getLogger()
    for handler in list(_FILE):
        root.removeHandler(handler)
        handler.close()
    _FILE.clear()
    if _RECENT in root.handlers:
        root.removeHandler(_RECENT)
    _RECENT.lines.clear()


def recent(limit: int = 15) -> list[str]:
    """Последние предупреждения и ошибки, уже без секретов."""
    return [redact(line) for line in list(_RECENT.lines)[-limit:]]


def redact(text: str) -> str:
    cleaned = str(text)
    for pattern, replacement in SECRETS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def tail(log_path: Path | None = None, *, lines: int = 300) -> str:
    """Последние строки файла журнала, без секретов."""
    source = Path(log_path) if log_path else path()
    if source is None or not source.exists():
        return ""
    flush()
    with open(source, encoding="utf-8", errors="replace") as handle:
        kept = collections.deque(handle, maxlen=lines)
    return redact("".join(kept))


def crash_report(error: BaseException | str, *, status_path: Path | None = None) -> bytes:
    """Отчёт о сбое для чата: ошибка, состояние последнего цикла, хвост журнала."""
    if isinstance(error, BaseException):
        trace = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    else:
        trace = str(error)
    state = ""
    if status_path is not None:
        try:
            state = json.dumps(json.loads(Path(status_path).read_text(encoding="utf-8")),
                               ensure_ascii=False, indent=2)
        except (OSError, ValueError):
            state = "(состояние не читается)"
    parts = [
        f"Отчёт о сбое NavisphereBot — {datetime.datetime.now():%Y-%m-%d %H:%M:%S}",
        "", "== Ошибка ==", trace.strip(),
        "", "== Последний цикл ==", state or "(нет данных)",
        "", "== Последние предупреждения ==", "\n".join(recent(30)) or "(нет)",
        "", "== Журнал (хвост) ==", tail(lines=200) or "(журнал пуст)",
    ]
    return redact("\n".join(parts)).encode("utf-8")

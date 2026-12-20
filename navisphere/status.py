"""Снимок последнего цикла: что бот прочитал и когда.

Нужен меню бота: по нему видно, жив ли опрос, сколько грузов дал каждый сайт и
когда был последний цикл. Пишется после каждого опроса, читается кем угодно.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Iterable, Mapping

LOG = logging.getLogger(__name__)


def save_status(path: Path, *, total: int, new: int, sent: int,
                failed: Iterable[str], by_source: Mapping[str, int],
                next_poll_seconds: float, reasons: Mapping[str, str] | None = None,
                reads: Mapping[str, Mapping] | None = None,
                lanes: Mapping[str, Mapping] | None = None,
                down: Mapping[str, Any] | None = None,
                attention: Iterable[Mapping[str, Any]] = ()) -> None:
    """Записывает снимок цикла. Сбой записи не должен ронять опрос."""
    payload = {
        "at": time.time(),
        "total": int(total),
        "new": int(new),
        "sent": int(sent),
        "failed": list(failed),
        "reasons": {str(name): str(text) for name, text in dict(reasons or {}).items()},
        "by_source": {str(name): int(count) for name, count in dict(by_source).items()},
        "next_poll_seconds": round(float(next_poll_seconds), 1),
        # Когда каждая биржа прочиталась в последний раз и сколько раз за минуту.
        "reads": {str(name): {"at": info.get("at"), "per_min": int(info.get("per_min") or 0)}
                  for name, info in dict(reads or {}).items()},
        # Сколько грузов на каждом направлении каждой биржи (`lane_stats`).
        "lanes": {str(name): dict(info) for name, info in dict(lanes or {}).items()},
        # Что сейчас не ищет — биржи и направления (`search_watch`): окно рисует красным.
        "down": dict(down or {"boards": {}, "lanes": {}}),
        # Биржи, которые ждут человека на входе (код, капча, вход руками): окно всплывает.
        "attention": [dict(item) for item in attention],
    }
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    except OSError as exc:
        LOG.debug("Снимок цикла не записался: %s", exc)


def load_status(path: Path) -> dict:
    """Последний снимок. Нет файла или он битый — пустой словарь."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_menu(path: Path, *, menu_url: str, public_url: str = "") -> None:
    """Запоминает, по каким ссылкам открывается меню этого запуска.

    Ключ в ссылке новый при каждом запуске, а окно бота легко потерять из виду —
    пусть ссылка лежит рядом с остальными файлами бота.
    """
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps({"at": time.time(), "menu_url": menu_url,
                                   "public_url": public_url},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    except OSError as exc:
        LOG.debug("Ссылка на меню не записалась: %s", exc)


def load_menu(path: Path) -> dict:
    """Ссылки на меню последнего запуска."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

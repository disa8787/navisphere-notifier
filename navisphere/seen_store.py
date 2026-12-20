"""Хранилище уже отправленных грузов — защита от повторных уведомлений.

Кроме факта показа храним тип брони: у C.H. Robinson груз умеет из «Online only»
стать «Contact CHR», и про это надо сообщить, хотя груз уже показывали.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

LOG = logging.getLogger(__name__)

SCHEMA_VERSION = 2


@dataclass(frozen=True)
class SeenStore:
    """Неизменяемый снимок: ключ груза → {время первого показа, тип брони}."""

    entries: Mapping[str, Mapping[str, object]]

    @classmethod
    def empty(cls) -> "SeenStore":
        return cls(entries={})

    @classmethod
    def load(cls, path: Path) -> "SeenStore":
        if not path.exists():
            return cls.empty()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            # Битый файл не должен ронять сервис: хуже всего здесь — молча
            # уйти в бесконечные дубли, поэтому громко логируем и начинаем с нуля.
            LOG.error("Не удалось прочитать %s (%s). Начинаем с пустого стора.", path, exc)
            return cls.empty()

        raw = payload.get("entries") if isinstance(payload, dict) else None
        if not isinstance(raw, dict):
            LOG.error("Неожиданная структура %s. Начинаем с пустого стора.", path)
            return cls.empty()

        entries = {}
        for key, value in raw.items():
            record = _as_record(value)
            if record is not None:
                entries[str(key)] = record
        return cls(entries=entries)

    def is_empty(self) -> bool:
        return not self.entries

    def __contains__(self, key: str) -> bool:
        return key in self.entries

    def __len__(self) -> int:
        return len(self.entries)

    def kind_of(self, key: str) -> str:
        """Каким типом брони груз был показан в прошлый раз."""
        record = self.entries.get(key)
        return str(record.get("kind", "")) if record else ""

    def seen_at(self, key: str) -> float:
        record = self.entries.get(key)
        return float(record.get("at", 0.0)) if record else 0.0

    def last_seen(self, key: str) -> float:
        """Когда груз в последний раз видели на борде (для старых записей — первый показ)."""
        record = self.entries.get(key)
        if not record:
            return 0.0
        return float(record.get("last") or record.get("at") or 0.0)

    def remember(self, items: Iterable, *, now: float | None = None) -> "SeenStore":
        """Возвращает НОВЫЙ стор с добавленными ключами.

        Принимает и просто ключи, и пары «ключ, тип брони»: тип нужен, чтобы
        заметить смену статуса у уже показанного груза.
        """
        moment = time.time() if now is None else now
        updated = dict(self.entries)
        for item in items:
            key, kind = item if isinstance(item, tuple) else (item, "")
            previous = updated.get(key)
            # Время первого показа не сдвигаем; «last» — когда груз видели последний раз.
            at = float(previous.get("at", moment)) if previous else moment
            updated[str(key)] = {"at": at, "kind": str(kind or ""), "last": moment}
        return SeenStore(entries=updated)

    def prune(self, ttl_days: int, *, now: float | None = None) -> "SeenStore":
        """Убирает грузы, которых не видели на борде дольше ttl: файл не растёт бесконечно,
        а груз, который всё ещё висит, не приходит заново как новый."""
        if ttl_days <= 0:
            return self
        moment = time.time() if now is None else now
        cutoff = moment - ttl_days * 86_400
        kept = {key: record for key, record in self.entries.items()
                if self.last_seen(key) >= cutoff}
        return self if len(kept) == len(self.entries) else SeenStore(entries=kept)

    def save(self, path: Path) -> None:
        """Атомарная запись: temp-файл + os.replace, чтобы не потерять стор при падении."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        payload = {
            "version": SCHEMA_VERSION,
            "updated_at": time.time(),
            "entries": {key: dict(record) for key, record in self.entries.items()},
        }
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)


def _as_record(value: object) -> dict | None:
    """Приводит запись к единому виду, понимая и старый формат (просто время)."""
    if isinstance(value, (int, float)):
        return {"at": float(value), "kind": ""}
    if isinstance(value, Mapping):
        at = value.get("at")
        if isinstance(at, (int, float)):
            record = {"at": float(at), "kind": str(value.get("kind") or "")}
            last = value.get("last")
            if isinstance(last, (int, float)):
                record["last"] = float(last)
            return record
    return None

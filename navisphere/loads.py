"""Модель груза: извлечение из JSON/DOM, идентификатор, текст уведомления."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

from .telegram import escape

WHITESPACE = re.compile(r"\s+")

# Как портал помечает способ бронирования. «Contact CHR» — это текст кнопки,
# «Online only» — отдельный тег рядом с грузом.
KIND_CONTACT = "contact"
KIND_ONLINE = "online"
KIND_LABELS = {
    KIND_CONTACT: "📞 Contact CHR",
    KIND_ONLINE: "🌐 Online only",
}


def kind_change_note(was: str, became: str) -> str:
    """«Был Online only, стал Contact CHR» — человеку сразу понятно, что это не дубль."""
    return (f"Статус изменился: {KIND_LABELS.get(was, was)}"
            f" → {KIND_LABELS.get(became, became)}")
# «( 7 mi)» в названии города — это подплечо, а не часть адреса.
DEADHEAD_IN_TEXT = re.compile(r"\(\s*[\d,]+\s*mi\s*\)", re.I)
CONTACT_MARKER = "contact chr"
ONLINE_MARKER = "online only"

# Поля, из которых собирается отпечаток, когда у груза нет явного номера.
# Ставка сюда НЕ входит: у одного и того же груза она меняется между опросами,
# и по ней он каждый раз выглядел бы новым. Вес — входит: без него два разных
# груза одного направления в один день склеивались, и второй не приходил никогда.
FINGERPRINT_FIELDS = ("origin", "destination", "pickup_date", "equipment", "weight")


def clean(value: Any) -> str:
    """Нормализует текст: схлопывает пробелы, убирает края."""
    if value is None:
        return ""
    return WHITESPACE.sub(" ", str(value)).strip()


@dataclass(frozen=True)
class Load:
    """Один груз из результатов поиска. Неизменяемый."""

    load_id: str = ""
    origin: str = ""
    destination: str = ""
    pickup_date: str = ""
    delivery_date: str = ""
    equipment: str = ""
    miles: str = ""
    rate: str = ""
    stops: str = ""
    weight: str = ""
    deadhead: str = ""
    booking: str = ""
    tag: str = ""
    commodity: str = ""
    pallets: str = ""
    cargo_value: str = ""
    load_type: str = ""
    eq_length: str = ""
    requirements: str = ""
    shipper: str = ""
    rate_per_mile: str = ""
    url: str = ""
    lane: str = ""
    # Когда груз выложен (ISO-время): по нему уведомление говорит «5 мин назад».
    posted: str = ""
    # Телефон для брони, если биржа его даёт: по нему звонят за «Contact CHR».
    contact: str = ""
    # Короткий код источника входит в ключ дедупликации: номера грузов на
    # разных сайтах могут совпасть, а грузы это разные.
    source: str = ""
    source_name: str = ""
    # Выгодный по общим правилам: уведомление выделяется. На память о грузах не влияет.
    hot: bool = field(default=False, compare=False)
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def kind(self) -> str:
        """Способ бронирования: contact, online или пусто, если разметка незнакомая."""
        if CONTACT_MARKER in clean(self.booking).lower():
            return KIND_CONTACT
        if ONLINE_MARKER in clean(self.tag).lower():
            return KIND_ONLINE
        return ""

    @property
    def kind_label(self) -> str:
        return KIND_LABELS.get(self.kind, "")

    @property
    def key(self) -> str:
        """Стабильный ключ для дедупликации между опросами."""
        prefix = f"{clean(self.source).lower()}:" if self.source else ""
        if self.load_id:
            return f"{prefix}id:{clean(self.load_id).lower()}"
        parts = "|".join(clean(getattr(self, name)).lower() for name in FINGERPRINT_FIELDS)
        digest = hashlib.sha1(parts.encode("utf-8")).hexdigest()[:16]
        return f"{prefix}fp:{digest}"

    @property
    def fingerprint(self) -> str:
        """Суть груза: тот же маршрут, те же даты, тот же вес.

        Биржа умеет снять объявление и выложить заново с новым номером — по
        номеру это новый груз, а по сути тот же. Подплечо («(7 mi)») в счёт не
        идёт: оно считается от точки лейна и у разных поисков разное.
        """
        parts = [_without_deadhead(getattr(self, name)) for name in FINGERPRINT_FIELDS]
        if not any(parts):
            return ""
        prefix = f"{clean(self.source).lower()}:" if self.source else ""
        digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]
        return f"{prefix}same:{digest}"

    def keys(self) -> tuple[str, ...]:
        """Все имена, под которыми груз считается уже показанным."""
        return tuple(name for name in (self.key, self.fingerprint) if name)

    def marks(self, kind: str | None = None) -> list[tuple[str, str]]:
        """Что записать в память о показанных грузах."""
        label = self.kind if kind is None else kind
        return [(name, label) for name in self.keys()]

    def with_lane(self, lane: str) -> "Load":
        """Возвращает копию с проставленным лейном (без мутации оригинала)."""
        return replace(self, lane=lane)

    def is_empty(self) -> bool:
        return not any(
            clean(getattr(self, name))
            for name in ("load_id", "origin", "destination", "rate")
        )


def _without_deadhead(value: Any) -> str:
    """Убирает из «Lincolnshire, IL (7 mi)» расстояние до точки поиска."""
    text = clean(value).lower()
    return DEADHEAD_IN_TEXT.sub("", text).strip(" ,")


def dig(source: Any, path: str) -> Any:
    """Достаёт значение по пути вида ``a.b.0.c``. Отсутствие пути — не ошибка."""
    current = source
    for part in path.split("."):
        if current is None:
            return None
        if isinstance(current, Mapping):
            current = current.get(part)
        elif isinstance(current, Sequence) and not isinstance(current, (str, bytes)):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            current = getattr(current, part, None)
    return current


def from_record(record: Mapping[str, Any], mapping: Mapping[str, str], lane: str = "") -> Load:
    """Собирает Load из JSON-записи по карте полей ``{поле_load: путь_в_json}``."""
    values = {name: clean(dig(record, path)) for name, path in mapping.items()}
    known = {name: values.get(name, "") for name in Load.__dataclass_fields__ if name != "raw"}
    known["lane"] = lane or known.get("lane", "")
    return Load(**known, raw=dict(record))


def _rate_line(load: Load) -> str:
    """Ставка вместе с ценой за милю, если сайт её показывает."""
    if load.rate and load.rate_per_mile:
        return f"{load.rate} ({load.rate_per_mile})"
    return load.rate or load.rate_per_mile


def format_load(load: Load, note: str = "") -> str:
    """Текст уведомления. Сам формат живёт в message.py — здесь для старых вызовов."""
    from .message import format_message  # noqa: PLC0415 — message зависит от loads

    return format_message(load, note)


def format_batch(loads: Sequence[Load]) -> list[str]:
    """Одно сообщение на груз — так их удобнее пересылать и обсуждать."""
    return [format_load(load) for load in loads]

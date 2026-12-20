"""Уведомление о грузе для Telegram.

Порядок строк — порядок, в котором диспетчер принимает решение: откуда и куда,
когда, сколько платят за милю, что везём, как бронировать. Каждая строка
начинается со значка, чтобы глаз находил нужное без чтения подписей. Пустых
строк не бывает: нет данных — нет строки.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode

from .gchat import BUTTON_TEXT, callback_data
from .loads import KIND_CONTACT, KIND_ONLINE, Load, clean
from .rules import rate_per_mile, rate_with_deadhead
from .telegram import escape

DEADHEAD = re.compile(r"\s*\(\s*([\d,]+)\s*mi\s*\)", re.I)
MAPS = "https://www.google.com/maps/dir/?"
EQUIPMENT = {"V": "Van", "VAN": "Van", "R": "Reefer", "F": "Flatbed"}


def format_message(load: Load, note: str = "", *, now: datetime | None = None,
                   hide: frozenset | set = frozenset()) -> str:
    """Текст уведомления (parse_mode=HTML).

    :param hide: какие строки не показывать (`notify_settings.SHOW`); маршрут — всегда.
    """
    lines = [_header(load)]
    if note:
        lines.append(f"♻️ <b>{escape(note)}</b>")
    lines.append("")

    origin, origin_dh = _split(load.origin)
    destination, destination_dh = _split(load.destination)
    route = " → ".join(escape(part) for part in (origin, destination) if part)
    if route:
        lines.append(f"<b>{route}</b>")
    deadheads = _deadheads(origin_dh, destination_dh)
    if deadheads and "deadhead" not in hide:
        lines.append(f"↳ {deadheads}")

    parts = (("dates", lambda: _dates(load)), ("money", lambda: _money(load)),
             ("cargo", lambda: _cargo(load)), ("truck", lambda: _truck(load)),
             ("requirements", lambda: _mark("⚠️", load.requirements)),
             ("shipper", lambda: _mark("🏭", load.shipper)),
             ("booking", lambda: _booking(load)),
             ("cargo_value", lambda: _mark("💰", f"Стоимость груза {load.cargo_value}"
                                           if clean(load.cargo_value) else "")),
             ("age", lambda: _age(load.posted, now)))
    for key, line in parts:
        text = "" if key in hide else line()
        if text:
            lines.append(text)

    if clean(load.load_id) and "load_id" not in hide:
        lines.append(f"# <code>{escape(load.load_id)}</code>")
    return "\n".join(lines)


def buttons(load: Load, *, gchat: bool = False,
            hide: frozenset | set = frozenset()) -> dict | None:
    """Кнопки под уведомлением: открыть груз, маршрут на карте и «В G-chat», если включено."""
    row = []
    if clean(load.url) and "open_button" not in hide:
        row.append({"text": "🔗 Открыть груз", "url": load.url})
    origin, _ = _split(load.origin)
    destination, _ = _split(load.destination)
    if origin and destination and "map_button" not in hide:
        query = urlencode({"api": "1", "origin": origin, "destination": destination,
                           "travelmode": "driving"})
        row.append({"text": "🗺 Маршрут", "url": MAPS + query})
    rows = [row] if row else []
    data = callback_data(load.load_id, load.source) if gchat and clean(load.load_id) else ""
    if data:
        rows.append([{"text": BUTTON_TEXT, "callback_data": data}])
    return {"inline_keyboard": rows} if rows else None


# ------------------------------------------------------------------ строки


def _header(load: Load) -> str:
    board = escape(clean(load.source_name))
    lane = escape(clean(load.lane))
    title = " · ".join(part for part in (f"<b>{board}</b>" if board else "", lane) if part)
    icon = "🔥" if load.hot else "🆕"
    return f"{icon} {title or '<b>Новый груз</b>'}"


def _split(place: Any) -> tuple[str, str]:
    """«Grand Prairie, TX (18 mi)» → («Grand Prairie, TX», «18»)."""
    text = clean(place)
    match = DEADHEAD.search(text)
    if not match:
        return text, ""
    return DEADHEAD.sub("", text).strip(" ,"), match.group(1)


def _deadheads(origin: str, destination: str) -> str:
    parts = []
    if origin:
        parts.append(f"подсыл {origin} mi")
    if destination:
        parts.append(f"от точки назначения {destination} mi")
    return " · ".join(parts)


def _dates(load: Load) -> str:
    pickup, delivery = clean(load.pickup_date), clean(load.delivery_date)
    if not (pickup or delivery):
        return ""
    return "🗓 " + " → ".join(escape(part) for part in (pickup, delivery) if part)


def _money(load: Load) -> str:
    """Ставка, цена мили и расстояние — одной строкой: по ней решают, брать ли."""
    parts = []
    if clean(load.rate):
        parts.append(f"<b>{escape(load.rate)}</b>")
    rpm = clean(load.rate_per_mile)
    if not rpm:
        value = rate_per_mile(load)
        rpm = f"${value:.2f}/mi" if value else ""
    if rpm:
        all_in = rate_with_deadhead(load)
        parts.append(escape(rpm) + (f" (с подсылом ${all_in:.2f})" if all_in else ""))
    if clean(load.miles):
        parts.append(f"{escape(load.miles)} mi")
    return "💵 " + " · ".join(parts) if parts else ""


def _cargo(load: Load) -> str:
    weight = clean(load.weight)
    if weight and "lb" not in weight.lower():
        weight = f"{weight} lb"
    parts = [clean(load.commodity), clean(load.pallets), weight]
    parts = [escape(part) for part in parts if part]
    return "📦 " + " · ".join(parts) if parts else ""


def _truck(load: Load) -> str:
    equipment = EQUIPMENT.get(clean(load.equipment).upper(), clean(load.equipment))
    parts = [equipment, clean(load.eq_length), clean(load.load_type)]
    parts = [escape(part) for part in parts if part]
    stops = clean(load.stops)
    if stops and stops not in ("1", "2"):
        parts.append(f"стопов {escape(stops)}")
    return "🚛 " + " · ".join(parts) if parts else ""


def _booking(load: Load) -> str:
    """Как бронировать: звонком, только онлайн или «Book It Now»."""
    phone = clean(load.contact)
    if load.kind == KIND_CONTACT:
        return "📞 Contact CHR" + (f" · {escape(phone)}" if phone else "")
    if load.kind == KIND_ONLINE:
        return "🌐 Online only"
    if clean(load.booking):
        return f"⚡ {escape(load.booking)}" + (f" · {escape(phone)}" if phone else "")
    return f"📞 {escape(phone)}" if phone else ""


def _mark(icon: str, value: Any) -> str:
    text = clean(value)
    return f"{icon} {escape(text)}" if text else ""


def _age(posted: Any, now: datetime | None) -> str:
    """«⏱ выложен 14:02 · дошёл за 1 мин» — по часам этого компьютера.

    Время без часового пояса не толкуем (у CH там только дата) — не выдумываем.
    """
    text = clean(posted)
    if not text:
        return ""
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if moment.tzinfo is None:
        return ""
    current = now or datetime.now(timezone.utc)
    seconds = int((current - moment).total_seconds())
    if seconds < 0:
        return ""
    local = moment.astimezone()
    today = current.astimezone(local.tzinfo).date()
    shown = (f"{local:%H:%M}" if local.date() == today
             else f"{local.strftime('%a %b')} {local.day}, {local:%H:%M}")
    return f"⏱ выложен {shown} · {_delay(seconds)}"


def _delay(seconds: int) -> str:
    minutes = seconds // 60
    if minutes < 1:
        return "дошёл меньше чем за минуту"
    if minutes < 60:
        return f"дошёл за {minutes} мин"
    if minutes < 48 * 60:
        return f"дошёл за {minutes // 60} ч"
    return f"дошёл за {minutes // (60 * 24)} дн"

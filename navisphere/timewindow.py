"""Время остановки в уведомлении: день и окно — так, как его даёт биржа.

«Wed Nov 18, 08:00–15:00» — открытое окно (склад принимает с 8 до 15);
«Wed Nov 18, 15:00» — точное время записи; «Wed Nov 18» — время не указано или весь день;
«Wed Nov 18, 22:00 – Thu Nov 19, 06:00» — окно через полночь.
"""

from __future__ import annotations

from datetime import datetime


def day(moment: datetime) -> str:
    """«Wed Nov 18» — без ведущего нуля в числе, как пишут биржи."""
    return f"{moment.strftime('%a %b')} {moment.day}"


def window(begin: datetime | None, end: datetime | None = None) -> str:
    """Окно от `begin` до `end`; конец не позже начала — значит, время одно."""
    if begin is None:
        return ""
    if end is not None and end <= begin:
        end = None
    if _whole_day(begin, end):
        return day(begin)
    text = f"{day(begin)}, {begin:%H:%M}"
    if end is None:
        return text
    if end.date() == begin.date():
        return f"{text}–{end:%H:%M}"
    return f"{text} – {day(end)}, {end:%H:%M}"


def _whole_day(begin: datetime, end: datetime | None) -> bool:
    """С полуночи и без конца (или до 23:59 того же дня) — биржа знает только день."""
    if (begin.hour, begin.minute) != (0, 0):
        return False
    if end is None:
        return True
    return end.date() == begin.date() and (end.hour, end.minute) >= (23, 59)

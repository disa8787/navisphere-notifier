"""Сторож поиска: какая биржа и какое направление сейчас не ищут — и человек об этом знает.

25.11 направление Arrive «Mundelein → Dallas» не искалось шесть часов (сервер Arrive не
принял набор трейлеров), а в Telegram о нём не было ни слова — только журнал. Сам Arrive
без входа бот поминал раз в час. Груз ушёл к другим.

Теперь всё, что не ищет дольше `first_after` (2 мин; короткие сбои проходят сами), —
сразу сообщением с причиной; дальше — напоминание каждые `remind_minutes` (15 мин, 0 —
не напоминать), пока не наладится; наладилось — «🟢 снова ищет». Пока лежит вся биржа, о
её направлениях отдельно не пишем — хватает сообщения о бирже. Снимок (`snapshot`) — в
status.json: из него окно рисует, что сейчас не ищется.
"""

from __future__ import annotations

import copy
import threading
import time
from dataclasses import dataclass, replace
from typing import Callable, Iterable

FIRST_ALERT_SECONDS = 120
REMIND_MINUTES = 15


@dataclass(frozen=True)
class _Outage:
    since: float
    reason: str
    told: float = 0.0           # когда последний раз сказали; 0 — ещё не говорили


class SearchWatch:
    def __init__(self, *, first_after: float = FIRST_ALERT_SECONDS,
                 remind_minutes: float = REMIND_MINUTES,
                 clock: Callable[[], float] | None = None) -> None:
        self.first_after = float(first_after)
        self.remind_minutes = float(remind_minutes)
        # Время берётся при каждом вызове: сценарии тестов двигают time.time.
        self._clock = clock or (lambda: time.time())
        self._lock = threading.Lock()
        self._boards: dict[str, _Outage] = {}
        self._lanes: dict[tuple[str, str], _Outage] = {}
        self._news: list[str] = []

    def configure(self, *, remind_minutes: float | None = None) -> None:
        if remind_minutes is not None:
            self.remind_minutes = max(0.0, float(remind_minutes))

    # ---------------------------------------------------------------- что случилось

    def board_failed(self, board: str, reason: str) -> None:
        with self._lock:
            self._boards[board] = self._failed(self._boards.get(board), reason)

    def board_fine(self, board: str) -> None:
        with self._lock:
            outage = self._boards.pop(board, None)
            if outage is not None and outage.told:
                self._news.append(f"🟢 {board} снова ищет (не искала "
                                  f"{_duration(self._clock() - outage.since)}).")

    def lane_failed(self, board: str, lane: str, reason: str) -> None:
        with self._lock:
            key = (board, lane)
            self._lanes[key] = self._failed(self._lanes.get(key), reason)

    def lane_fine(self, board: str, lane: str) -> None:
        with self._lock:
            outage = self._lanes.pop((board, lane), None)
            if outage is not None and outage.told:
                self._news.append(f"🟢 {board} · {lane} снова ищется (не искалось "
                                  f"{_duration(self._clock() - outage.since)}).")

    def keep_lanes(self, board: str, lanes: Iterable[str]) -> None:
        """Убранные и поставленные на паузу направления забываются молча.

        «Направление · Reefer» (тип трейлера Arrive) — часть своего направления.
        """
        wanted = set(lanes)

        def kept(name: str) -> bool:
            return name in wanted or name.split(" · ")[0] in wanted

        with self._lock:
            for key in [key for key in self._lanes if key[0] == board and not kept(key[1])]:
                self._lanes.pop(key, None)

    def _failed(self, known: _Outage | None, reason: str) -> _Outage:
        if known is None:
            return _Outage(since=self._clock(), reason=reason)
        return replace(known, reason=reason or known.reason)

    # ---------------------------------------------------------------- что сказать

    def messages(self) -> list[str]:
        """Что пора сказать человеку прямо сейчас (и отметить сказанным)."""
        now = self._clock()
        with self._lock:
            told = list(self._news)
            self._news.clear()
            for board, outage in list(self._boards.items()):
                text = self._due(outage, now, f"{board} не ищет", f"{board} всё ещё не ищет",
                                 "Остальные биржи ищут.")
                if text:
                    told.append(text)
                    self._boards[board] = replace(outage, told=now)
            for (board, lane), outage in list(self._lanes.items()):
                if board in self._boards:
                    continue                # лежит вся биржа — о ней уже сказано
                text = self._due(outage, now, f"{board} · {lane} не ищется",
                                 f"{board} · {lane} всё ещё не ищется",
                                 "Остальные направления ищутся.")
                if text:
                    told.append(text)
                    self._lanes[(board, lane)] = replace(outage, told=now)
            return told

    def _due(self, outage: _Outage, now: float, first: str, again: str, others: str) -> str:
        if not outage.told:
            if now - outage.since < self.first_after:
                return ""
            headline = f"🔴 {first} — с {_clock_time(outage.since)}."
        else:
            if not self.remind_minutes or now - outage.told < self.remind_minutes * 60:
                return ""
            headline = (f"🔴 {again} — {_duration(now - outage.since)} "
                        f"(с {_clock_time(outage.since)}).")
        lines = [headline]
        if outage.reason:
            lines.append(f"Причина: {outage.reason}")
        lines.append(others + (f" Напомню через {int(self.remind_minutes)} мин, если не "
                               "наладится." if self.remind_minutes else ""))
        return "\n".join(lines)

    # ---------------------------------------------------------------- для окна

    def snapshot(self) -> dict:
        """{"boards": {биржа: {"since", "reason"}}, "lanes": {биржа: {направление: {…}}}}."""
        with self._lock:
            boards = {board: {"since": outage.since, "reason": outage.reason}
                      for board, outage in self._boards.items()}
            lanes: dict[str, dict] = {}
            for (board, lane), outage in self._lanes.items():
                lanes.setdefault(board, {})[lane] = {"since": outage.since,
                                                     "reason": outage.reason}
            return copy.deepcopy({"boards": boards, "lanes": lanes})


def _duration(seconds: float) -> str:
    minutes = max(1, int(seconds // 60))
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f"{minutes} мин"
    return f"{hours} ч {minutes} мин" if minutes else f"{hours} ч"


def _clock_time(moment: float) -> str:
    return time.strftime("%H:%M", time.localtime(moment))

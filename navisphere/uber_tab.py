"""Запросы всех направлений Uber из вкладки сайта — и ответы по мере готовности.

Все направления уходят одним заходом во вкладку, по несколько запросов сразу: по очереди восемь
направлений шли 8 секунд и держали весь цикл. Но и «все сразу» ждало самое медленное: 17.12 одно
зависшее направление держало остальные по 6–30 секунд. Теперь вкладка отдаёт ответы по одному, а
отставшее направление не ждём дольше `SILENCE_SECONDS`: спросим его в следующий раз — через секунду.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, Iterable, Mapping, Sequence

from .errors import FetchError, SessionExpired
from .uber import CSRF_MARK, FETCH_TIMEOUT_MS, LOCALE, SlowLane, _answer

LOG = logging.getLogger(__name__)

PARALLEL_REQUESTS = 4
# Остальные ответили, а эти направления молчат дольше — дальше не ждём.
SILENCE_SECONDS = 4.0
MAX_WAIT_SECONDS = FETCH_TIMEOUT_MS / 1000
# Первого ответа ждём, сколько ждёт сам запрос, и чуть-чуть сверху.
FIRST_WAIT_MS = FETCH_TIMEOUT_MS + 2_000

# Запросы уходят сразу, а во вкладке остаётся объект: `take` отдаёт всё, что пришло с прошлого
# раза (пусто — за waitMs ничего нового), `stop` отменяет то, чего ждать не стали.
FETCH_STREAM_JS = """([requests, csrf, timeoutMs, width]) => {
  const ready = [], stops = new Set();
  let wake = null, next = 0;
  const ask = async (index) => {
    const [url, body] = requests[index];
    const stop = new AbortController();
    const timer = setTimeout(() => stop.abort(), timeoutMs);
    stops.add(stop);
    let answer;
    try {
      const response = await fetch(url, {
        method: 'POST', credentials: 'include', signal: stop.signal,
        headers: {'content-type': 'application/json', 'x-csrf-token': csrf},
        body: JSON.stringify(body),
      });
      answer = [index, response.status, await response.text()];
    } catch (error) {
      answer = [index, 0, String(error && error.name || error)];
    }
    clearTimeout(timer);
    stops.delete(stop);
    ready.push(answer);
    if (wake) wake();
  };
  const worker = async () => { while (next < requests.length) await ask(next++); };
  for (let count = Math.min(width, requests.length); count > 0; count--) worker();
  return {
    take: (waitMs) => new Promise((done) => {
      const give = () => { clearTimeout(timer); wake = null; done(ready.splice(0)); };
      const timer = setTimeout(give, waitMs);
      wake = give;
      if (ready.length) give();
    }),
    stop: () => { next = requests.length; stops.forEach((stop) => stop.abort()); },
  };
}"""
TAKE_JS = "(box, waitMs) => box.take(waitMs)"
STOP_JS = "(box) => box.stop()"


class Patience:
    """Сколько ждать отставшее направление.

    Не дождались — в следующий раз ждём вдвое дольше: иначе направление, которое всегда отвечает
    медленно, не прочиталось бы никогда. Ответило вовремя — снова как обычно.
    """

    def __init__(self) -> None:
        self._waits: dict[str, float] = {}

    def of(self, names: Iterable[str]) -> float:
        return max((self._waits.get(name, SILENCE_SECONDS) for name in names),
                   default=SILENCE_SECONDS)

    def late(self, name: str) -> None:
        self._waits[name] = min(self.of([name]) * 2, MAX_WAIT_SECONDS)

    def came(self, name: str, silence: float) -> None:
        wait = min(silence * 1.5, MAX_WAIT_SECONDS)
        if wait > SILENCE_SECONDS:
            self._waits[name] = wait
        else:
            self._waits.pop(name, None)

    def clear(self) -> None:
        self._waits.clear()


PATIENCE = Patience()


def page_post_many(page, api_url: str, method: str, bodies: Sequence[Mapping[str, Any]], *,
                   names: Sequence[str] = (),
                   on_answer: Callable[[int, Any, bool], None] | None = None) -> list:
    """Несколько запросов к API из вкладки разом. Каждый ответ — данные или ошибка.

    :param names: имена направлений — чтобы помнить, какое из них отвечает медленно.
    :param on_answer: (номер, ответ, есть ли ещё кого ждать) — как только ответ пришёл.
    """
    if "uber.com/freight" not in (getattr(page, "url", "") or ""):
        raise SessionExpired("Uber: вкладка на странице входа — войдите в Uber Freight")
    url = api_url.rstrip("/") + "/" + method + LOCALE
    waiting = dict(enumerate(list(names) or [""] * len(bodies)))
    answers: list = [None] * len(bodies)
    for part in _portions(page, method, [[url, dict(body)] for body in bodies], waiting):
        for place, (index, status, text) in enumerate(part):
            try:
                answers[index] = _answer(method, status, text)
            except Exception as exc:  # noqa: BLE001 — разберёт вызывающий
                answers[index] = exc
            if on_answer is not None:
                on_answer(index, answers[index], bool(waiting) or place < len(part) - 1)
    for index, name in waiting.items():
        answers[index] = SlowLane(f"Uber {method}: отвечает дольше остальных — спрошу в следующий раз")
        PATIENCE.late(name)
    return answers


def _portions(page, method: str, requests: list, waiting: dict[int, str]):
    """Ответы порциями, по мере готовности. Вычёркивает ответивших из `waiting`; кто в нём остался —
    отстал."""
    box = None
    try:
        box = _in_tab(method, page.evaluate_handle, FETCH_STREAM_JS,
                      [requests, CSRF_MARK, FETCH_TIMEOUT_MS, PARALLEL_REQUESTS])
        last = None
        while waiting:
            wait_ms = FIRST_WAIT_MS if last is None else int(PATIENCE.of(waiting.values()) * 1000)
            part = _in_tab(method, box.evaluate, TAKE_JS, wait_ms)
            if not part:
                _in_tab(method, box.evaluate, STOP_JS)
                return
            now = time.monotonic()
            for index, _status, _text in part:
                PATIENCE.came(waiting.pop(index), now - last if last is not None else 0.0)
            last = now
            yield part
    finally:
        if box is not None:
            try:
                box.dispose()
            except Exception as exc:  # noqa: BLE001 — вкладка ушла, и объект вместе с ней
                LOG.debug("Uber: объект во вкладке не убран: %s", type(exc).__name__)


def _in_tab(method: str, call, *args):
    """Обращение ко вкладке; её сбой — понятная ошибка."""
    try:
        return call(*args)
    except Exception as exc:  # noqa: BLE001 — вкладка ушла на вход или закрылась
        raise FetchError(f"Uber {method}: запрос из вкладки не прошёл: "
                         f"{str(exc).splitlines()[0][:150]}") from exc

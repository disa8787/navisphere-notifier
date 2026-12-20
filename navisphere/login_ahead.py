"""Свежий вход бирж — заранее и в фоне.

Вход Echo живёт пять минут. Раньше его меняли, когда он кончился: главный поток перезагружал
вкладку Echo и ждал её секунд десять — всё это время не читался и Uber (замер 17.12: 43 раза за
четыре часа). Теперь вкладка идёт за новым входом за `LEAD_SECONDS` до конца старого, и никто её не
ждёт: биржа читается со старым входом, остальные — как обычно, а запросы страницы ловятся сами,
пока главный поток занят другими вкладками.

Не вышло — не беда: вход обновится, как раньше, когда кончится (`headers.headers_for_site`).
Всё здесь — в главном потоке: вкладки Playwright принадлежат ему.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from .headers import (RENEWALS, Overheard, forget_headers, keep_login, login_left, login_parts,
                      tab_to_renew)

LOG = logging.getLogger(__name__)

# За столько до конца входа идём за новым. Сайты Auth0 (Echo) сами выдают новый, только когда
# старому осталось меньше минуты, — раньше перезагрузка вернула бы тот же самый.
LEAD_SECONDS = 45.0
# Столько ждём запросов страницы: Echo после перезагрузки ходит на серверы секунд через десять.
WAIT_SECONDS = 15.0
# Между попытками — не меньше, и не больше стольких подряд: часы на компьютере могут врать, и
# каждый новый вход выглядел бы кончившимся.
GAP_SECONDS = 20.0
GIVE_UP_AFTER = 3

# Просит страницу сходить на сервер и сразу возвращается: ждать перезагрузки некому.
NUDGE_JS = """(selector) => {
  try {
    const button = selector && document.querySelector(selector);
    if (button && !button.disabled) { button.click(); return; }
  } catch (error) { /* не CSS-селектор — просто перезагрузим */ }
  setTimeout(() => location.reload(), 0);
}"""


@dataclass(frozen=True)
class _Tries:
    """Сколько раз подряд вкладка ходила за входом и когда в последний раз."""

    count: int = 0
    at: float = 0.0


_TRIES: dict[str, _Tries] = {}


def forget() -> None:
    """Забывает всё: снятые входы, начатые обновления и счёт попыток."""
    forget_headers()
    _TRIES.clear()


def renewing(slug: str) -> bool:
    """Вкладка биржи сейчас идёт за свежим входом — трогать её не надо."""
    return slug in RENEWALS


def renew_ahead(context, sources) -> None:
    """Один шаг на каждую биржу: начать обновление входа, забрать готовое или бросить зависшее.

    Вызывается каждый цикл и ничего не ждёт.
    """
    for source in sources:
        try:
            _step(context, source)
        except Exception as exc:  # noqa: BLE001 — вкладка закрылась: вход обновится, когда кончится
            _drop(_slug(source))
            LOG.debug("%s: вход заранее не обновился: %s", source.name or source.slug,
                      type(exc).__name__)


def _step(context, source) -> None:
    slug = _slug(source)
    going = RENEWALS.get(slug)
    if going is not None:
        _carry_on(source, going)
        return
    left = login_left(source)
    if left is None:
        return
    if left > LEAD_SECONDS:
        _TRIES.pop(slug, None)
        return
    tries = _TRIES.get(slug, _Tries())
    if tries.count >= GIVE_UP_AFTER or time.time() - tries.at < GAP_SECONDS:
        return
    page = tab_to_renew(context, source)
    if page is None:
        return
    _TRIES[slug] = _Tries(count=tries.count + 1, at=time.time())
    RENEWALS[slug] = Overheard(page, login_parts(source))
    # Кнопка обновления могла отдать тот же вход — второй раз перезагружаем страницу.
    page.evaluate(NUDGE_JS, "" if tries.count else source.graphql.refresh_button)


def _carry_on(source, going: Overheard) -> None:
    name, took = source.name or source.slug, time.time() - going.started
    if going.complete:
        _drop(_slug(source))
        keep_login(source, going.found)
        LOG.info("%s: вход обновлён заранее за %.1f с — чтение не прерывалось", name, took)
    elif took > WAIT_SECONDS:
        _drop(_slug(source))
        LOG.info("%s: страница не сходила на сервер за %.0f с — вход пока прежний", name, took)


def _drop(slug: str) -> None:
    going = RENEWALS.pop(slug, None)
    if going is not None:
        going.stop()


def _slug(source) -> str:
    return source.slug or source.url_match

"""Заявки на новые маршруты — внутри цикла опроса.

Города находятся через OpenStreetMap, поэтому маршрут встаёт на CH, Uber и
Emerge сразу, даже если Arrive сейчас не в сети. Справочник самого Arrive (его
ключи городов) берётся только из уже снятого входа — ради городов бот вкладок
не открывает. Не было входа — часть для Arrive тихо ждёт и доделывается, как
только Arrive прочитается.
"""

from __future__ import annotations

import logging

from .graphql import GraphQL
from .headers import cached_headers
from .routes import apply_requests, has_fresh, pending
from .search_config import MODE_GRAPHQL, Sites
from .telegram import escape

LOG = logging.getLogger(__name__)


def with_new_routes(config, context, sources, notifier):
    """Выполняет заявки. Возвращает (источники, имена только что добавленных маршрутов)."""
    queue = config.search_config_path.with_name("routes.json")
    if not pending(queue):
        return sources, set()

    client = _arrive_client(sources)
    if client is None and not has_fresh(queue):
        return sources, set()          # ждёт только Arrive, а его ещё нет — молчим

    try:
        done = apply_requests(config.search_config_path, queue, client=client)
    except Exception as exc:  # noqa: BLE001 — заявка не должна рушить опрос
        LOG.error("Заявки на направления не выполнились: %s", exc)
        return sources, set()

    for item in done:
        if not item.get("quiet"):
            tell_about_route(notifier, item)
    _sum_up_quiet(notifier, [item for item in done if item.get("quiet")])
    fresh = {item["name"] for item in done if item.get("added") and item.get("name")}
    if not fresh:
        return sources, set()
    return tuple(Sites.load(config.search_config_path).sources), fresh


def _arrive_client(sources):
    """Справочник Arrive, если вход в него уже снят. Иначе None."""
    finder = next((source for source in sources
                   if source.mode == MODE_GRAPHQL and source.graphql.kind == "arrive"
                   and source.graphql.url and source.enabled), None)
    if finder is None:
        return None
    headers = cached_headers(finder)
    return GraphQL(url=finder.graphql.url, headers=headers) if headers else None


def _sum_up_quiet(notifier, items: list) -> None:
    """Тихие заявки (перевод биржи на общие маршруты) — одним сообщением на всех."""
    added = [item for item in items if item.get("added") and item.get("name")]
    broken = [item for item in items if item.get("error")]
    if not added and not broken:
        return
    lines = []
    if added:
        boards = sorted({board for item in added for board in item["added"]})
        lines.append(escape(f"🔎 {', '.join(boards)}: теперь ищу по общим маршрутам ("
                            f"{len(added)}): " + "; ".join(item["name"] for item in added)
                            + "."))
    for item in broken:
        lines.append(escape(f"Не встал «{item.get('origin')} → {item.get('destination')}»: "
                            f"{item['error']}"))
    try:
        notifier.send("\n".join(lines))
    except Exception as exc:  # noqa: BLE001 — не сказали, и ладно
        LOG.debug("Сводка по маршрутам не ушла: %s", exc)


def tell_about_route(notifier, item: dict) -> None:
    """Пишет в чат, что получилось с заявкой."""
    name = item.get("name") or f"{item.get('origin')} → {item.get('destination')}"
    if item.get("resumed") and not item.get("error"):
        text = (f"▶️ «{name}» снова ищу: " + ", ".join(item["added"]) + ". Пришлю лучшее "
                "из того, что сейчас в выдаче, дальше — только новые.")
    elif item.get("error"):
        text = f"Направление «{name}» не добавил: {item['error']}"
    elif item.get("finishing"):
        if not item.get("added"):
            return
        text = f"«{name}» теперь ищу и на: " + ", ".join(item["added"]) + "."
    elif item.get("added"):
        text = f"🔎 Ищу «{name}» на биржах: " + ", ".join(item["added"]) + "."
        if item.get("later"):
            text += ("\n" + ", ".join(item["later"]) + " — добавлю, когда вернётся "
                     "(сейчас там нет входа).")
        if item.get("skipped"):
            text += "\nНе умеют искать по городам: " + ", ".join(item["skipped"]) + "."
        if item.get("missing"):
            text += "\nНе встал на " + "; ".join(item["missing"]) + "."
    elif item.get("later"):
        text = (f"«{name}»: " + ", ".join(item["later"]) + " — добавлю, когда вернётся "
                "(сейчас там нет входа).")
    else:
        text = f"Направление «{name}» уже было в списке."
    try:
        notifier.send(escape(text))
    except Exception as exc:  # noqa: BLE001 — не сказали, и ладно
        LOG.debug("Про направление не написали: %s", exc)

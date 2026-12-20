"""Статистика для «Грузов» в меню: по каждой бирже и по каждому направлению поиска.

Складывает три источника, ничего не спрашивая у бирж:
* search.json — какие биржи и направления заданы (и какие на паузе);
* status.json — сколько грузов на каждой бирже и на каждом её направлении сейчас
  (`lane_stats`), как часто она читается, не упала ли;
* лента присланных — сколько грузов ушло в Telegram сегодня и когда последний.

Чистая функция: время «начала сегодня» приходит снаружи, сеть не нужна.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from .route_ops import Board


def overview(config: Mapping[str, Any], status: Mapping[str, Any], feed: Iterable[Mapping],
             *, today_start: float) -> dict:
    """{"boards": [...], "routes": [...], "loads": на всех биржах, "sent_today": всего}."""
    today = [item for item in feed if _number(item.get("at")) >= today_start]
    down = status.get("down") or {}
    boards = [_board(source, status, today, down) for source in config.get("sources") or []
              if source.get("enabled", True) and source.get("slug")]
    loads = [board["loads"] for board in boards if board["loads"] is not None]
    return {"boards": boards, "routes": _routes(boards, today),
            "loads": sum(loads), "sent_today": len(today), "down": _down_list(down)}


def _down_list(down: Mapping[str, Any]) -> list[dict]:
    """Всё, что сейчас не ищет, — для красной плашки: биржи, потом направления."""
    items = [{"title": str(board), "since": info.get("since"), "reason": info.get("reason") or ""}
             for board, info in (down.get("boards") or {}).items()]
    for board, lanes in (down.get("lanes") or {}).items():
        items.extend({"title": f"{board} · {lane}", "since": info.get("since"),
                      "reason": info.get("reason") or ""} for lane, info in lanes.items())
    return items


def _lane_down(lanes_down: Mapping[str, Any], lane: str) -> dict | None:
    """Не ищется ли направление — целиком или каким-то типом трейлера («… · Reefer»)."""
    exact = lanes_down.get(lane)
    if exact:
        return {"since": exact.get("since"), "reason": exact.get("reason") or ""}
    parts = [(key.split(" · ", 1)[1], info) for key, info in lanes_down.items()
             if key.startswith(lane + " · ")]
    if not parts:
        return None
    # Не ищется только часть типов трейлера: остальные ищутся, грузы направления видны.
    return {"since": min(_number(info.get("since")) for _kind, info in parts),
            "reason": "; ".join(f"{kind}: {info.get('reason') or ''}" for kind, info in parts),
            "types": [kind for kind, _info in parts]}


def _board(source: Mapping[str, Any], status: Mapping[str, Any], today: list,
           down: Mapping[str, Any]) -> dict:
    slug = str(source.get("slug") or "")
    name = str(source.get("name") or slug)
    board_down = (down.get("boards") or {}).get(name)
    lanes_down = (down.get("lanes") or {}).get(name) or {}
    read = ((status.get("lanes") or {}).get(name) or {})
    counted = read.get("lanes") or {}
    sent = [item for item in today if item.get("slug") == slug or item.get("board") == name]
    lanes = []
    for lane in source.get("lanes") or []:
        lane_name = str(lane.get("name") or "").strip()
        if not lane_name:
            continue
        found = counted.get(lane_name)
        lanes.append({"name": lane_name,
                      # Биржа прочиталась, а грузов на направлении нет — это ноль; не
                      # читалась вовсе — числа нет.
                      "loads": int(found["loads"]) if found else (0 if read else None),
                      "best_rpm": float(found["best_rpm"]) if found else 0.0,
                      "paused": bool(lane.get("paused")),
                      "down": _lane_down(lanes_down, lane_name)})
    on_board = (status.get("by_source") or {}).get(name)
    return {"name": name, "slug": slug, "short": Board(slug=slug, name=name).short,
            "loads": int(on_board) if on_board is not None else None,
            "per_min": int(((status.get("reads") or {}).get(name) or {}).get("per_min") or 0),
            "failed": name in (status.get("failed") or []),
            "reason": str((status.get("reasons") or {}).get(name) or ""),
            "sent_today": len(sent), "last_sent": _latest(sent), "lanes": lanes,
            "down": ({"since": board_down.get("since"), "reason": board_down.get("reason") or ""}
                     if board_down else None)}


def _routes(boards: list[dict], today: list) -> list[dict]:
    """Направление — одно имя на нескольких биржах: числа складываются."""
    found: dict[str, dict] = {}
    for board in boards:
        for lane in board["lanes"]:
            route = found.setdefault(lane["name"], {"name": lane["name"], "loads": None,
                                                    "best_rpm": 0.0, "paused": True,
                                                    "boards": [], "down": []})
            if (board["down"] or lane["down"]) and not lane["paused"]:
                route["down"].append(board["short"])
            if lane["loads"] is not None:
                route["loads"] = (route["loads"] or 0) + lane["loads"]
            route["best_rpm"] = max(route["best_rpm"], lane["best_rpm"])
            route["paused"] = route["paused"] and lane["paused"]
            route["boards"].append({"short": board["short"], "loads": lane["loads"]})
    routes = []
    for route in found.values():
        sent = [item for item in today if item.get("lane") == route["name"]]
        routes.append({**route, "sent_today": len(sent), "last_sent": _latest(sent)})
    return routes


def _latest(items: list) -> float | None:
    return max((_number(item.get("at")) for item in items), default=None)


def _number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0

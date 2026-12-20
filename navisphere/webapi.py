"""Что отвечает бот на запросы своего меню.

Чистая логика без сети: так её видно в тестах целиком. Сам сервер — в
`webserver.py`, он только разбирает запрос и зовёт сюда.
"""

from __future__ import annotations

import functools
import hmac
import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from . import (board_stats, bot_control, env_settings, gchat, history, journal, loads_feed,
               notify_settings, places, route_ops, settings)
from .echo import proven_interval
from .errors import ConfigError
from .gchat_extension import FOLDER as EXTENSION_FOLDER
from .gchat_keeper import STATE_NAME, read_state
from .lane_editor import add_lane, remove_lane, set_source_enabled, set_source_options
from .pause import describe as pause_note, is_paused, parse_hours, pause, resume
from .routes import add_request, pending
from .status import load_status
from .telegram_auth import verify_init_data

LOG = logging.getLogger(__name__)
# Сколько последних строк ленты смотреть, считая «прислано сегодня» (за день столько не бывает).
STATS_FEED_LIMIT = 5_000
# Сколько последних грузов считать «новыми» у раздела «Грузы» (больше — «99+»).
FEED_AT_LIMIT = 100


def _midnight() -> float:
    """Начало сегодняшнего дня по часам компьютера."""
    today = time.localtime()
    return time.mktime((today.tm_year, today.tm_mon, today.tm_mday, 0, 0, 0, 0, 0, -1))


@functools.lru_cache(maxsize=1)
def _state_shapes() -> dict:
    """Границы штатов для карты (GeoJSON) — разбираются один раз."""
    from .us_states_shapes import GEOJSON  # noqa: PLC0415 — 60 КБ нужны только карте

    return json.loads(GEOJSON)


def _place_body(place: places.Place) -> dict:
    """Город для карты: имя и точка."""
    return {"city": place.city, "state": place.state, "title": place.title,
            "lat": place.latitude, "lng": place.longitude}


@dataclass(frozen=True)
class Answer:
    """Ответ меню: код и тело, которое уйдёт как JSON."""

    status: int
    body: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Api:
    """Обработчик запросов меню."""

    search_path: Path
    status_path: Path
    key: str
    routes_path: Path = Path("routes.json")
    # Для входа по подписи Telegram: им проверяется, что меню открыл владелец бота.
    bot_token: str = field(default="", repr=False)
    chat_id: str = ""
    # Окно настроек на этом компьютере: подключения (.env) и управление ботом. Сервер бота,
    # который через туннель виден из интернета, этого не умеет — менять токен оттуда нельзя.
    admin: bool = False
    # Чем управлять кнопками «Бот»: по умолчанию фоновый бот (`bot_control`), в программе
    # со встроенным браузером — её движок (`app.engine_control`).
    bot: Any = field(default=None, repr=False, compare=False)

    _feed: loads_feed.Snapshot = field(default_factory=lambda: loads_feed.Snapshot(STATS_FEED_LIMIT),
                                       init=False, repr=False, compare=False)

    def handle(self, method: str, path: str, *, key: str = "",
               body: Mapping[str, Any] | None = None, init_data: str = "") -> Answer:
        """Разбирает запрос меню и делает, что просят."""
        if not self._allowed(key, init_data):
            return Answer(403, {"error": "Нет доступа: откройте меню кнопкой в чате бота"})

        route = (method.upper(), path.rstrip("/") or "/")
        data = dict(body or {})
        try:
            if route[1].startswith("/api/admin"):
                if not self.admin:
                    return Answer(404, {"error": "Неизвестный запрос"})
                return self._admin(route, data)
            if route == ("GET", "/api/state"):
                return Answer(200, self._state())
            if route == ("POST", "/api/route"):
                return self._add_route(data)
            if route == ("POST", "/api/places"):
                return self._places(data)
            if route == ("POST", "/api/lane"):
                return self._add_lane(data)
            if route == ("POST", "/api/lane/remove"):
                return self._remove_lane(data)
            if route == ("POST", "/api/source"):
                return self._switch_source(data)
            if route == ("POST", "/api/pause"):
                return self._pause(data)
            if route == ("GET", "/api/settings"):
                return Answer(200, self._settings())
            if route == ("POST", "/api/settings/rules"):
                return Answer(200, {"rules": settings.update_rules(self.search_path, data)})
            if route == ("POST", "/api/settings/quiet"):
                return Answer(200, {"quiet": settings.update_quiet(self.search_path, data)})
            if route == ("POST", "/api/settings/radius"):
                changed = settings.set_radius(self.search_path, str(data.get("route") or ""),
                                              origin=data.get("origin"),
                                              destination=data.get("destination"))
                return Answer(200, {"changed": changed})
            if route == ("POST", "/api/history/restore"):
                entry = history.restore(self.search_path, str(data.get("id") or ""))
                return Answer(200, {"restored": entry, **self._settings()})
            if route == ("POST", "/api/resume"):
                resume(self.pause_path)
                return Answer(200, self._pause_state())
            if route == ("GET", "/api/routes"):
                return Answer(200, self._routes())
            if route == ("GET", "/api/states"):
                return Answer(200, {"shapes": _state_shapes()})
            if route[0] == "POST" and route[1].startswith("/api/route/"):
                return self._change_route(route[1].rsplit("/", 1)[-1], data)
            if route == ("GET", "/api/loads"):
                return Answer(200, {"loads": self._recent()})
            if route == ("POST", "/api/loads"):
                return Answer(200, self._loads_of(data))
            if route == ("GET", "/api/stats"):
                return Answer(200, self._stats())
            if route == ("POST", "/api/board"):
                return self._change_board(data)
            if route == ("GET", "/api/gchat"):
                return Answer(200, self._gchat())
            if route == ("POST", "/api/gchat"):
                gchat.update(self.search_path, data)
                return Answer(200, self._gchat())
            if route == ("GET", "/api/notify"):
                return Answer(200, self._notify())
            if route == ("POST", "/api/notify"):
                notify_settings.update(self.search_path, data.get("changes") or {},
                                       may_edit_chats=self.admin)
                return Answer(200, self._notify())
            if route == ("GET", "/api/log"):
                return Answer(200, self._log())
        except ConfigError as exc:
            return Answer(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001 — меню не должно ронять бота
            LOG.exception("Меню: %s", exc)
            return Answer(500, {"error": str(exc)})

        return Answer(404, {"error": "Неизвестный запрос"})

    @property
    def _feed_path(self) -> Path:
        return Path(self.status_path).with_name(loads_feed.FEED_NAME)

    def _routes(self) -> dict:
        """Маршруты для окна — и сколько грузов по каждому прислано (всего и сегодня)."""
        overview = route_ops.overview(self.search_path, self.routes_path)
        counts = loads_feed.lane_counts(self._feed.get(self._feed_path),
                                        since=_midnight())
        return {**overview, "counts": counts}

    def _recent(self, lane: str = "") -> list[dict]:
        entries = self._feed.get(self._feed_path)
        if lane:
            entries = [item for item in entries[:loads_feed.KEEP_LINES] if item.get("lane") == lane]
        return [item.copy() for item in entries[:200]]

    def _loads_of(self, data: Mapping[str, Any]) -> dict:
        """Грузы одного маршрута ({lane}); без маршрута — вся лента."""
        lane = str(data.get("lane") or "").strip()
        if not lane:
            return {"loads": self._recent(), "lane": ""}
        return {"loads": self._recent(lane), "lane": lane}

    def _stats(self) -> dict:
        """Статистика по биржам и направлениям; «сегодня» — с полуночи по часам компьютера."""
        return board_stats.overview(route_ops.read_config(self.search_path),
                                    load_status(self.status_path),
                                    self._feed.get(self._feed_path),
                                    today_start=_midnight())

    def _change_route(self, action: str, data: Mapping[str, Any]) -> Answer:
        """Правка маршрута из окна программы — те же операции, что у кнопок в Telegram."""
        name = str(data.get("name") or "")
        if action == "board":
            slug = str(data.get("slug") or "")
            if data.get("on"):
                route_ops.put_on_board(self.search_path, self.routes_path,
                                       route_ops.by_name(self.search_path, name), slug)
            else:
                route_ops.take_off_board(self.search_path, name, slug)
        elif action == "pause":
            if data.get("paused"):
                route_ops.pause(self.search_path, name)
            else:
                route_ops.resume(self.search_path, self.routes_path, name)
        elif action == "reverse":
            back, existed = route_ops.reverse(self.search_path, self.routes_path,
                                              route_ops.by_name(self.search_path, name))
            return Answer(200, {"name": back, "existed": existed,
                                **route_ops.overview(self.search_path, self.routes_path)})
        elif action == "delete":
            route_ops.delete(self.search_path, name)
        elif action == "filters":
            route_ops.set_filters(self.search_path, name, trailers=data.get("trailers"),
                                  max_weight=data.get("max_weight") or 0)
        else:
            return Answer(404, {"error": "Неизвестный запрос"})
        return Answer(200, route_ops.overview(self.search_path, self.routes_path))

    def _change_board(self, data: Mapping[str, Any]) -> Answer:
        source = set_source_options(self.search_path, slug=str(data.get("slug") or ""),
                                    enabled=data.get("enabled"),
                                    min_interval_seconds=data.get("min_interval_seconds"),
                                    autologin=data.get("autologin"))
        return Answer(200, {"enabled": bool(source.get("enabled", True)),
                            "min_interval_seconds": source.get("min_interval_seconds") or 0,
                            "autologin": bool(source.get("autologin"))})

    def _allowed(self, key: str, init_data: str) -> bool:
        """Свой: верный ключ (браузер) или подпись Telegram владельца чата (мини-приложение)."""
        if self.key and hmac.compare_digest(str(key).encode("utf-8"), self.key.encode("utf-8")):
            return True
        user = verify_init_data(init_data, self.bot_token)
        return bool(user and self.chat_id and str(user.get("id")) == str(self.chat_id))

    # ------------------------------------------------------------ состояние

    def _state(self) -> dict:
        status = load_status(self.status_path)
        counts = dict(status.get("by_source") or {})
        reads = dict(status.get("reads") or {})
        sources = []

        for source in self._sources():
            name = str(source.get("name") or source.get("slug") or "")
            sources.append({
                "slug": str(source.get("slug") or ""),
                "name": name,
                "enabled": bool(source.get("enabled", True)),
                "mode": str(source.get("mode") or "dom"),
                "last_loads": counts.get(name),
                "reads": reads.get(name),
                "min_interval_seconds": source.get("min_interval_seconds") or 0,
                "proven_interval": (proven_interval(source.get("lanes") or [])
                                    if (source.get("graphql") or {}).get("kind") == "echo" else 0),
                "autologin": bool(source.get("autologin")),
                "url": str(source.get("find_loads_url") or ""),
                "lanes": [{
                    "name": str(lane.get("name") or ""),
                    "url": str(lane.get("url") or ""),
                    "saved_search": str(lane.get("saved_search") or ""),
                } for lane in source.get("lanes") or []],
            })

        return {
            "sources": sources,
            "status": status,
            "waiting": pending(self.routes_path),
            "pause": self._pause_state(),
            "now": time.time(),
            "admin": self.admin,
            # Когда пришли последние грузы: по ним меню рисует «новые» у раздела «Грузы».
            "feed_at": [item.get("at") for item in self._feed.get(self._feed_path)[:FEED_AT_LIMIT]
                        if isinstance(item.get("at"), (int, float))],
        }

    def _notify(self) -> dict:
        """«Уведомления» для меню: настройки, строки сообщения, биржи для чатов."""
        boards = [{"slug": str(source.get("slug") or ""),
                   "name": str(source.get("name") or source.get("slug") or "")}
                  for source in self._sources() if source.get("slug")]
        settings = notify_settings.read_settings(self.search_path)
        return {"notify": settings.as_dict(), "show": [list(item) for item in notify_settings.SHOW],
                "boards": boards, "chats_editable": self.admin,
                "main_chat": self._main_chat()}

    def _main_chat(self) -> str:
        """Основной чат — только номер, без токена; в Telegram-меню не показываем."""
        if not self.admin:
            return ""
        return env_settings.read_values(self._root).get("TELEGRAM_CHAT_ID", "")

    def _log(self) -> dict:
        """Журнал бота. Меню в окне программы — другой процесс: там журнал читается из файла."""
        if journal.path() is not None:
            return {"problems": journal.recent(30), "tail": journal.tail(lines=200)}
        tail = journal.tail(self._root / "logs" / journal.FILE_NAME, lines=400)
        problems = [line for line in tail.splitlines()
                    if " ERROR " in line or " WARNING " in line or " CRITICAL " in line]
        return {"problems": problems[-30:], "tail": "\n".join(tail.splitlines()[-200:])}

    @property
    def pause_path(self) -> Path:
        return Path(self.status_path).with_name("pause.json")

    def _pause_state(self) -> dict:
        return {"paused": is_paused(self.pause_path), "note": pause_note(self.pause_path)}

    def _pause(self, data: Mapping[str, Any]) -> Answer:
        """Пауза уведомлений из меню: без часов — до тех пор, пока не включат обратно."""
        raw = data.get("hours")
        hours = parse_hours("" if raw in (None, "") else str(raw))
        pause(self.pause_path, hours=hours)
        return Answer(200, self._pause_state())

    def _sources(self) -> list[dict]:
        try:
            data = json.loads(Path(self.search_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigError(f"не читается {self.search_path}: {exc}") from exc
        return list(data.get("sources") or [])

    # ------------------------------------------------- окно настроек на компьютере

    @property
    def _root(self) -> Path:
        return Path(self.search_path).parent

    @property
    def _bot(self):
        return self.bot if self.bot is not None else bot_control

    def _folders(self) -> dict[str, Path]:
        return {"logs": self._root / "logs", "extension": self._root / EXTENSION_FOLDER,
                "folder": self._root}

    def _admin_state(self) -> dict:
        return {"settings": env_settings.view(self._root),
                "bot": self._bot.status(self._root, self.status_path),
                "folders": {name: str(path) for name, path in self._folders().items()}}

    def _admin(self, route: tuple[str, str], data: Mapping[str, Any]) -> Answer:
        method, path = route
        if (method, path) == ("GET", "/api/admin"):
            return Answer(200, self._admin_state())
        if (method, path) == ("POST", "/api/admin/settings"):
            changed = env_settings.update(self._root, data.get("changes") or {})
            return Answer(200, {"changed": changed, **self._admin_state()})
        if (method, path) == ("POST", "/api/admin/telegram/check"):
            return Answer(200, env_settings.check_telegram(
                self._root, token=str(data.get("token") or ""),
                chat_id=str(data.get("chat_id") or "")))
        if method == "POST" and path.startswith("/api/admin/bot/"):
            action = path.rsplit("/", 1)[-1]
            handlers = {"start": self._bot.start, "stop": self._bot.stop,
                        "restart": self._bot.restart}
            if action not in handlers:
                return Answer(404, {"error": "Неизвестный запрос"})
            handlers[action](self._root)
            return Answer(200, self._admin_state())
        if (method, path) == ("POST", "/api/admin/notify/test"):
            chat_id = str(data.get("id") or "").strip()
            chat = next((item for item in notify_settings.read_settings(self.search_path).chats
                         if item.id == chat_id), None)
            if chat is None:
                raise ConfigError("такого чата нет в списке")
            token = env_settings.read_values(self._root).get("TELEGRAM_BOT_TOKEN", "")
            boards = {item["slug"]: item["name"] for item in self._notify()["boards"]}
            return Answer(200, notify_settings.send_test(token, chat, boards=boards))
        if (method, path) == ("POST", "/api/admin/open"):
            target = self._folders().get(str(data.get("what") or ""))
            if target is None:
                raise ConfigError("такую папку открыть нельзя")
            bot_control.open_folder(target)
            return Answer(200, {"opened": str(target)})
        return Answer(404, {"error": "Неизвестный запрос"})

    def _gchat(self) -> dict:
        """G-chat для вкладки меню: общий чат, свои чаты бирж, кнопки и автоотправка."""
        boards = [{"slug": str(source.get("slug") or ""),
                   "name": str(source.get("name") or source.get("slug") or "")}
                  for source in self._sources() if source.get("slug")]
        channels = [{"id": channel, "name": gchat.CHANNEL_NAMES[channel],
                     "board": "ch" if channel.startswith("ch_") else channel}
                    for channel in gchat.CHANNELS]
        return {"gchat": gchat.read_settings(self.search_path).as_dict(), "boards": boards,
                "channels": channels, "placeholders": list(gchat.PLACEHOLDERS),
                "brokers": gchat.brokers(self.search_path),
                # Что видит расширение в браузере: на связи ли, какие чаты открыты.
                "extension": read_state(Path(self.search_path).with_name(STATE_NAME))}

    # --------------------------------------------------------------- правки

    def _settings(self) -> dict:
        return {**settings.read(self.search_path),
                "history": history.entries(self.search_path)}

    def _add_lane(self, data: Mapping[str, Any]) -> Answer:
        history.snapshot(self.search_path, "Добавлено направление по ссылке")
        added = add_lane(
            self.search_path,
            url=str(data.get("url") or "").strip(),
            slug=str(data.get("slug") or "").strip(),
            saved_search=str(data.get("saved_search") or "").strip(),
            name=str(data.get("name") or "").strip(),
        )
        return Answer(200, {"added": added["lane"], "slug": added["slug"]})

    def _add_route(self, data: Mapping[str, Any]) -> Answer:
        """Направление по городам: ищет его ближайший цикл, у него есть браузер.

        С карты приходят ещё точки (`at`), радиус концов (`radius`) и биржи (`only`).
        """
        only = [str(slug) for slug in data.get("only") or []]
        known = {board.slug for board in route_ops.boards_of(route_ops.read_config(self.search_path))}
        if any(slug not in known for slug in only):
            raise ConfigError("такой биржи нет или она выключена")
        request = add_request(self.routes_path,
                              origin=str(data.get("origin") or ""),
                              destination=str(data.get("destination") or ""),
                              only=only or None, at=data.get("at") or None,
                              radius=data.get("radius") or None,
                              trailers=data.get("trailers") or None,
                              max_weight=data.get("max_weight") or 0,
                              states=data.get("states") or None)
        return Answer(200, {"queued": request, "waiting": len(pending(self.routes_path))})

    @staticmethod
    def _places(data: Mapping[str, Any]) -> Answer:
        """Карта маршрутов: город у точки ({lat, lng}) или подсказки по имени ({q})."""
        if "q" in data:
            found = places.search_places(str(data.get("q") or ""))
            return Answer(200, {"places": [_place_body(place) for place in found]})
        return Answer(200, {"place": _place_body(places.place_near(data.get("lat"),
                                                                   data.get("lng")))})

    def _remove_lane(self, data: Mapping[str, Any]) -> Answer:
        history.snapshot(self.search_path, f"Убрано направление «{data.get('name')}» "
                                           f"({data.get('slug')})")
        removed = remove_lane(self.search_path,
                              slug=str(data.get("slug") or ""),
                              name=str(data.get("name") or ""))
        if not removed:
            return Answer(404, {"error": "такого направления нет"})
        return Answer(200, {"removed": True})

    def _switch_source(self, data: Mapping[str, Any]) -> Answer:
        history.snapshot(self.search_path, f"{'Включена' if data.get('enabled') else 'Выключена'}"
                                           f" биржа {data.get('slug')}")
        set_source_enabled(self.search_path, slug=str(data.get("slug") or ""),
                           enabled=bool(data.get("enabled")))
        return Answer(200, {"enabled": bool(data.get("enabled"))})

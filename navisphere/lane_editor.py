"""Правка списка направлений в search.json.

Человек задаёт лейн так же, как он его видит: ссылкой из браузера (у бирж, где
фильтры лежат в адресе) или именем сохранённого поиска (у Arrive). Редактор
трогает только список лейнов — остальные настройки источника остаются как есть.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import parse_qs, urlsplit

from . import history
from .editing import EDITS
from .errors import ConfigError

LOG = logging.getLogger(__name__)

MAX_INTERVAL_SECONDS = 3_600

# Из каких параметров адреса складывается человеческое имя лейна.
NAME_KEYS = (
    ("originCity", "originStateProvinceCode"),
    ("pickupCity", "pickupStateProvinceCode"),
)
DESTINATION_KEYS = (
    ("destinationCity", "destinationStateProvinceCode"),
    ("dropoffCity", "dropoffStateProvinceCode"),
)


def site_of_url(path: Path, url: str) -> str:
    """Какому источнику принадлежит адрес."""
    host = urlsplit(str(url or "")).netloc.lower()
    if not host:
        raise ConfigError("это не похоже на ссылку")

    for source in _read(path).get("sources", []):
        match = str(source.get("url_match") or "").lower()
        if match and match in host:
            return str(source.get("slug") or "")
    raise ConfigError(f"не знаю такого сайта: {host}. Добавьте его в search.json")


def add_lane(path: Path, *, url: str = "", slug: str = "", saved_search: str = "",
             name: str = "") -> dict:
    """Добавляет направление. Возвращает, что получилось."""
    url = str(url or "").strip()
    saved_search = str(saved_search or "").strip()
    slug = str(slug or "").strip()

    if not url and not saved_search:
        raise ConfigError("нужна ссылка на поиск или имя сохранённого поиска")
    if url and not slug:
        slug = site_of_url(path, url)

    with EDITS:
        data = _read(path)
        source = _source_of(data, slug)
        lanes = source.setdefault("lanes", [])

        if url and any(_same_url(lane.get("url", ""), url) for lane in lanes):
            raise ConfigError("такое направление уже есть")
        if saved_search and any(str(lane.get("saved_search", "")).lower()
                                == saved_search.lower() for lane in lanes):
            raise ConfigError("такое направление уже есть")

        lane: dict[str, Any] = {"name": name.strip() or _name_from(url, saved_search)}
        if url:
            lane["url"] = url
        if saved_search:
            lane["saved_search"] = saved_search

        lanes.append(lane)
        _write(path, data)
    LOG.info("Добавлено направление «%s» у источника %s", lane["name"], slug)
    return {"slug": slug, "lane": lane}


def remove_lane(path: Path, *, slug: str, name: str) -> bool:
    """Убирает направление по имени. False — такого не было."""
    with EDITS:
        data = _read(path)
        source = _source_of(data, slug)
        lanes = source.get("lanes") or []
        kept = [lane for lane in lanes if str(lane.get("name", "")) != name]
        if len(kept) == len(lanes):
            return False

        source.update(_keep_template({**source, "lanes": kept}, lanes))
        _write(path, data)
    LOG.info("Убрано направление «%s» у источника %s", name, slug)
    return True


def _keep_template(source: dict, before: list) -> dict:
    """Новый маршрут биржи с поиском-ссылкой (CH, Uber) собирается по образцу её лейна.

    Убрали последний такой лейн — образец запоминаем, иначе поставить маршрут на эту
    биржу снова было бы не из чего.
    """
    if source.get("lane_template") or any(lane.get("url") for lane in source["lanes"]):
        return source
    sample = next((str(lane.get("url")) for lane in before if lane.get("url")), "")
    return {**source, "lane_template": sample} if sample else source


def remove_route(path: Path, name: str, slugs=None) -> list[str]:
    """Убирает маршрут с бирж (`slugs`; None — со всех). Возвращает, с каких убран."""
    wanted = None if slugs is None else {str(slug) for slug in slugs}
    with EDITS:
        data = _read(path)
        removed: list[str] = []
        sources = []
        for source in data.get("sources") or []:
            lanes = source.get("lanes") or []
            if wanted is not None and str(source.get("slug") or "") not in wanted:
                sources.append(source)
                continue
            kept = [lane for lane in lanes if str(lane.get("name", "")) != name]
            if len(kept) != len(lanes):
                removed.append(str(source.get("name") or source.get("slug") or ""))
            sources.append(_keep_template({**source, "lanes": kept}, lanes))
        if removed:
            history.snapshot(Path(path), f"Убран маршрут «{name}»: {', '.join(removed)}")
            _write(path, {**data, "sources": sources})
    if removed:
        LOG.info("Маршрут «%s» убран: %s", name, ", ".join(removed))
    return removed


def set_route_paused(path: Path, name: str, paused: bool) -> list[str]:
    """Ставит маршрут на паузу (или снимает) на всех биржах. Возвращает, где он есть.

    На паузе маршрут остаётся в списке со всеми настройками, но не ищется.
    """
    with EDITS:
        data = _read(path)
        touched: list[str] = []
        sources = []
        for source in data.get("sources") or []:
            lanes = []
            for lane in source.get("lanes") or []:
                if str(lane.get("name", "")) == name:
                    lane = {key: value for key, value in lane.items() if key != "paused"}
                    if paused:
                        lane["paused"] = True
                    touched.append(str(source.get("name") or source.get("slug") or ""))
                lanes.append(lane)
            sources.append({**source, "lanes": lanes})
        if touched:
            history.snapshot(Path(path), f"Маршрут «{name}»: "
                                         f"{'пауза' if paused else 'снова ищется'}")
            _write(path, {**data, "sources": sources})
    return touched


def set_source_enabled(path: Path, *, slug: str, enabled: bool) -> None:
    """Включает или выключает сайт целиком."""
    with EDITS:
        data = _read(path)
        _source_of(data, slug)["enabled"] = bool(enabled)
        _write(path, data)
    LOG.info("Источник %s %s", slug, "включён" if enabled else "выключен")


def set_source_options(path: Path, *, slug: str, **options: Any) -> dict:
    """Настройки биржи из окна: включена, свой интервал чтения, автовход."""
    with EDITS:
        data = _read(path)
        source = _source_of(data, slug)
        said = []
        if options.get("enabled") is not None:
            source["enabled"] = bool(options["enabled"])
            said.append("включена" if source["enabled"] else "выключена")
        if options.get("min_interval_seconds") is not None:
            seconds = _interval(options["min_interval_seconds"])
            source["min_interval_seconds"] = seconds
            said.append(f"интервал {seconds} с")
        if options.get("autologin") is not None:
            source["autologin"] = bool(options["autologin"])
            said.append("автовход " + ("вкл" if source["autologin"] else "выкл"))
        if not said:
            raise ConfigError("нечего менять")
        history.snapshot(Path(path), f"Биржа {slug}: {', '.join(said)}")
        _write(path, data)
    LOG.info("Биржа %s: %s", slug, ", ".join(said))
    return source


def _interval(value: Any) -> int:
    try:
        seconds = int(float(str(value).strip()))
    except ValueError as exc:
        raise ConfigError("интервал — число секунд") from exc
    if not 0 <= seconds <= MAX_INTERVAL_SECONDS:
        raise ConfigError(f"интервал — от 0 до {MAX_INTERVAL_SECONDS} секунд (0 — без паузы)")
    return seconds


def _read(path: Path) -> dict:
    if not Path(path).exists():
        raise ConfigError(f"не найден файл поиска {path}")
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise ConfigError(f"{path}: файл не читается ({exc})") from exc
    if not isinstance(data, dict) or not isinstance(data.get("sources"), list):
        raise ConfigError(f"{path}: ожидается объект со списком sources")
    return data


def _write(path: Path, data: Mapping[str, Any]) -> None:
    """Атомарная запись: при сбое файл останется прежним, а не обрезанным."""
    target = Path(path)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)


def _source_of(data: Mapping[str, Any], slug: str) -> dict:
    for source in data.get("sources", []):
        if str(source.get("slug") or "") == slug:
            return source
    raise ConfigError(f"нет источника «{slug}»")


def _same_url(one: str, two: str) -> bool:
    """Один ли это поиск: порядок параметров в адресе значения не имеет."""
    first, second = urlsplit(str(one or "")), urlsplit(str(two or ""))
    if not one or not two:
        return False
    if (first.netloc, first.path) != (second.netloc, second.path):
        return False
    return parse_qs(first.query) == parse_qs(second.query)


def _name_from(url: str, saved_search: str) -> str:
    """Имя направления: «Joliet, IL → Laredo, TX» или имя сохранённого поиска."""
    if not url:
        return saved_search
    params = parse_qs(urlsplit(url).query)

    def place(keys) -> str:
        for city_key, state_key in keys:
            city = (params.get(city_key) or [""])[0].strip()
            if not city:
                continue
            state = (params.get(state_key) or [""])[0].strip()
            return f"{city}, {state}" if state else city
        return ""

    origin, destination = place(NAME_KEYS), place(DESTINATION_KEYS)
    if origin and destination:
        return f"{origin} → {destination}"
    if origin:
        return f"{origin} → куда угодно"
    return destination or "Новое направление"

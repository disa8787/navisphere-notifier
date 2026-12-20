"""Дозагрузка карточки груза: то, чего нет в строке списка (например commodity).

Список выдачи не содержит commodity — оно приезжает только в карточке. Карточка
отдаётся отдельным JSON-эндпоинтом, но он требует токен, который страница
добавляет к своим запросам. Поэтому токен подслушивается у самой страницы и
переиспользуется: своего входа и своих ключей у бота нет.

Запрашиваются только НОВЫЕ грузы — те, что вот-вот уйдут в Telegram, обычно
единицы за цикл.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from .loads import Load, clean, dig

LOG = logging.getLogger(__name__)

DETAIL_TIMEOUT_MS = 15_000


class AuthCapture:
    """Помнит заголовок авторизации, подсмотренный у запросов страницы."""

    def __init__(self, host: str) -> None:
        self._host = host
        self._headers: dict[str, str] = {}
        # Вкладки живут дольше цикла: подписываемся на каждую один раз.
        self._watched: set[int] = set()

    @property
    def ready(self) -> bool:
        return bool(self._headers)

    @property
    def headers(self) -> dict[str, str]:
        return dict(self._headers)

    def watch(self, page) -> None:
        """Подписывается на запросы страницы: токен живёт недолго, берём свежий."""
        if not self._host or id(page) in self._watched:
            return
        self._watched.add(id(page))
        page.on("request", self._remember)

    def _remember(self, request) -> None:
        try:
            if self._host not in request.url:
                return
            authorization = request.headers.get("authorization")
            if authorization:
                self._headers = {
                    "authorization": authorization,
                    "accept": "application/json",
                }
        except Exception as exc:  # noqa: BLE001 — подслушивание не должно ломать опрос
            LOG.debug("Не удалось прочитать заголовки запроса: %s", exc)


def first_value(payload: Any, paths: Sequence[str]) -> str:
    """Первое непустое значение по списку путей — описание или, если его нет, имя."""
    for path in paths:
        value = clean(dig(payload, path))
        if value:
            return value
    return ""


def enrich(
    context,
    loads: Sequence[Load],
    settings,
    auth: AuthCapture,
) -> list[Load]:
    """Дополняет грузы полями из карточки. Сбой карточки не отменяет уведомление."""
    if not settings.active or not loads:
        return list(loads)

    if not auth.ready:
        LOG.warning("Токен карточек не пойман — commodity в этот раз не будет")
        return list(loads)

    enriched = []
    for load in loads:
        enriched.append(_with_detail(context, load, settings, auth))
    return enriched


def _with_detail(context, load: Load, settings, auth: AuthCapture) -> Load:
    if not load.load_id:
        return load

    url = settings.url_template.format(load_id=load.load_id)
    try:
        response = context.request.get(url, headers=auth.headers, timeout=DETAIL_TIMEOUT_MS)
    except Exception as exc:  # noqa: BLE001 — сеть карточки не критична
        LOG.debug("Карточка %s: запрос не удался (%s)", load.load_id, exc)
        return load

    if not response.ok:
        LOG.debug("Карточка %s: HTTP %s", load.load_id, response.status)
        return load

    try:
        payload = response.json()
    except Exception as exc:  # noqa: BLE001
        LOG.debug("Карточка %s: ответ не JSON (%s)", load.load_id, exc)
        return load

    values = {
        name: first_value(payload, paths)
        for name, paths in settings.field_map.items()
        if name in Load.__dataclass_fields__
    }
    filled = {name: value for name, value in values.items() if value}
    return replace(load, **filled) if filled else load


@dataclass(frozen=True)
class DetailSettings:
    """Как достать карточку груза: адрес, где искать токен, какие поля брать."""

    url_template: str = ""
    auth_host: str = ""
    field_map: Mapping[str, tuple[str, ...]] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.field_map is None:
            object.__setattr__(self, "field_map", {})

    @property
    def active(self) -> bool:
        return bool(self.url_template and self.field_map)

    @classmethod
    def parse(cls, raw: Mapping[str, Any]) -> "DetailSettings":
        field_map: dict[str, tuple[str, ...]] = {}
        for name, paths in (raw.get("field_map") or {}).items():
            if isinstance(paths, str):
                field_map[str(name)] = (paths,)
            elif isinstance(paths, (list, tuple)):
                field_map[str(name)] = tuple(str(path) for path in paths)
        return cls(
            url_template=str(raw.get("url_template") or "").strip(),
            auth_host=str(raw.get("auth_host") or "").strip(),
            field_map=field_map,
        )

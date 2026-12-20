"""Описание поиска Find Loads: лейны, режим получения данных, карта полей.

Всё, что зависит от реальной вёрстки/эндпоинта портала, живёт в JSON-файле
(``search.json``), а не в коде: после `probe` его правят руками, не трогая логику.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import logging

from .details import DetailSettings
from .errors import ConfigError
from .state_areas import lane_states

LOG = logging.getLogger(__name__)

MODE_DOM = "dom"
MODE_API = "api"
# Сайт отдаёт выдачу одним запросом GraphQL — ни разметки, ни кликов.
MODE_GRAPHQL = "graphql"
VALID_MODES = (MODE_DOM, MODE_API, MODE_GRAPHQL)

# Метка-заглушка в шаблоне search.json. Пока она на месте — конфиг не заполнен.
PLACEHOLDER = "FILL_ME"


@dataclass(frozen=True)
class Lane:
    """Один лейн поиска: человекочитаемое имя + фильтры.

    У сайтов без фильтров в адресе (Emerge, Arrive) лейн настраивается шагами
    `setup`: они выполняются один раз, когда бот сам открыл вкладку.
    """

    name: str
    url: str = ""
    filters: Mapping[str, Any] = field(default_factory=dict)
    setup: tuple[Mapping[str, Any], ...] = ()
    # Что должно быть видно на вкладке, если она уже на этом направлении:
    # {"origin": "...", "destination": "..."} — проверяется по отдельности,
    # иначе «Dallas» в пункте назначения сойдёт за «Dallas» в пункте отправления.
    expect: Mapping[str, str] = field(default_factory=dict)
    # Свой радиус для концов именно этого лейна:
    # {"origin": 125, "destination": 0} — 0 выключает отбор на этом конце,
    # отсутствующий конец берёт общий радиус источника.
    max_miles: Mapping[str, int] = field(default_factory=dict)
    # Имя сохранённого поиска на самом сайте: у Arrive фильтры живут там.
    saved_search: str = ""
    # Готовый фильтр биржи: так задаётся направление, собранное по городам.
    lane_filter: Mapping[str, Any] = field(default_factory=dict)
    # Концы, заданные штатами: {"destination": ("IN", "OH")} — грузы из других штатов
    # на этом конце бот отсеивает сам (биржи, ищущие кругом, их присылают).
    states: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @classmethod
    def parse(cls, raw: Mapping[str, Any], index: int) -> "Lane":
        if not isinstance(raw, Mapping):
            raise ConfigError(f"lanes[{index}] должен быть объектом")
        name = str(raw.get("name") or "").strip()
        if not name:
            raise ConfigError(f"lanes[{index}].name обязателен")
        filters = raw.get("filters") or {}
        if not isinstance(filters, Mapping):
            raise ConfigError(f"lanes[{index}].filters должен быть объектом")
        steps = raw.get("setup") or []
        if not isinstance(steps, list):
            raise ConfigError(f"lanes[{index}].setup должен быть списком шагов")
        limits = raw.get("max_miles") or {}
        if not isinstance(limits, Mapping):
            raise ConfigError(f"lanes[{index}].max_miles должен быть объектом")
        return cls(name=name, url=str(raw.get("url") or "").strip(), filters=dict(filters),
                   setup=tuple(dict(step) for step in steps if isinstance(step, Mapping)),
                   expect=dict(raw.get("expect") or {}),
                   max_miles={str(end): int(value) for end, value in limits.items()},
                   saved_search=str(raw.get("saved_search") or "").strip(),
                   lane_filter=dict(raw.get("filter") or {}),
                   states=lane_states(raw))


@dataclass(frozen=True)
class ApiSettings:
    url: str = ""
    method: str = "POST"
    headers: Mapping[str, str] = field(default_factory=dict)
    body: Mapping[str, Any] = field(default_factory=dict)
    records_path: str = ""
    field_map: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def parse(cls, raw: Mapping[str, Any]) -> "ApiSettings":
        return cls(
            url=str(raw.get("url") or "").strip(),
            method=str(raw.get("method") or "POST").upper(),
            headers=dict(raw.get("headers") or {}),
            body=dict(raw.get("body") or {}),
            records_path=str(raw.get("records_path") or "").strip(),
            field_map=dict(raw.get("field_map") or {}),
        )


@dataclass(frozen=True)
class LaneKeys:
    """Из каких параметров URL собирается имя лейна и его подпись.

    У каждого сайта свои названия: CH пишет originCity/destinationCity,
    Uber — pickupCity/dropoffLocation.
    """

    origin: tuple[str, ...] = ("originCity",)
    origin_extra: tuple[str, ...] = ("originStateProvinceCode",)
    destination: tuple[str, ...] = ("destinationCity",)
    destination_extra: tuple[str, ...] = ("destinationStateProvinceCode",)

    @classmethod
    def parse(cls, raw: Mapping[str, Any]) -> "LaneKeys":
        def names(key: str, default: tuple[str, ...]) -> tuple[str, ...]:
            value = raw.get(key)
            if value is None:
                return default
            if isinstance(value, str):
                return (value,)
            return tuple(str(item) for item in value)

        return cls(
            origin=names("origin", cls.origin),
            origin_extra=names("origin_extra", cls.origin_extra),
            destination=names("destination", cls.destination),
            destination_extra=names("destination_extra", cls.destination_extra),
        )


@dataclass(frozen=True)
class DomSettings:
    ready_selector: str = ""
    row_selector: str = ""
    empty_selector: str = ""
    link_selector: str = "a"
    field_selectors: Mapping[str, str] = field(default_factory=dict)
    # Строки внутри этого блока игнорируются: Uber подмешивает в выдачу
    # «Грузы для вас» — рекомендации из совсем других лейнов.
    exclude_within: str = ""
    # Некоторые сайты (Uber) выполняют поиск только по нажатию кнопки:
    # URL лишь подставляет фильтры.
    search_button: str = ""
    search_wait_ms: int = 10_000
    # Счётчик найденного на самой странице. Uber после нового поиска оставляет
    # в DOM строки от предыдущего, а во вкладке пишет настоящее число —
    # только по нему и понятно, сколько строк относится к текущему поиску.
    count_selector: str = ""
    # Селектор строки может совпадать и с самой карточкой, и с её обёртками —
    # тогда берём только самые внутренние совпадения.
    row_innermost: bool = False
    # Как раскрыть строку, чтобы прочитать карточку груза (Arrive). Делается
    # только для новых грузов: их единицы за цикл.
    expand: Mapping[str, Any] = field(default_factory=dict)
    # Листание выдачи: Arrive показывает по 50 строк из 78 — без этого
    # остальные грузы бот бы просто не видел.
    pagination: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def parse(cls, raw: Mapping[str, Any]) -> "DomSettings":
        return cls(
            ready_selector=str(raw.get("ready_selector") or "").strip(),
            row_selector=str(raw.get("row_selector") or "").strip(),
            empty_selector=str(raw.get("empty_selector") or "").strip(),
            link_selector=str(raw.get("link_selector") or "a").strip(),
            field_selectors=dict(raw.get("field_selectors") or {}),
            exclude_within=str(raw.get("exclude_within") or "").strip(),
            search_button=str(raw.get("search_button") or "").strip(),
            search_wait_ms=int(raw.get("search_wait_ms") or 10_000),
            count_selector=str(raw.get("count_selector") or "").strip(),
            row_innermost=bool(raw.get("row_innermost", False)),
            expand=dict(raw.get("expand") or {}),
            pagination=dict(raw.get("pagination") or {}),
        )


@dataclass(frozen=True)
class TabSettings:
    """Нужны ли вкладки под каждое направление.

    Сайтам, которые читаются запросом, вкладки для работы не нужны — но человеку
    удобно видеть выдачу и бронировать прямо в браузере.
    """

    keep: bool = False

    @classmethod
    def parse(cls, raw: Mapping[str, Any]) -> "TabSettings":
        if not isinstance(raw, Mapping):
            raise ConfigError("tabs должен быть объектом")
        return cls(keep=bool(raw.get("keep", False)))


@dataclass(frozen=True)
class LoginSettings:
    """Как выглядит страница входа этого сайта.

    Нужно только затем, чтобы бот понял: сайт просит код (его пришлёт человек в
    чат), показывает капчу (её человек проходит сам) или требует полный вход.
    """

    code_field: str = ""
    submit: str = ""
    # Кнопка «отправить код»: бот нажимает её сам, чтобы код пришёл человеку.
    send_code: str = ""
    # Чем выбрать способ доставки (SMS или почта), если сайт спрашивает.
    code_channel: str = ""
    # Куда сайт пришлёт код — это пишем в сообщении человеку.
    code_hint: str = ""
    captcha: str = ""
    # Что видно, когда вход уже есть, — признак, что помощь не нужна.
    signed_in: str = ""
    # Часть адреса страницы входа, если она на другом сайте (Arrive уводит на Okta):
    # такая вкладка тоже считается вкладкой этой биржи.
    page_match: str = ""

    @classmethod
    def parse(cls, raw: Mapping[str, Any]) -> "LoginSettings":
        if not isinstance(raw, Mapping):
            raise ConfigError("login должен быть объектом")
        return cls(
            code_field=str(raw.get("code_field") or "").strip(),
            submit=str(raw.get("submit") or "").strip(),
            send_code=str(raw.get("send_code") or "").strip(),
            code_channel=str(raw.get("code_channel") or "").strip(),
            code_hint=str(raw.get("code_hint") or "").strip(),
            captcha=str(raw.get("captcha") or "").strip(),
            signed_in=str(raw.get("signed_in") or "").strip(),
            page_match=str(raw.get("page_match") or "").strip(),
        )


@dataclass(frozen=True)
class GraphQLSettings:
    """Как разговаривать с сайтом, который отдаёт выдачу запросом."""

    url: str = ""
    # Чей это запрос: у Arrive, Emerge и C.H. Robinson схемы разные.
    kind: str = "arrive"
    # По какому запросу страницы снимать вход (часть адреса).
    capture: str = "/graphql"
    # Другие серверы того же сайта со своим ключом (у Echo цены живут отдельно):
    # их заголовки снимаются за ту же перезагрузку.
    capture_also: tuple[str, ...] = ()
    # Кнопка, которой страницу просят сходить на сервер — у неё снимаем вход.
    refresh_button: str = ""
    page_size: int = 100
    # Сколько карточек грузов дочитывать за цикл: карточка — отдельный запрос.
    detail_limit: int = 40

    @classmethod
    def parse(cls, raw: Mapping[str, Any]) -> "GraphQLSettings":
        if not isinstance(raw, Mapping):
            raise ConfigError("graphql должен быть объектом")
        return cls(
            url=str(raw.get("url") or "").strip(),
            kind=str(raw.get("kind") or "arrive").strip().lower(),
            capture=str(raw.get("capture") or "/graphql").strip(),
            capture_also=_parts(raw.get("capture_also")),
            refresh_button=str(raw.get("refresh_button") or "").strip(),
            page_size=int(raw.get("page_size") or 100),
            detail_limit=int(raw.get("detail_limit") or 40),
        )


def _parts(value: Any) -> tuple[str, ...]:
    """Одна часть адреса строкой или список частей."""
    items = [value] if isinstance(value, str) else list(value or ())
    return tuple(str(item).strip() for item in items if str(item).strip())


def _miles(value: Any, path: Path) -> int:
    """Радиус в милях: целое число не меньше нуля, 0 — отбор выключен."""
    if value in (None, ""):
        return 0
    try:
        miles = int(value)
    except (TypeError, ValueError):
        raise ConfigError(f"{path}: max_lane_miles должен быть числом, а не {value!r}") from None
    if miles < 0:
        raise ConfigError(f"{path}: max_lane_miles не может быть отрицательным")
    return miles


@dataclass(frozen=True)
class SearchConfig:
    """Один источник грузов: свой сайт, свои вкладки, своя разметка."""

    mode: str
    find_loads_url: str
    lanes: tuple[Lane, ...]
    api: ApiSettings
    dom: DomSettings
    detail: DetailSettings = field(default_factory=DetailSettings)
    name: str = ""
    slug: str = ""
    url_match: str = ""
    results_match: str = ""
    # Различает ли сайт способ брони (Contact CHR / Online only). Uber — нет.
    use_kinds: bool = False
    lane_keys: LaneKeys = field(default_factory=LaneKeys)
    enabled: bool = True
    # Перезагружать вкладки этого сайта. У Emerge и Arrive фильтры живут только
    # в состоянии страницы: перезагрузка их потеряет, обновлять надо кнопкой.
    reload: bool = True
    # Откуда брать имя лейна, если фильтры не лежат в адресе страницы.
    lane_name_selectors: Mapping[str, str] = field(default_factory=dict)
    # Насколько далеко от точки поиска груз ещё считается «тем самым».
    # Сайт ищет в радиусе вокруг города, и в выдачу попадают чужие регионы.
    # 0 — не отсекать.
    max_lane_miles: int = 0
    # Не чаще раза в столько секунд — для бирж, которые частый опрос не держат
    # (Echo после опроса каждые 10 с начал отвечать 503 и отозвал вход). 0 — без паузы.
    min_interval_seconds: int = 0
    # Нажимать «Войти», когда браузер сам подставил сохранённый пароль (`autologin.py`).
    autologin: bool = False
    graphql: GraphQLSettings = field(default_factory=GraphQLSettings)
    login: LoginSettings = field(default_factory=LoginSettings)
    tabs: TabSettings = field(default_factory=TabSettings)

    @classmethod
    def load(cls, path: Path) -> "SearchConfig":
        if not path.exists():
            raise ConfigError(
                f"Не найден файл поиска {path}. Скопируйте search.example.json в search.json."
            )
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"{path}: некорректный JSON ({exc})") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"{path}: ожидается объект верхнего уровня")
        return cls.parse(raw, path)

    @classmethod
    def parse(cls, raw: Mapping[str, Any], path: Path) -> "SearchConfig":
        mode = str(raw.get("mode") or MODE_DOM).lower()
        if mode not in VALID_MODES:
            raise ConfigError(f"{path}: mode должен быть одним из {VALID_MODES}, а не {mode!r}")

        lanes_raw = raw.get("lanes") or []
        if not isinstance(lanes_raw, list) or not lanes_raw:
            raise ConfigError(f"{path}: нужен непустой список lanes")

        if not bool(raw.get("enabled", True)):
            # Источник выключен: селекторы могут быть ещё не сняты, проверять нечего.
            return cls(
                mode=mode,
                find_loads_url=str(raw.get("find_loads_url") or "").strip(),
                lanes=tuple(Lane.parse(item, i) for i, item in enumerate(lanes_raw)),
                api=ApiSettings.parse(raw.get("api") or {}),
                dom=DomSettings.parse(raw.get("dom") or {}),
                detail=DetailSettings.parse(raw.get("detail") or {}),
                name=str(raw.get("name") or "").strip(),
                slug=str(raw.get("slug") or "").strip().lower(),
                url_match=str(raw.get("url_match") or "").strip(),
                results_match=str(raw.get("results_match") or "").strip(),
                use_kinds=bool(raw.get("use_kinds", False)),
                lane_keys=LaneKeys.parse(raw.get("lane_keys") or {}),
                enabled=False,
                reload=bool(raw.get("reload", True)),
                lane_name_selectors=dict(raw.get("lane_name_selectors") or {}),
                max_lane_miles=_miles(raw.get("max_lane_miles"), path),
                graphql=GraphQLSettings.parse(raw.get("graphql") or {}),
                login=LoginSettings.parse(raw.get("login") or {}),
                tabs=TabSettings.parse(raw.get("tabs") or {}),
            )

        config = cls(
            mode=mode,
            find_loads_url=str(raw.get("find_loads_url") or "").strip(),
            lanes=tuple(Lane.parse(item, i) for i, item in enumerate(lanes_raw)),
            api=ApiSettings.parse(raw.get("api") or {}),
            dom=DomSettings.parse(raw.get("dom") or {}),
            detail=DetailSettings.parse(raw.get("detail") or {}),
            name=str(raw.get("name") or "").strip(),
            slug=str(raw.get("slug") or "").strip().lower(),
            url_match=str(raw.get("url_match") or "").strip(),
            results_match=str(raw.get("results_match") or "").strip(),
            use_kinds=bool(raw.get("use_kinds", False)),
            lane_keys=LaneKeys.parse(raw.get("lane_keys") or {}),
            enabled=bool(raw.get("enabled", True)),
            reload=bool(raw.get("reload", True)),
            lane_name_selectors=dict(raw.get("lane_name_selectors") or {}),
            max_lane_miles=_miles(raw.get("max_lane_miles"), path),
            min_interval_seconds=max(0, int(raw.get("min_interval_seconds") or 0)),
            autologin=bool(raw.get("autologin", False)),
            graphql=GraphQLSettings.parse(raw.get("graphql") or {}),
            login=LoginSettings.parse(raw.get("login") or {}),
            tabs=TabSettings.parse(raw.get("tabs") or {}),
        )
        config.validate()
        return config

    def validate(self) -> None:
        """Проверяет, что заглушки заменены на реальные значения."""
        problems: list[str] = []

        if not self.find_loads_url or PLACEHOLDER in self.find_loads_url:
            problems.append("find_loads_url не заполнен")

        if self.mode == MODE_GRAPHQL:
            if not self.graphql.url or PLACEHOLDER in self.graphql.url:
                problems.append("graphql.url не заполнен")
            nameless = [lane for lane in self.lanes
                        if not (lane.saved_search or lane.name)]
            if nameless:
                problems.append("у лейна нет saved_search — нечего искать на сайте")
        elif self.mode == MODE_API:
            if not self.api.url or PLACEHOLDER in self.api.url:
                problems.append("api.url не заполнен")
            if not self.api.field_map:
                problems.append("api.field_map пуст — нечем разбирать JSON-ответ")
        else:
            if not self.dom.row_selector or PLACEHOLDER in self.dom.row_selector:
                problems.append("dom.row_selector не заполнен")
            if not self.dom.field_selectors:
                problems.append("dom.field_selectors пуст — нечем разбирать строку результата")

        if problems:
            raise ConfigError(
                "search.json не готов:\n  - " + "\n  - ".join(problems) +
                "\n\nЗапустите `python -m navisphere probe`, чтобы снять реальную "
                "структуру страницы и сетевых запросов, и заполните файл по ней."
            )


def read_find_loads_url(path: Path) -> str:
    """URL поиска из ещё не заполненного search.json.

    `probe` запускают именно тогда, когда конфиг состоит из заглушек, поэтому
    здесь нельзя требовать валидности: нет URL — вернём пустую строку.
    """
    if not path.exists():
        return ""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return ""
    if not isinstance(raw, dict):
        return ""
    url = str(raw.get("find_loads_url") or "").strip()
    return "" if PLACEHOLDER in url else url


def _without_paused_lanes(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    """Источник без маршрутов на паузе: они лежат в файле, но не ищутся."""
    lanes = entry.get("lanes")
    if not isinstance(lanes, list):
        return entry
    active = [lane for lane in lanes if not (isinstance(lane, Mapping) and lane.get("paused"))]
    return entry if len(active) == len(lanes) else {**entry, "lanes": active}


def save_lanes(path: Path, lanes: Sequence[Mapping[str, Any]], slug: str = "") -> None:
    """Перезаписывает список лейнов, не трогая остальное в файле.

    Ссылки лейнов снимаются с открытых вкладок — это единственный надёжный
    способ получить фильтры портала целиком, они целиком лежат в URL.
    """
    raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: ожидается объект верхнего уровня")

    fresh = [dict(lane) for lane in lanes]
    sources = raw.get("sources")
    if not isinstance(sources, list):
        path.write_text(json.dumps({**raw, "lanes": fresh}, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return

    updated = []
    for entry in sources:
        if isinstance(entry, dict) and (not slug or entry.get("slug") == slug):
            entry = {**entry, "lanes": fresh}
        updated.append(entry)
    path.write_text(json.dumps({**raw, "sources": updated}, ensure_ascii=False, indent=2),
                    encoding="utf-8")


def read_sources_raw(path: Path) -> list[Mapping[str, Any]]:
    """Сырые описания источников — для команд, которым не нужна валидация."""
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    if not isinstance(raw, dict):
        return []
    sources = raw.get("sources")
    if isinstance(sources, list):
        return [item for item in sources if isinstance(item, Mapping)]
    return [raw]


def _route_filters(entries) -> dict:
    """Свой тип трейлера и вес направлений: {имя маршрута: RouteFilter}."""
    from .equipment import route_filter_of  # noqa: PLC0415

    found: dict = {}
    for entry in entries:
        for lane in (entry.get("lanes") or []) if isinstance(entry, Mapping) else []:
            name = str(lane.get("name") or "").strip() if isinstance(lane, Mapping) else ""
            chosen = route_filter_of(lane) if name else None
            if chosen is not None:
                found.setdefault(name, chosen)
    return found


@dataclass(frozen=True)
class Sites:
    """Все источники грузов из одного файла конфигурации."""

    sources: tuple[SearchConfig, ...]
    # Правила поверх всех бирж: вес, ставка за милю.
    rules: "Rules" = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.rules is None:
            from .rules import Rules  # noqa: PLC0415 — rules тянет loads, не наоборот

            object.__setattr__(self, "rules", Rules())

    @classmethod
    def load(cls, path: Path) -> "Sites":
        if not path.exists():
            raise ConfigError(
                f"Не найден файл поиска {path}. Скопируйте search.example.json в search.json."
            )
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"{path}: некорректный JSON ({exc})") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"{path}: ожидается объект верхнего уровня")

        # Файл старого формата — это просто один источник.
        entries = raw.get("sources")
        if entries is None:
            return cls(sources=(SearchConfig.parse(raw, path),))

        if not isinstance(entries, list) or not entries:
            raise ConfigError(f"{path}: sources должен быть непустым списком")

        sources = []
        for index, entry in enumerate(entries):
            if not isinstance(entry, Mapping):
                raise ConfigError(f"{path}: sources[{index}] должен быть объектом")
            entry = _without_paused_lanes(entry)
            if not entry.get("lanes"):
                # Все маршруты биржи убраны или на паузе — искать на ней нечего.
                LOG.info("Источник «%s»: маршрутов для поиска нет — пропускаю",
                         entry.get("name") or entry.get("slug") or index)
                continue
            source = SearchConfig.parse(entry, path)
            if not source.enabled:
                LOG.debug("Источник «%s» выключен — пропускаю",
                         source.name or source.slug or index)
                continue
            sources.append(source)

        if not sources:
            raise ConfigError(f"{path}: все источники выключены, опрашивать нечего")
        cls._check_unique_slugs(sources, path)
        from .rules import Rules  # noqa: PLC0415

        return cls(sources=tuple(sources),
                   rules=Rules.parse(raw.get("filters"), routes=_route_filters(entries)))

    @staticmethod
    def _check_unique_slugs(sources: Sequence[SearchConfig], path: Path) -> None:
        """Короткий код входит в ключ дедупликации — одинаковые склеили бы грузы."""
        seen = set()
        for source in sources:
            if not source.slug:
                continue
            if source.slug in seen:
                raise ConfigError(f"{path}: повторяющийся slug {source.slug!r}")
            seen.add(source.slug)

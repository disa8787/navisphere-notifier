"""Конфигурация из окружения (.env) с проверкой на границе системы."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ConfigError

LOG = logging.getLogger(__name__)

# Минимальная пауза между опросами. Портал — чужой рабочий сервис, а не наш
# API, поэтому ниже получаса опускаться нельзя при любых настройках.
# Цикл за циклом без остановки: следующий начинается через секунду после
# предыдущего. Защита от бана — пауза для биржи, ответившей 429 (`pacer.py`).
MIN_POLL_INTERVAL_SECONDS = 0.2
DEFAULT_POLL_INTERVAL_SECONDS = 300
LOGIN_URL = "https://www.navispherecarrier.com/"

# Как бот попадает в браузер:
#   attach — работает в Chrome, который открыл пользователь (вход и фильтры — его руками);
#   own    — поднимает собственный Chromium с сохранённой сессией.
MODE_ATTACH = "attach"
MODE_OWN = "own"
BROWSER_MODES = (MODE_ATTACH, MODE_OWN)

# Какие грузы уходят в Telegram: только «Contact CHR», только биржевые
# «Online only» или и те и другие. Каждое сообщение помечается своим типом.
KIND_CONTACT = "contact"
KIND_ONLINE = "online"
ALL_KINDS = frozenset({KIND_CONTACT, KIND_ONLINE})
KIND_ALIASES = {
    "contact": frozenset({KIND_CONTACT}),
    "chr": frozenset({KIND_CONTACT}),
    "contact_chr": frozenset({KIND_CONTACT}),
    "online": frozenset({KIND_ONLINE}),
    "online_only": frozenset({KIND_ONLINE}),
    "all": ALL_KINDS,
    "both": ALL_KINDS,
}


def load_env_file(root: Path) -> bool:
    """Подхватывает .env рядом с проектом (или с exe). Пароли живут только там."""
    env_file = root / ".env"
    if not env_file.exists():
        return False
    try:
        from dotenv import load_dotenv
    except ImportError:
        LOG.warning("python-dotenv не установлен: .env не прочитан")
        return False
    load_dotenv(env_file)
    return True


def _env_str(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env_str(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} должен быть целым числом, получено: {raw!r}") from exc


def _env_seconds(name: str, default: float) -> float:
    """Секунды, можно с дробью: «0.3». Целое число остаётся целым."""
    raw = _env_str(name)
    if not raw:
        return default
    try:
        value = float(raw.replace(",", "."))
    except ValueError as exc:
        raise ConfigError(f"{name} должен быть числом секунд, получено: {raw!r}") from exc
    return int(value) if value.is_integer() else value


def _env_kinds(name: str, default: str) -> frozenset[str]:
    """Режим отправки: значение или список через запятую."""
    raw = _env_str(name, default).lower()
    kinds: set[str] = set()
    for part in (piece.strip() for piece in raw.replace(";", ",").split(",")):
        if not part:
            continue
        if part not in KIND_ALIASES:
            raise ConfigError(
                f"{name}={raw!r}: неизвестное значение {part!r}. "
                f"Допустимо: {', '.join(sorted(KIND_ALIASES))}"
            )
        kinds |= KIND_ALIASES[part]
    if not kinds:
        raise ConfigError(f"{name} не может быть пустым")
    return frozenset(kinds)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env_str(name).lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on", "y"}


@dataclass(frozen=True)
class Config:
    """Неизменяемый снимок настроек на время запуска процесса."""

    username: str = field(repr=False)
    password: str = field(repr=False)
    telegram_token: str = field(repr=False)
    telegram_chat_id: str
    storage_state_path: Path
    seen_store_path: Path
    search_config_path: Path
    poll_interval_seconds: float
    poll_jitter_seconds: int
    seen_ttl_days: int
    headful: bool
    notify_on_first_run: bool
    timeout_ms: int
    # Сколько ждать код из Telegram, прежде чем отложить сайт до следующего цикла.
    # Сколько минут подряд источник может отдавать 0 грузов, прежде чем
    # бот сочтёт это поломкой и напишет в чат. 0 — не следить.
    # Порт меню бота на этом компьютере. 0 — меню не поднимать.
    menu_port: int
    # Груз пропал с борда и вернулся спустя столько секунд — присылаем снова. 0 — нет.
    repost_after_seconds: int
    # Мост к расширению Google Chat в обычном браузере (127.0.0.1). 0 — выключен.
    gchat_port: int
    # Адрес меню из интернета (если он есть): тогда Telegram откроет
    # меню прямо в себе, мини-приложением.
    mini_app_url: str
    # Поднимать ли туннель, чтобы меню открывалось прямо в Telegram.
    use_tunnel: bool
    empty_source_minutes: int
    login_wait_seconds: int
    alert_cooldown_minutes: int
    log_level: str
    login_url: str
    browser_mode: str
    cdp_port: int
    chrome_path: str
    chrome_profile_dir: Path
    portal_url_match: str
    results_url_match: str
    reload_before_read: bool
    open_lane_tabs: bool
    send_kinds: frozenset[str]
    # Токен Cloudflare: с ним у меню постоянный адрес на workers.dev.
    cloudflare_api_token: str = ""
    # Токен Vercel: страница меню выкладывается туда (данные — через Cloudflare).
    vercel_token: str = ""
    # Биржа или направление не ищет — напоминать в Telegram каждые столько минут (0 — раз).
    search_remind_minutes: int = 15

    @classmethod
    def load(cls, base_dir: Path | None = None) -> "Config":
        root = base_dir or Path(os.environ.get("NAVISPHERE_HOME") or Path.cwd())

        def _path(name: str, default: str) -> Path:
            raw = _env_str(name, default)
            path = Path(raw)
            return path if path.is_absolute() else root / path

        interval = _env_seconds("POLL_INTERVAL_SECONDS", DEFAULT_POLL_INTERVAL_SECONDS)
        if interval < MIN_POLL_INTERVAL_SECONDS:
            raise ConfigError(
                f"POLL_INTERVAL_SECONDS={interval} меньше минимума "
                f"{MIN_POLL_INTERVAL_SECONDS}с: между циклами нужна хоть короткая пауза."
            )

        browser_mode = _env_str("BROWSER_MODE", MODE_ATTACH).lower()
        if browser_mode not in BROWSER_MODES:
            raise ConfigError(
                f"BROWSER_MODE должен быть одним из {BROWSER_MODES}, а не {browser_mode!r}"
            )

        jitter = _env_int("POLL_JITTER_SECONDS", 45)
        if jitter < 0:
            raise ConfigError("POLL_JITTER_SECONDS не может быть отрицательным")

        config = cls(
            username=_env_str("NAVISPHERE_USERNAME"),
            password=_env_str("NAVISPHERE_PASSWORD"),
            telegram_token=_env_str("TELEGRAM_BOT_TOKEN"),
            telegram_chat_id=_env_str("TELEGRAM_CHAT_ID"),
            storage_state_path=_path("STORAGE_STATE_PATH", "storage_state.json"),
            seen_store_path=_path("SEEN_STORE_PATH", "seen_loads.json"),
            search_config_path=_path("SEARCH_CONFIG_PATH", "search.json"),
            poll_interval_seconds=interval,
            poll_jitter_seconds=jitter,
            seen_ttl_days=_env_int("SEEN_TTL_DAYS", 7),
            headful=_env_bool("HEADFUL"),
            notify_on_first_run=_env_bool("NOTIFY_ON_FIRST_RUN"),
            timeout_ms=_env_int("BROWSER_TIMEOUT_MS", 45_000),
            menu_port=_env_int("MENU_PORT", 8765),
            repost_after_seconds=max(0, _env_int("REPOST_AFTER_MINUTES", 3)) * 60,
            gchat_port=_env_int("GCHAT_PORT", 8766),
            mini_app_url=_env_str("MINI_APP_URL").strip(),
            use_tunnel=_env_bool("USE_TUNNEL", True),
            empty_source_minutes=_env_int("EMPTY_SOURCE_MINUTES", 15),
            login_wait_seconds=_env_int("LOGIN_WAIT_SECONDS", 300),
            alert_cooldown_minutes=_env_int("ALERT_COOLDOWN_MINUTES", 60),
            log_level=_env_str("LOG_LEVEL", "INFO").upper(),
            login_url=_env_str("NAVISPHERE_LOGIN_URL", LOGIN_URL),
            browser_mode=browser_mode,
            cdp_port=_env_int("CDP_PORT", 9222),
            chrome_path=_env_str("CHROME_PATH"),
            chrome_profile_dir=_path("CHROME_PROFILE_DIR", "chrome-profile"),
            portal_url_match=_env_str("PORTAL_URL_MATCH", "navispherecarrier.com"),
            results_url_match=_env_str("RESULTS_URL_MATCH", "find-loads"),
            reload_before_read=_env_bool("RELOAD_BEFORE_READ", False),
            open_lane_tabs=_env_bool("OPEN_LANE_TABS", True),
            send_kinds=_env_kinds("SEND_KINDS", KIND_CONTACT),
            cloudflare_api_token=_env_str("CLOUDFLARE_API_TOKEN"),
            vercel_token=_env_str("VERCEL_TOKEN"),
            search_remind_minutes=max(0, _env_int("SEARCH_REMIND_MINUTES", 15)),
        )
        config.require_telegram()
        return config

    def require_telegram(self) -> None:
        missing = [
            name
            for name, value in (
                ("TELEGRAM_BOT_TOKEN", self.telegram_token),
                ("TELEGRAM_CHAT_ID", self.telegram_chat_id),
            )
            if not value
        ]
        if missing:
            raise ConfigError(
                "Не заданы обязательные переменные: " + ", ".join(missing) +
                ". Скопируйте .env.example в .env и заполните."
            )

    @property
    def attached(self) -> bool:
        """Работаем ли в браузере пользователя."""
        return self.browser_mode == MODE_ATTACH

    def require_credentials(self) -> None:
        """Логин/пароль нужны только для входа в собственном браузере (BROWSER_MODE=own)."""
        missing = [
            name
            for name, value in (
                ("NAVISPHERE_USERNAME", self.username),
                ("NAVISPHERE_PASSWORD", self.password),
            )
            if not value
        ]
        if missing:
            raise ConfigError(
                "Для входа нужны переменные: " + ", ".join(missing) +
                ". Пароль хранится только в .env и нигде больше."
            )

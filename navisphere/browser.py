"""Подключение к уже открытому Chrome пользователя через CDP.

Вместо собственного Chromium бот работает в браузере, который открыл человек:
там уже пройден вход, там же руками заданы фильтры поиска. Скрипт только
читает результат и ничего не кликает за пользователя.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil
from websockets.sync.client import connect as ws_connect

from . import embedded
from .errors import BrowserUnavailable, ConfigError

LOG = logging.getLogger(__name__)

DEFAULT_CDP_PORT = 9222
CDP_PROBE_TIMEOUT = 2.0

# Chrome ≥136 отказывается открывать отладочный порт на профиле по умолчанию,
# поэтому используется отдельный профиль: вход в нём делается один раз и живёт.
CHROME_FLAGS = (
    "--no-first-run",
    "--no-default-browser-check",
    # Фоновые вкладки бирж не «усыплять»: усыплённая вкладка не отвечает, и из-за
    # неё подключение к браузеру виснет на минуты.
    "--disable-renderer-backgrounding",
    "--disable-background-timer-throttling",
    "--disable-backgrounding-occluded-windows",
)

WINDOWS_CHROME_PATHS = (
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
)
POSIX_CHROME_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
)
# Запасной вариант: Edge построен на том же движке и отдаёт тот же отладочный
# порт, а в Windows он стоит всегда — бот запустится и там, где Chrome нет.
WINDOWS_EDGE_PATHS = (
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
)
POSIX_EDGE_PATHS = (
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/microsoft-edge",
)


def find_chrome(explicit: str = "") -> Path:
    """Ищет chrome.exe. Явный путь из конфига важнее всех догадок."""
    if explicit:
        path = Path(os.path.expandvars(explicit))
        if not path.exists():
            raise ConfigError(f"CHROME_PATH указывает на несуществующий файл: {path}")
        return path

    if os.name == "nt":
        candidates = (*WINDOWS_CHROME_PATHS, *WINDOWS_EDGE_PATHS)
    else:
        candidates = (*POSIX_CHROME_PATHS, *POSIX_EDGE_PATHS)
    for candidate in candidates:
        path = Path(os.path.expandvars(candidate))
        if path.exists():
            return path

    raise ConfigError(
        r"Не нашёл ни Chrome, ни Edge. Установите Google Chrome или укажите путь "
        r"в .env: CHROME_PATH=C:\путь\к\chrome.exe"
    )


def cdp_url(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def cdp_version(port: int) -> dict | None:
    """Отвечает ли отладочный порт. None — браузер не запущен или порт закрыт."""
    try:
        with urllib.request.urlopen(
            f"{cdp_url(port)}/json/version", timeout=CDP_PROBE_TIMEOUT
        ) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError, TimeoutError):
        return None


def _detached_flags() -> int:
    """Флаги Windows, чтобы Chrome пережил остановку бота.

    Иначе Ctrl+C в окне exe закрывает и браузер — вместе с вкладками, которые
    человек только что настроил.
    """
    if os.name != "nt":
        return 0
    return (
        getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
    )


def launch_chrome(chrome: Path, profile_dir: Path, port: int, url: str, *,
                  restore: bool = False) -> None:
    """Открывает Chrome с отладочным портом и отдельным профилем.

    Chrome всегда запускается с `--restore-last-session`: с этим флагом он считает
    режимом запуска «Продолжить с того же места» — хранит сессионные куки на диске и
    возвращает их вместе с вкладками. Без него при каждом закрытии Chrome (обновление
    бота, перезагрузка, перезапуск после зависания) пропадал вход на часть бирж.
    Саму настройку в файле профиля менять нельзя: Chrome защищает её и сбрасывает.

    :param restore: оставлен для совместимости — сеанс возвращается всегда.
    """
    profile_dir.mkdir(parents=True, exist_ok=True)
    command = [
        str(chrome),
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_dir}",
        *CHROME_FLAGS,
        "--restore-last-session",
        url,
    ]
    LOG.info("Запускаю Chrome: профиль %s, отладочный порт %s", profile_dir, port)
    # Chrome, запущенный ботом, — потомок его окна: закрыли окно бота, и он умирал
    # вместе с ним, жёстко, теряя свежие куки. Силами Windows (WMI) Chrome
    # запускается сам по себе и переживает и закрытие окна, и обновление бота.
    if os.name == "nt" and _launch_outside(command):
        return
    try:
        subprocess.Popen(command, close_fds=True, creationflags=_detached_flags())
    except OSError as exc:
        # Некоторые окружения не дают отвязаться от группы процессов — обычный запуск.
        LOG.debug("Отвязать Chrome не вышло (%s), запускаю как обычно", exc)
        subprocess.Popen(command, close_fds=True)


def _launch_outside(command: list[str]) -> bool:
    """Запускает программу через WMI: она не принадлежит окну бота и переживает его."""
    line = subprocess.list2cmdline([str(part) for part in command]).replace("'", "''")
    script = ("$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
              f"-Arguments @{{CommandLine='{line}'}}; $r.ReturnValue")
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, text=True, timeout=30,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:  # noqa: BLE001 — не вышло, запустим как обычно
        LOG.debug("Запуск через Windows не вышел: %s", exc)
        return False
    return done.returncode == 0 and str(done.stdout).strip().endswith("0")


def open_tab(port: int, url: str) -> bool:
    """Открывает вкладку через сам браузер, а не через Playwright.

    Важное отличие: страницы, созданные Playwright, закрываются вместе с его
    подключением — вкладки лейнов пересоздавались бы каждый цикл. Открытая через
    отладочный порт вкладка остаётся жить. В программе Navisphere вкладку открывает
    её окно: через порт она вышла бы невидимой.
    """
    if embedded.active():
        return embedded.open_tab(url)
    request = urllib.request.Request(
        f"{cdp_url(port)}/json/new?" + urllib.parse.quote(url, safe=""),
        method="PUT",
    )
    try:
        with urllib.request.urlopen(request, timeout=CDP_PROBE_TIMEOUT * 5):
            return True
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        LOG.warning("Не удалось открыть вкладку через порт %s: %s", port, exc)
        return False


def list_tabs(port: int) -> list[dict]:
    """Вкладки браузера глазами самого браузера.

    Playwright не показывает усыплённые вкладки, а браузер — показывает. Для
    счёта «сколько вкладок сайта уже открыто» нужен именно этот список.
    """
    try:
        with urllib.request.urlopen(f"{cdp_url(port)}/json/list",
                                    timeout=CDP_PROBE_TIMEOUT * 3) as response:
            targets = json.loads(response.read())
    except (urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
        LOG.debug("Список вкладок не получен: %s", exc)
        return []
    return [item for item in targets if item.get("type") == "page"]


def site_tab_ids(port: int, url_match: str) -> list[str]:
    """Id всех вкладок этого сайта, включая усыплённые."""
    if not url_match:
        return []
    return [str(item.get("id")) for item in list_tabs(port)
            if url_match in (item.get("url") or "") and item.get("id")]


def close_tab(port: int, target_id: str) -> bool:
    """Закрывает вкладку браузера по её id."""
    request = urllib.request.Request(f"{cdp_url(port)}/json/close/{target_id}", method="PUT")
    try:
        with urllib.request.urlopen(request, timeout=CDP_PROBE_TIMEOUT * 3):
            return True
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        LOG.debug("Вкладку %s не закрыли: %s", target_id, exc)
        return False


def require_attached(port: int) -> dict:
    """Проверяет, что к браузеру можно подключиться, с понятным объяснением если нет.

    Закрытый Chrome — не «нужен вход»: бот откроет его снова и продолжит.
    """
    version = cdp_version(port)
    if version is None:
        raise BrowserUnavailable(f"Chrome бота с отладочным портом {port} не отвечает — "
                                 "закрыт или ещё запускается")
    return version


# Сколько ждать ответа вкладки, прежде чем считать её зависшей.
TAB_ANSWER_SECONDS = 4.0


def tab_answers(target: dict, *, timeout: float = TAB_ANSWER_SECONDS) -> bool:
    """Отвечает ли вкладка: простейший запрос через её собственный канал отладки."""
    address = str(target.get("webSocketDebuggerUrl") or "")
    if not address:
        return True          # канал занят кем-то ещё — проверить нечем, не трогаем
    try:
        with ws_connect(address, open_timeout=timeout, close_timeout=1,
                        max_size=None) as channel:
            channel.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                                     "params": {"expression": "1", "returnByValue": True}}))
            deadline = time.monotonic() + timeout
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                answer = json.loads(channel.recv(timeout=left))
                if answer.get("id") == 1:
                    return True
    except (TimeoutError, OSError, ValueError) as exc:
        LOG.debug("Вкладка %s не ответила: %s", target.get("url", "")[:80], exc)
        return False
    except Exception as exc:  # noqa: BLE001 — любой обрыв канала значит «не отвечает»
        LOG.debug("Вкладка %s: канал оборвался: %s", target.get("url", "")[:80], exc)
        return False


def stuck_tabs(port: int, *, answers=tab_answers) -> list[dict]:
    """Вкладки, которые не отвечают. Проверяются параллельно — это секунды, не минуты."""
    pages = list_tabs(port)
    if not pages:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(pages))) as pool:
        verdicts = list(pool.map(answers, pages))
    return [page for page, ok in zip(pages, verdicts) if not ok]


def restart_own_chrome(port: int, profile_dir: Path, chrome: Path, url: str, *,
                       wait_seconds: int = 30) -> bool:
    """Перезапускает Chrome бота — только если на порту именно он (наш профиль).

    Сначала просит Chrome закрыться самому (вход и вкладки сохраняются как при
    обычном закрытии), и только если он не слушается — завершает процесс.
    """
    owner = _chrome_on_port(port, profile_dir)
    if owner is None:
        LOG.warning("На порту %s не наш Chrome (другой профиль) — перезапускать не буду", port)
        return False
    _ask_to_close(port)
    if not _gone(port, seconds=15):
        for process in [owner, *owner.children(recursive=True)]:
            try:
                process.kill()
            except psutil.Error:
                pass
        _gone(port, seconds=10)
    launch_chrome(chrome, profile_dir, port, url, restore=True)
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if cdp_version(port):
            return True
        time.sleep(1)
    return False


def _chrome_on_port(port: int, profile_dir: Path):
    """Главный процесс Chrome с нашим портом и нашим профилем, или None."""
    wanted_port = f"--remote-debugging-port={port}"
    wanted_profile = os.path.normcase(str(Path(profile_dir).resolve()))
    for process in psutil.process_iter(["name", "cmdline"]):
        line = process.info.get("cmdline") or []
        if wanted_port not in line or any(part.startswith("--type=") for part in line):
            continue
        profiles = [part.split("=", 1)[1] for part in line if part.startswith("--user-data-dir=")]
        if any(os.path.normcase(str(Path(item).resolve())) == wanted_profile for item in profiles):
            return process
    return None


def _ask_to_close(port: int) -> None:
    """Просит Chrome закрыться самому — как будто закрыли окно."""
    version = cdp_version(port) or {}
    address = str(version.get("webSocketDebuggerUrl") or "")
    if not address:
        return
    try:
        with ws_connect(address, open_timeout=5, close_timeout=1) as channel:
            channel.send(json.dumps({"id": 1, "method": "Browser.close"}))
    except Exception as exc:  # noqa: BLE001 — не послушался, значит завершим процесс
        LOG.debug("Chrome не принял просьбу закрыться: %s", exc)


def _gone(port: int, *, seconds: int) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if cdp_version(port) is None:
            return True
        time.sleep(0.5)
    return cdp_version(port) is None

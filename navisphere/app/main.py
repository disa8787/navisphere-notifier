"""Запуск программы: одна копия, настройки, окно и движок рядом с ним."""

from __future__ import annotations

import ctypes
import hashlib
import json
import logging
import logging.handlers
import os
import socket
import sys
import time
import urllib.request
from pathlib import Path

from .. import embedded
from ..brand import APP_NAME
from ..config import load_env_file
from ..install_home import HOME_ENV, move_in, previous
from ..webserver import DEFAULT_PORT, stored_key
from . import migrate, unpacked
from .bridge import Bridge
from .paths import DEFAULT_CDP_PORT, app_root, browser_home
from .supervisor import Supervisor

LOG = logging.getLogger(__name__)

LOCK_NAME = "app.json"
ERROR_ALREADY_EXISTS = 183
ENGINE_LOG = "engine-console.log"
APP_ID = "Navisphere.App"
MB_YESNO = 0x04
MB_ICONQUESTION = 0x20
ID_YES = 6
OLD_BOT_QUESTION = ("Сейчас уже работает другой бот Navisphere: фоновый бот окна настроек, "
                    "консоль NavisphereBot или старый NavisphereBot.exe. Два бота мешают друг "
                    "другу в Telegram и присылают одно и то же дважды.\n\n"
                    "Остановить его и открыть программу?\n\n"
                    "«Нет» — тот бот продолжит работать, а программа закроется.")


def setup_logging(root: Path) -> None:
    """Журнал окна — свой файл: движок пишет в свой и сам его обрезает."""
    folder = root / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(folder / "app.log", maxBytes=1_000_000,
                                                   backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])


def already_running(lock: Path, *, post=None) -> bool:
    """Программа уже открыта — просим её показаться и выходим."""
    try:
        data = json.loads(lock.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or not data.get("bridge"):
        return False
    send = post or _post_show
    try:
        return bool(send(str(data["bridge"]), str(data.get("token") or "")))
    except OSError:
        return False


def claim_single_instance(home: Path):
    """Именованный замок Windows: снимается сам, даже если программа упала.

    Возвращает замок (его надо держать до выхода) или None, если программа уже открыта.
    """
    name = "Local\\Navisphere-" + hashlib.sha1(str(home).lower().encode("utf-8")).hexdigest()[:16]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel.CreateMutexW(None, False, name)
    if not handle:
        LOG.warning("Замок одной копии не создан: %s", ctypes.get_last_error())
        return object()
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel.CloseHandle(ctypes.c_void_p(handle))
        return None
    return handle


def _post_show(bridge: str, token: str) -> bool:
    request = urllib.request.Request(bridge.rstrip("/") + "/show", data=b"{}", method="POST",
                                     headers={"content-type": "application/json",
                                              embedded.TOKEN_HEADER: token})
    with urllib.request.urlopen(request, timeout=2) as response:
        return response.status == 200


def free_port(preferred: int, *, tries: int = 20) -> int:
    """Отладочный порт браузера: нужный, а если занят — следующий свободный."""
    for port in range(preferred, preferred + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if probe.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise RuntimeError(f"Нет свободного порта рядом с {preferred}")


def engine_env(*, bridge: Bridge, cdp_port: int, base: dict | None = None,
               root: Path | None = None) -> dict:
    """С чем запускается движок: порт браузера программы, как говорить с окном и где настройки.

    Папку настроек движок берёт у окна, а не ищет сам: exe одним файлом лежит на рабочем
    столе, а настройки — в папке бота (`install_home.app_home`).
    """
    env = dict(os.environ if base is None else base)
    env.update({embedded.BRIDGE_ENV: bridge.url, embedded.TOKEN_ENV: bridge.token,
                embedded.PARENT_ENV: str(os.getpid()), "CDP_PORT": str(cdp_port),
                "BROWSER_MODE": "attach", "PYTHONUTF8": "1"})
    if root is not None:
        env[HOME_ENV] = str(root)
    return env


def panel_address(root: Path) -> str:
    """Адрес страницы настроек, которую отдаёт движок."""
    raw = (os.environ.get("MENU_PORT") or "").strip()
    port = int(raw) if raw.isdigit() and int(raw) else DEFAULT_PORT
    key = stored_key(root / "menu_key.txt")
    return f"http://127.0.0.1:{port}/panel?key={key}"


def start_menu(root: Path, supervisor: Supervisor):
    """Меню с темами и «Настройками» — в окне программы, на своём сервере.

    Сервер живёт в процессе окна, а не движка: меню работает, даже пока движок
    перезапускается, а кнопки «Бот» перезапускают движок. Наружу (в туннель) этот
    сервер не виден — менять токен отсюда можно только на этом компьютере.
    Не поднялся — окно показывает старую панель движка.
    """
    from ..desktop import build_server  # noqa: PLC0415
    from .engine_control import EngineControl  # noqa: PLC0415

    try:
        server = build_server(root, bot=EngineControl(supervisor))
        server.start()
    except Exception as exc:  # noqa: BLE001 — без нового меню программа всё равно работает
        LOG.exception("Меню программы не поднялось: %s", exc)
        return None
    return server


def prepare_settings(root: Path) -> bool:
    """Настройки на месте: свои, из прошлой папки программы или из первого запуска."""
    if not (root / ".env").exists():
        old = previous(root)
        if old is not None:
            moved = move_in(old, root)
            LOG.info("Перенёс настройки из %s: %s", old, ", ".join(moved))
    if not (root / ".env").exists():
        from .first_run import run_first_setup  # noqa: PLC0415 — нужно только на новом компьютере

        if not run_first_setup(root):
            return False
    return load_env_file(root)


def enter(root: Path) -> None:
    """Папка бота — рабочая. На новом компьютере её ещё нет: создаём, а не падаем молча."""
    root.mkdir(parents=True, exist_ok=True)
    os.chdir(root)


def run() -> int:
    root = app_root()
    enter(root)
    setup_logging(root)
    home = browser_home()
    home.mkdir(parents=True, exist_ok=True)
    lock = home / LOCK_NAME
    claim = claim_single_instance(home)
    if claim is None:
        # Замок держит живая копия: файл с её адресом не устарел, упавшая замок отпускает сама.
        already_running(lock)
        LOG.info("Программа уже открыта — показал её окно")
        return 0

    _enable_sharp_text()
    _use_own_taskbar_icon()
    _tidy_old_unpacking()
    if not prepare_settings(root):
        LOG.error("Настройки не готовы — выхожу")
        return 2
    # Только теперь: отменённый первый запуск не должен оставить без старого бота.
    if not migrate.make_way(root, ask=_ask_to_stop_old_bot):
        LOG.info("Старый бот оставлен работать — программа не запускается")
        return 0

    bridge = Bridge()
    bridge.start()
    cdp_port = free_port(DEFAULT_CDP_PORT)
    lock.write_text(json.dumps({"bridge": bridge.url, "token": bridge.token,
                                "pid": os.getpid(), "at": time.time()}), encoding="utf-8")
    supervisor = Supervisor(engine_env(bridge=bridge, cdp_port=cdp_port, root=root),
                            root / "logs" / ENGINE_LOG)
    LOG.info("Запуск программы: папка %s, браузер %s, порт %s", root, home, cdp_port)
    menu = start_menu(root, supervisor)
    panel = menu.menu_url + "&app=1" if menu is not None else panel_address(root)
    try:
        return _run_window(root=root, home=home, cdp_port=cdp_port,
                           panel_url=panel, bridge=bridge, supervisor=supervisor)
    finally:
        if menu is not None:
            menu.stop()
        supervisor.stop()
        bridge.stop()
        lock.unlink(missing_ok=True)
        _close_leftover_browser(home)


def _run_window(**parts) -> int:
    """Окну нужен однопоточный STA-поток: так требует WinForms и WebView2."""
    import clr  # noqa: PLC0415

    clr.AddReference("System.Threading")
    from System.Threading import ApartmentState, Thread, ThreadStart  # noqa: PLC0415

    failure: list[BaseException] = []

    def work() -> None:
        try:
            from .window import Window  # noqa: PLC0415 — тянет за собой WinForms

            Window(**parts).run()
        except BaseException as exc:  # noqa: BLE001 — иначе поток умрёт без следа
            LOG.exception("Окно не поднялось: %s", exc)
            failure.append(exc)

    thread = Thread(ThreadStart(work))
    thread.SetApartmentState(ApartmentState.STA)
    thread.Start()
    thread.Join()
    if failure:
        _show_error(f"Окно программы не открылось:\n{failure[0]}\n\nПодробности: logs\\app.log")
        return 1
    return 0


def _tidy_old_unpacking() -> None:
    """Exe одним файлом: распаковки прошлых запусков, закрытых диспетчером задач, — прочь."""
    try:
        unpacked.tidy()
    except Exception as exc:  # noqa: BLE001 — уборка не должна мешать запуску
        LOG.warning("Распаковки прошлых запусков не убраны: %s", exc)


def _enable_sharp_text() -> None:
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError) as exc:
        LOG.debug("Чёткий текст не включился: %s", exc)


def _use_own_taskbar_icon() -> None:
    """Окно запускает pythonw.exe: без своего имени панель задач показала бы значок Python."""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except (AttributeError, OSError) as exc:
        LOG.debug("Свой значок на панели задач не включился: %s", exc)


def _ask_to_stop_old_bot() -> bool:
    answer = ctypes.windll.user32.MessageBoxW(None, OLD_BOT_QUESTION, APP_NAME,
                                              MB_YESNO | MB_ICONQUESTION)
    return answer == ID_YES


def _show_error(text: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, 0x10)
    except (AttributeError, OSError):
        print(text, file=sys.stderr)


def _close_leftover_browser(home: Path) -> None:
    """Вкладка, открытая движком через порт, держала бы браузер после выхода."""
    try:
        import psutil  # noqa: PLC0415
    except ImportError:
        return
    mark = str(home / "profile").lower()
    for process in psutil.process_iter(["name", "cmdline"]):
        try:
            if str(process.info.get("name") or "").lower() != "msedgewebview2.exe":
                continue
            if mark in " ".join(process.info.get("cmdline") or []).lower():
                process.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
            LOG.debug("Процесс браузера уже закрыт: %s", exc)

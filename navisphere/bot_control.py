"""Бот из окна Navisphere: работает ли он, запустить, остановить, перезапустить.

Окно запускает бота в фоне, без консоли: чёрное окно закрывали по ошибке, и поиск грузов
вставал. То, что бот печатает (например, «настройки неполные»), пишется в
`logs/bot-console.log` — по нему окно объясняет, почему бот остановился. Вручную бота
по-прежнему можно запустить в консоли через `NavisphereBot.cmd`.

Процессы бота ищутся только в своей папке и только по признакам бота: само окно
(«Navisphere Настройки.pyw») и чужие копии из других папок не трогаются.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Callable, Iterable

from .brand import APP_NAME, EXE_NAME
from .errors import ConfigError

LOG = logging.getLogger(__name__)

# Что в строке запуска выдаёт бота: .cmd/старый exe, `run_bot.py`, рабочий процесс,
# движок программы со встроенным браузером — и прежней сборки папкой, и exe одним файлом
# (само окно программы — не бот).
MARKS = ("navispherebot", "run_bot.py", "navisphere.launcher", "navisphere.exe --worker",
         EXE_NAME.lower() + " --worker")
ENTRY = "run_bot.py"
CONSOLE_LOG = "bot-console.log"
CONSOLE_LOG_LIMIT_BYTES = 1_000_000
REASON_LINES = 4
STOP_WAIT_SECONDS = 8


# У кого вообще бывает строка запуска бота: Python, консоль для NavisphereBot.cmd, exe
# программы. Строку запуска читаем только у них — у всех программ Windows это около секунды.
POSSIBLE_NAMES = ("py", "pyw", "cmd", "navispherebot", "navisphere", APP_NAME.lower())
SNAP_PROCESSES = 0x00000002           # TH32CS_SNAPPROCESS
INVALID_HANDLE = (1 << 64) - 1        # INVALID_HANDLE_VALUE у 64-битного Windows


def possible_bot(name: str) -> bool:
    stem = str(name or "").lower().removesuffix(".exe")
    return stem.startswith("python") or stem in POSSIBLE_NAMES


def running_names() -> list[tuple[int, str]]:
    """Все процессы: номер и имя exe. В Windows — одним снимком системы (миллисекунды);
    psutil открывает каждый процесс отдельно — около секунды на 400 процессов."""
    try:
        return _snapshot()
    except (AttributeError, OSError, ValueError) as exc:
        LOG.debug("Снимок процессов не вышел, читаю по одному: %s", exc)
    import psutil  # noqa: PLC0415

    listed = []
    for process in psutil.process_iter(["name"]):
        listed.append((process.pid, str(process.info.get("name") or "")))
    return listed


def _snapshot() -> list[tuple[int, str]]:
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = kernel.CreateToolhelp32Snapshot(SNAP_PROCESSES, 0)
    if not snap or snap == INVALID_HANDLE:
        raise OSError(ctypes.get_last_error(), "CreateToolhelp32Snapshot")
    entry = Entry()
    entry.dwSize = ctypes.sizeof(Entry)
    listed = []
    try:
        more = kernel.Process32FirstW(snap, ctypes.byref(entry))
        while more:
            listed.append((int(entry.th32ProcessID), entry.szExeFile))
            more = kernel.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snap)
    if not listed:
        raise OSError("снимок процессов пуст")
    return listed


def _possible_bots():
    """Процессы, которые могут быть ботом: открываем только их."""
    import psutil  # noqa: PLC0415

    for pid, name in running_names():
        if not possible_bot(name):
            continue
        try:
            yield psutil.Process(pid)
        except (psutil.Error, OSError):    # успел закрыться или системный
            continue


def bot_processes(root: Path, *, processes: Iterable | None = None) -> list:
    """Процессы бота из этой папки."""
    import psutil  # noqa: PLC0415

    folder = Path(root).resolve()
    found = []
    for process in (_possible_bots() if processes is None else processes):
        try:
            line = " ".join(process.cmdline()).lower()
            # Признак — в самой команде, а не в пути к папке бота: на новом компьютере
            # она ...\NavisphereBot\home и сама содержит «navispherebot».
            if not any(mark in line.replace(str(folder).lower(), "") for mark in MARKS):
                continue
            if str(folder).lower() not in line and Path(process.cwd()).resolve() != folder:
                continue
            found.append(process)
        except (psutil.Error, OSError):    # чужой системный процесс — не наш
            continue
    return found


def status(root: Path, status_path: Path) -> dict:
    """Работает ли бот и когда был последний цикл."""
    try:
        snapshot = json.loads(Path(status_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        snapshot = {}
    running = bool(bot_processes(root))
    return {"running": running, "last_cycle": snapshot.get("at"),
            "failed": list(snapshot.get("failed") or []), "now": time.time(),
            "reason": "" if running else _last_words(Path(root))}


def start(root: Path, *, processes: Iterable | None = None,
          launch: Callable[[Path], None] | None = None) -> None:
    """Запускает бота в фоне, без консоли."""
    if bot_processes(root, processes=processes):
        raise ConfigError("бот уже работает")
    if not (Path(root) / ENTRY).exists():
        raise ConfigError(f"нет {ENTRY} рядом с программой")
    (launch or _launch)(Path(root))


def stop(root: Path, *, processes: Iterable | None = None) -> int:
    """Останавливает бота целиком, с драйвером браузера. Возвращает, сколько процессов."""
    tree: list = []
    for process in bot_processes(root, processes=processes):
        for member in [process, *_children(process)]:
            if member not in tree:
                tree.append(member)
    for member in tree:
        _quietly(member.terminate)
    for member in _wait(tree):
        _quietly(member.kill)
    return len(tree)


def restart(root: Path) -> None:
    stop(root)
    start(root)


def open_folder(path: Path) -> None:
    """Открывает папку в Проводнике."""
    Path(path).mkdir(parents=True, exist_ok=True)
    os.startfile(str(path))  # noqa: S606 — своя папка, путь из белого списка


def _launch(root: Path) -> None:
    """Бот — отдельный процесс без окна: он живёт и после того, как окно закрыли."""
    log = root / "logs" / CONSOLE_LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.exists() and log.stat().st_size > CONSOLE_LOG_LIMIT_BYTES:
        log.unlink()
    with log.open("a", encoding="utf-8", errors="replace") as output:
        output.write(f"\n--- запуск бота {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        output.flush()
        subprocess.Popen([_python(), str(root / ENTRY)], cwd=str(root), stdout=output,
                         stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         env={**os.environ, "PYTHONUTF8": "1"},
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                         | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def _python() -> str:
    """Тот же Python, что у окна, но без своего окна: pythonw.exe рядом с python.exe."""
    import sys  # noqa: PLC0415

    current = Path(sys.executable)
    quiet = current.with_name("pythonw.exe")
    return str(quiet if quiet.exists() else current)


def _last_words(root: Path) -> str:
    """Последние строки, которые бот напечатал перед остановкой: там причина."""
    try:
        text = (root / "logs" / CONSOLE_LOG).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()
             and not line.startswith("--- запуск бота") and not set(line.strip()) <= set("=-")]
    return "\n".join(lines[-REASON_LINES:])[:400]


def _children(process) -> list:
    try:
        return list(process.children(recursive=True))
    except Exception:  # noqa: BLE001 — процесс уже ушёл
        return []


def _wait(processes: list) -> list:
    """Кто не ушёл сам за STOP_WAIT_SECONDS."""
    import psutil  # noqa: PLC0415

    _gone, alive = psutil.wait_procs(processes, timeout=STOP_WAIT_SECONDS)
    return list(alive)


def _quietly(action) -> None:
    try:
        action()
    except Exception:  # noqa: BLE001 — процесс уже завершился
        return

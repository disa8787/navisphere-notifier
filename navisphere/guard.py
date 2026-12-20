"""Сторож: exe запускает бота отдельным процессом и поднимает его, если тот упал.

Ночью 23.10.2026 на компьютере кончилась память (её съела игра): Windows не дал
боту запустить процесс, Chrome бота упал, а следом аварийно закрылся и сам бот —
и до утра никто его не поднял. Теперь exe — маленький сторож: он почти не ест
память, ждёт рабочий процесс и, если тот умер не по своей воле, через полминуты
запускает его снова. Рабочий процесс при старте пишет в Telegram, что перезапустился
и почему.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

WORKER_FLAG = "--worker"
RESTARTED_ENV = "NAVISPHERE_RESTARTED"
NO_GUARD_ENV = "NAVISPHERE_NO_GUARD"

# С этими кодами рабочий процесс выходит сознательно — перезапуск не поможет.
EXIT_OK = 0
EXIT_SETUP = 2              # настройки неполные: человек должен поправить
EXIT_MANUAL = 75            # нужен человек: вход, капча
EXIT_BUSY = 76              # этот бот уже работает в другой копии (`single_bot`)
STATUS_CONTROL_C_EXIT = 0xC000013A   # окно закрыли или Ctrl+C
STOP_CODES = {EXIT_OK, EXIT_SETUP, EXIT_MANUAL, EXIT_BUSY, STATUS_CONTROL_C_EXIT}

RESTART_DELAY_SECONDS = 30
CRASH_WINDOW_SECONDS = 15 * 60
MAX_CRASHES = 5

# Как Windows сообщает об аварийном выходе — по-человечески.
KNOWN_CODES = {
    1: "непредвиденная ошибка",
    3: "аварийное закрытие Python — чаще всего от нехватки памяти",
    0xC0000005: "сбой доступа к памяти",
    0xC0000017: "не хватило памяти",
    0xC0000409: "аварийное закрытие",
    0xC00000FD: "переполнение стека",
}


def enabled(argv: list[str] | None = None) -> bool:
    """Сторож нужен только exe, запущенному человеком, — не рабочему процессу."""
    args = sys.argv[1:] if argv is None else argv
    return WORKER_FLAG not in args and not os.environ.get(NO_GUARD_ENV)


def is_worker(argv: list[str] | None = None) -> bool:
    return WORKER_FLAG in (sys.argv[1:] if argv is None else argv)


def worker_command() -> list[str]:
    """Как запустить тот же бот рабочим процессом."""
    if getattr(sys, "frozen", False):
        return [sys.executable, WORKER_FLAG]
    return [sys.executable, "-c",
            "import sys; from navisphere.launcher import main; sys.exit(main())", WORKER_FLAG]


def describe(code: int) -> str:
    """«код 3: аварийное закрытие Python — чаще всего от нехватки памяти»."""
    unsigned = code & 0xFFFFFFFF
    shown = f"0x{unsigned:08X}" if unsigned > 0xFFFF else str(code)
    reason = KNOWN_CODES.get(unsigned)
    return f"код {shown}: {reason}" if reason else f"код {shown}"


def supervise(*, run: Callable[..., int] | None = None,
              sleep: Callable[[float], None] = time.sleep,
              say: Callable[[str], None] = print,
              now: Callable[[], float] = time.monotonic) -> int:
    """Держит бота запущенным. Возвращает код, с которым всё закончилось."""
    run = run or _run_worker
    crashes: list[float] = []
    note = ""
    while True:
        env = dict(os.environ)
        env.pop(RESTARTED_ENV, None)
        if note:
            env[RESTARTED_ENV] = note
        try:
            code = run(worker_command(), env=env)
        except KeyboardInterrupt:
            return EXIT_OK
        if (code & 0xFFFFFFFF) in STOP_CODES:
            return code
        moment = now()
        crashes = [when for when in crashes if moment - when < CRASH_WINDOW_SECONDS] + [moment]
        note = describe(code)
        if len(crashes) > MAX_CRASHES:
            say(f"\nБот падает слишком часто ({len(crashes)} раз за "
                f"{CRASH_WINDOW_SECONDS // 60} мин, последний — {note}). Останавливаюсь: "
                "посмотрите журнал logs\\navisphere.log или пришлите его.")
            return code
        say(f"\nБот остановился с ошибкой ({note}). Перезапускаю через "
            f"{RESTART_DELAY_SECONDS} с — окно не закрывайте.")
        try:
            sleep(RESTART_DELAY_SECONDS)
        except KeyboardInterrupt:
            return EXIT_OK


def _run_worker(command: list[str], *, env: dict) -> int:
    root = Path(__file__).resolve().parents[1]
    if not getattr(sys, "frozen", False):
        env = {**env, "PYTHONPATH": os.pathsep.join(filter(None, [str(root),
                                                                   env.get("PYTHONPATH")]))}
    return subprocess.call(command, env=env)

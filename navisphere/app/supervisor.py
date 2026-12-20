"""Движок бота работает отдельным процессом, а окно за ним присматривает.

Окно не падает вместе с движком: браузер и входы остаются на месте, а движок через
полминуты поднимается снова и подключается к тому же браузеру. Окну есть где показать
человеку, что происходит, поэтому движок не сдаётся и после череды падений — только
ждёт дольше. Не запускается он лишь при неполных настройках: там нужен человек.
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from .. import guard

LOG = logging.getLogger(__name__)

RESTART_DELAY_SECONDS = 30
# Работает другая копия бота — это не сбой: проверяем, не закрылась ли она, раз в полминуты.
BUSY_DELAY_SECONDS = 30
BUSY_NOTE = ("работает другая копия бота (окно настроек или консоль) — закройте её, "
             "движок программы запустится сам")
LONG_DELAY_SECONDS = 300
CONSOLE_LOG_LIMIT_BYTES = 2_000_000
STARTING, RUNNING, WAITING, NEEDS_SETUP, STOPPED = ("starting", "running", "waiting",
                                                    "setup", "stopped")


@dataclass(frozen=True)
class EngineState:
    state: str
    note: str = ""


class Supervisor:
    def __init__(self, env: Mapping[str, str], log_path: Path, *,
                 on_state: Callable[[EngineState], None] = lambda _state: None,
                 spawn: Callable | None = None, wait: Callable[[float], bool] | None = None,
                 now: Callable[[], float] = time.monotonic) -> None:
        self.env = dict(env)
        self.log_path = Path(log_path)
        self.on_state = on_state
        self.state = EngineState(STARTING)
        self._spawn = spawn or self._start_process
        self._stop = threading.Event()
        # Будит паузу между перезапусками: окно закрыли или попросили перезапустить сейчас.
        self._wake = threading.Event()
        self._restarting = threading.Event()
        self._wait = wait or self._sleep
        self._now = now
        self._process = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name="engine-supervisor", daemon=True)
        self._thread.start()

    def run(self) -> None:
        """Держит движок запущенным, пока окно открыто."""
        crashes: list[float] = []
        note = ""
        while not self._stop.is_set():
            self._tell(EngineState(STARTING, note))
            env = dict(self.env)
            env.pop(guard.RESTARTED_ENV, None)
            if note:
                env[guard.RESTARTED_ENV] = note
            self._restarting.clear()
            try:
                process = self._spawn(env)
            except OSError as exc:
                # Антивирус, нет прав на папку: окно должно это показать, а не молчать.
                LOG.error("Движок не запустился: %s", exc)
                note = f"не запустился: {str(exc).splitlines()[0][:120]}"
                self._tell(EngineState(WAITING, f"движок {note}"))
                if self._wait(RESTART_DELAY_SECONDS):
                    break
                continue
            self._process = process
            if self._stop.is_set():         # окно закрыли, пока движок стартовал
                _kill_tree(process)
                break
            self._tell(EngineState(RUNNING))
            code = process.wait()
            if self._stop.is_set():
                break
            if self._restarting.is_set():
                # Перезапуск по кнопке в меню — не сбой: сразу и без «перезапустился после сбоя».
                LOG.info("Движок перезапущен по просьбе из меню")
                note = ""
                continue
            if (code & 0xFFFFFFFF) == guard.EXIT_SETUP:
                self._tell(EngineState(NEEDS_SETUP, "настройки неполные — см. журнал"))
                return
            if (code & 0xFFFFFFFF) == guard.EXIT_BUSY:
                LOG.warning("Движок не запущен: %s", BUSY_NOTE)
                self._tell(EngineState(WAITING, BUSY_NOTE))
                note = ""
                if self._wait(BUSY_DELAY_SECONDS):
                    break
                continue
            note = guard.describe(code)
            moment = self._now()
            crashes = [when for when in crashes
                       if moment - when < guard.CRASH_WINDOW_SECONDS] + [moment]
            delay = (LONG_DELAY_SECONDS if len(crashes) > guard.MAX_CRASHES
                     else RESTART_DELAY_SECONDS)
            LOG.warning("Движок остановился (%s) — запущу снова через %s с", note, delay)
            self._tell(EngineState(WAITING, f"движок остановился ({note}), перезапуск "
                                               f"через {delay} с"))
            if self._wait(delay):
                break
        self._tell(EngineState(STOPPED))

    def restart(self) -> None:
        """Перезапустить движок сейчас: настройки из .env он читает только при запуске."""
        if self._stop.is_set():
            return
        if self._thread is not None and not self._thread.is_alive():
            # Движок ждал настроек и присмотр закончился: человек их заполнил — запускаем снова.
            self.start()
            return
        self._restarting.set()
        self._wake.set()
        process = self._process
        if process is not None:
            _kill_tree(process)

    def _tell(self, state: EngineState) -> None:
        self.state = state
        self.on_state(state)

    def _sleep(self, seconds: float) -> bool:
        """Пауза до перезапуска. True — окно закрывают, перезапускать не надо."""
        self._wake.wait(seconds)
        self._wake.clear()
        return self._stop.is_set()

    def stop(self) -> None:
        """Окно закрывается: останавливаем движок вместе с его дочерними процессами."""
        self._stop.set()
        self._wake.set()
        process, self._process = self._process, None
        if process is not None:
            _kill_tree(process)
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _start_process(self, env: Mapping[str, str]):
        command = guard.worker_command()
        root = Path(__file__).resolve().parents[2]
        full = dict(env)
        if not guard_frozen():
            full["PYTHONPATH"] = os.pathsep.join(filter(None, [str(root), full.get("PYTHONPATH")]))
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        # Что движок напечатает мимо журнала (падение Python, например), — в свой файл:
        # дописываем, иначе перезапуск стирал бы как раз то, что объясняет падение.
        if self.log_path.exists() and self.log_path.stat().st_size > CONSOLE_LOG_LIMIT_BYTES:
            self.log_path.unlink()
        with self.log_path.open("a", encoding="utf-8", errors="replace") as output:
            output.write(f"\n--- запуск движка {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
            output.flush()
            return subprocess.Popen(command, env=full, stdout=output, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, cwd=str(self.log_path.parents[1]),
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def guard_frozen() -> bool:
    import sys  # noqa: PLC0415

    return bool(getattr(sys, "frozen", False))


def _kill_tree(process) -> None:
    pid = getattr(process, "pid", None)
    if pid is None:
        return                  # psutil.Process(None) — это сама программа, её не трогаем
    try:
        import psutil  # noqa: PLC0415

        parent = psutil.Process(pid)
        children = parent.children(recursive=True)
        for item in [parent, *children]:
            try:
                item.terminate()
            except psutil.NoSuchProcess:
                pass
        psutil.wait_procs([parent, *children], timeout=5)
    except Exception as exc:  # noqa: BLE001 — процесс мог уже выйти сам
        LOG.debug("Движок остановился с шумом: %s", exc)
        try:
            process.kill()
        except Exception as inner:  # noqa: BLE001
            LOG.debug("Движок уже не работает: %s", inner)

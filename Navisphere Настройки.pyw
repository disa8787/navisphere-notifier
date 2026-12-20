#! python3.11
"""Navisphere — окно на компьютере: меню бота (грузы, маршруты, биржи, правила, G-chat)
и настройки подключений с управлением ботом. Двойной щелчок — откроется окно, без консоли."""

import ctypes
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.chdir(HERE)
sys.path.insert(0, str(HERE))

try:
    from navisphere.desktop import main

    code = main()
except Exception as exc:  # noqa: BLE001 — консоли нет: иначе человек не увидит причину
    ctypes.windll.user32.MessageBoxW(None, f"Окно Navisphere не открылось:\n{exc}", "Navisphere", 0x10)
    code = 1
sys.exit(code)

#! python3.11
"""Запуск программы двойным щелчком: только окно, без консоли и без отдельного exe.

Это обычный код из этой папки, его выполняет подписанный pythonw.exe из установленного Python.
Первая строка выбирает версию: пакеты программы стоят в Python 3.11.
"""

import ctypes
import os
import sys
from pathlib import Path

ERROR_ICON = 0x10

os.chdir(Path(__file__).resolve().parent)  # настройки и журналы лежат рядом с этим файлом

try:
    from run_app import main

    code = main()
except Exception as exc:  # noqa: BLE001 — консоли нет: иначе человек не увидит причину
    ctypes.windll.user32.MessageBoxW(None, f"Программа не запустилась:\n{exc}", "Navisphere",
                                     ERROR_ICON)
    code = 1
sys.exit(code)

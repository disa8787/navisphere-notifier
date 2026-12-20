"""Где что лежит у программы.

Настройки бота (.env, search.json, память о грузах) — в папке бота: у программы одним файлом
это прежняя папка бота, а не рабочий стол, где лежит exe (`install_home.app_home`). Профиль
браузера — в отдельной папке Windows: входы переживают обновление программы и даже её
распаковку в другую папку.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

from ..install_home import app_home

HOME_ENV = "NAVISPHERE_BROWSER_HOME"
DEFAULT_CDP_PORT = 9223


def app_root() -> Path:
    """Папка с настройками бота — та же, что у движка (`install_home.app_home`)."""
    return app_home()


def browser_home() -> Path:
    override = os.environ.get(HOME_ENV)
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "NavisphereBot" / "browser"


def bundled(*parts: str) -> Path:
    """Файл, который едет внутри программы."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)).joinpath(*parts)
    return Path(__file__).resolve().parents[2].joinpath(*parts)


def webview_lib() -> Path:
    """Библиотеки WebView2: в собранной программе — внутри неё, при разработке — из pywebview."""
    if getattr(sys, "frozen", False):
        return bundled("webview_lib")
    spec = importlib.util.find_spec("webview")
    if spec is None or not spec.origin:
        raise RuntimeError("Нет пакета pywebview: pip install -r requirements.txt")
    return Path(spec.origin).parent / "lib"

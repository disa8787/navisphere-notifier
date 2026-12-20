"""Файлы расширения «109 Bot → Google Chat» для обычного браузера человека.

Бот при запуске кладёт их в папку `gchat-extension` рядом с собой (с адресом и
ключом своего моста). Человек один раз загружает папку в Chrome или Edge:
«Расширения» → «Режим разработчика» → «Загрузить распакованное». Дальше
расширение само держит связь с ботом, держит открытыми чаты брокеров и пишет в них.
"""

from __future__ import annotations

import json
from pathlib import Path

from .brand import APP_NAME
from .gchat_background import BACKGROUND_JS, CHAT_JS
from .gchat_popup import POPUP_HTML, POPUP_JS

FOLDER = "gchat-extension"
VERSION = "1.4.1"
# Под этим именем расширение видно в браузере — тем же, что и сама программа.
NAME = f"{APP_NAME} → Google Chat"

MANIFEST = {
    "manifest_version": 3,
    "name": NAME,
    "version": VERSION,
    "description": f"По кнопке под грузом в Telegram ({APP_NAME}) пишет его номер в ваш "
                   "открытый Google Chat. Работает только с ботом на этом компьютере.",
    "background": {"service_worker": "background.js"},
    # Значок в панели браузера: чей это чат и автоотправка.
    "action": {"default_title": NAME, "default_popup": "popup.html"},
    # debugger — печатать и жать Enter так же, как клавиатура: Google Chat
    # «ненастоящие» нажатия из скрипта страницы не принимает.
    "permissions": ["alarms", "scripting", "debugger"],
    "host_permissions": ["https://chat.google.com/*", "https://mail.google.com/*",
                         "http://127.0.0.1/*"],
}

README = f"""{NAME}
{"=" * len(NAME)}

Это расширение пишет номер груза в ваш Google Chat, когда вы жмёте кнопку
«💬 В G-chat» под грузом в Telegram-боте. Пишет из вашего обычного браузера,
от вашего имени — бот к вашему Google доступа не получает.

Как поставить (один раз), Chrome или Edge:
1. Откройте chrome://extensions (в Edge — edge://extensions).
2. Включите «Режим разработчика».
3. «Загрузить распакованное» → выберите эту папку.

Как сказать, какой чат чей:
откройте чат с брокером, нажмите на значок расширения и выберите брокера — его
грузы пойдут сюда. То же можно сделать в меню бота, на вкладке «G-chat».

Держите браузер открытым и войдите в нём в Google. Чаты выбранных брокеров
расширение держит открытыми в своих фоновых вкладках — поэтому номер уходит
сразу, а то, что пишете вы, оно не трогает.
Когда оно пишет, браузер сверху ненадолго показывает полоску про отладку: так
расширение печатает. Нажимать в ней ничего не нужно.
Файлы этой папки создаёт бот — не меняйте их и не пересылайте: в них ключ.
"""


def write_extension(app_dir: Path, *, port: int, key: str) -> Path:
    """Кладёт (или обновляет) файлы расширения. Возвращает папку."""
    folder = Path(app_dir) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    files = {
        "manifest.json": json.dumps(MANIFEST, ensure_ascii=False, indent=2) + "\n",
        "background.js": BACKGROUND_JS,
        "chat.js": CHAT_JS,
        "popup.html": POPUP_HTML,
        "popup.js": POPUP_JS,
        "config.js": "// Адрес и ключ моста бота. Создаётся ботом.\n"
                     f"self.NAVISPHERE = {json.dumps({'port': int(port), 'key': key})};\n",
        "README.txt": README,
    }
    for name, content in files.items():
        target = folder / name
        try:
            if target.read_text(encoding="utf-8") == content:
                continue
        except OSError:
            pass
        target.write_text(content, encoding="utf-8")
    return folder

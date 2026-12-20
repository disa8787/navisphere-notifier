"""Chrome бота закрылся или завис — бот лечит его сам и продолжает работать.

Раньше закрытый Chrome принимался за «нужен вход» и бот останавливался насовсем,
а зависшая вкладка стоила каждому циклу трёх минут ожидания. Лечение идёт от
мягкого к жёсткому:

1. Chrome закрыт — открываем его снова (вход хранится в профиле бота).
2. Chrome завис — закрываем зависшие вкладки бирж (бот откроет их заново).
   Чужие зависшие вкладки не трогаем, а называем человеку.
3. Не помогло — перезапускаем Chrome бота: сначала просим закрыться самого,
   вкладки прошлого сеанса возвращаются. Только если на порту именно наш профиль.

Про каждое действие — одно сообщение в чат, без повторов каждый цикл.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable

from . import embedded
from .browser import (close_tab, find_chrome, launch_chrome, restart_own_chrome,
                      stuck_tabs, cdp_version)
from .errors import BrowserStuck, BrowserUnavailable, ConfigError, NotifierError

LOG = logging.getLogger(__name__)

BLANK = ("", "about:blank", "chrome://newtab/", "chrome://new-tab-page/")
CHROME_BOOT_SECONDS = 30


@dataclass
class BrowserDoctor:
    """Лечит Chrome бота. Действия подменяются в тестах."""

    config: object
    notifier: object
    sites: Callable[[], object]
    stuck_tabs: Callable | None = None
    close_tab: Callable | None = None
    launch: Callable[[], bool] | None = None
    restart: Callable[[], bool] | None = None
    strikes: int = 0
    _said: set = field(default_factory=set)

    def __post_init__(self) -> None:
        port = self.config.cdp_port
        self.stuck_tabs = self.stuck_tabs or stuck_tabs
        self.close_tab = self.close_tab or close_tab
        self.launch = self.launch or (lambda: _launch(self.config))
        self.restart = self.restart or (lambda: _restart(self.config))
        self._port = port

    def healthy(self) -> None:
        """Цикл прошёл — лечение начинается с начала, сказанное можно повторить."""
        self.strikes = 0
        self._said.clear()

    def treat(self, problem: NotifierError) -> None:
        """Одна попытка лечения. Ошибки самого лечения цикл не роняют."""
        self.strikes += 1
        try:
            if isinstance(problem, BrowserUnavailable):
                self._reopen()
            elif isinstance(problem, BrowserStuck):
                self._unfreeze()
        except Exception as exc:  # noqa: BLE001 — лечение не должно ронять бота
            LOG.error("Chrome вылечить не вышло: %s", exc)

    def emergency(self) -> None:
        """Цикл завис посреди чтения: перезапуск Chrome обрывает зависшее ожидание."""
        LOG.error("Цикл завис — перезапускаю Chrome бота")
        try:
            restarted = self.restart()
        except Exception as exc:  # noqa: BLE001 — сторож должен жить дальше
            LOG.error("Chrome не перезапустился: %s", exc)
            restarted = False
        if restarted:
            self._say("emergency", f"🔄 Поиск завис дольше 8 минут — перезапустил {_browser()}, "
                                   "работа продолжается.")
        else:
            self._say("emergency_failed", "⚠️ Поиск завис, а перезапустить браузер сам я не "
                                          f"смог. {_close_advice()}")

    # ---------------------------------------------------------------- шаги

    def _reopen(self) -> None:
        LOG.warning("Chrome бота не отвечает — открываю его снова")
        if self.launch():
            self._say("reopened", f"🔄 {_browser().capitalize()} был закрыт — открыл его снова. "
                                  "Если какая-то биржа попросит войти, бот напишет.")
        else:
            self._say("no_chrome", f"⚠️ {_browser().capitalize()} не открывается. Откройте "
                                   "программу заново или перезагрузите компьютер.")

    def _unfreeze(self) -> None:
        # В программе вкладки принадлежат окну: зависшую закрывать некому — перезапуск.
        if self.strikes == 1 and not embedded.active():
            frozen = self.stuck_tabs(self._port)
            ours = [tab for tab in frozen if self._is_ours(tab)]
            foreign = [tab for tab in frozen if not self._is_ours(tab)]
            for tab in ours:
                LOG.warning("Закрываю зависшую вкладку: %s", str(tab.get("url"))[:100])
                self.close_tab(self._port, str(tab.get("id")))
            if foreign:
                names = ", ".join(f"«{str(tab.get('title') or tab.get('url'))[:40]}»"
                                  for tab in foreign)
                self._say("foreign", f"⚠️ В Chrome бота зависла вкладка {names} — из-за неё бот "
                                     "не может читать биржи. Закройте её, пожалуйста.")
            return
        LOG.warning("Chrome бота всё ещё висит — перезапускаю его")
        if self.restart():
            self._say("restarted", f"🔄 {_browser().capitalize()} завис — перезапустил его. "
                                   "Вкладки и вход сохраняются; если биржа попросит войти, бот "
                                   "напишет.")
            self.strikes = 0
        else:
            self._say("cant_restart", f"⚠️ {_browser().capitalize()} завис, а перезапустить его "
                                      f"сам я не могу. {_close_advice()}")

    def _is_ours(self, tab: dict) -> bool:
        url = str(tab.get("url") or "")
        if url in BLANK:
            return True
        for source in getattr(self.sites(), "sources", ()) or ():
            marks = [mark for mark in (source.url_match,
                                       getattr(source.login, "page_match", "")) if mark]
            if any(mark in url for mark in marks):
                return True
        return False

    def _say(self, topic: str, text: str) -> None:
        if topic in self._said:
            return
        self._said.add(topic)
        try:
            self.notifier.send(text)
        except Exception as exc:  # noqa: BLE001 — чат недоступен, лечим молча
            LOG.debug("Про Chrome не написали: %s", exc)


def _browser() -> str:
    """Как назвать браузер в сообщении."""
    return "браузер программы" if embedded.active() else "Chrome бота"


def _close_advice() -> str:
    return ("Закройте программу и откройте её заново." if embedded.active()
            else "Закройте Chrome бота — я открою его заново.")


def _launch(config) -> bool:
    import time

    if embedded.active():
        return embedded.restart_browser()
    try:
        chrome = find_chrome(config.chrome_path)
    except ConfigError as exc:
        LOG.error("%s", exc)
        return False
    launch_chrome(chrome, config.chrome_profile_dir, config.cdp_port, config.login_url,
                  restore=True)
    deadline = time.monotonic() + CHROME_BOOT_SECONDS
    while time.monotonic() < deadline:
        if cdp_version(config.cdp_port):
            return True
        time.sleep(1)
    return False


def _restart(config) -> bool:
    if embedded.active():
        return embedded.restart_browser()
    try:
        chrome = find_chrome(config.chrome_path)
    except ConfigError as exc:
        LOG.error("%s", exc)
        return False
    return restart_own_chrome(config.cdp_port, config.chrome_profile_dir, chrome,
                              config.login_url)

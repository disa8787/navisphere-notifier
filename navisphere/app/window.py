"""Окно программы: панель сверху, под ней страница настроек или вкладки браузера.

Браузер — WebView2 (движок Edge): он уже есть в Windows и обновляется сам. Вкладки бирж
и вкладки человека живут в одном профиле с отладочным портом — к нему подключается движок
бота. Верхняя панель и страница настроек — отдельный профиль: движок их не видит, и
перезапуск браузера их не трогает.

Здесь только связка с окном: логика — в соседних модулях, где её видно в тестах.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import socket
import time
from pathlib import Path
from urllib.parse import urlsplit

import clr

from . import recovery, shell_ui, tab_sleep, tabs_model
from .bridge import Bridge
from .cookies import KEEP_DAYS, SessionCookieKeeper
from .desktop_alerts import FeedTail, alert_of
from .history_store import History
from .login_alerts import LoginAlerts, items_of
from .login_tabs import home_of, to_return
from .paths import bundled, webview_lib
from .status_line import describe
from .supervisor import EngineState, STARTING, Supervisor
from .. import env_settings
from ..brand import APP_NAME
from ..loads_feed import FEED_NAME
from ..login_pages import looks_like_login
from ..route_ops import read_config
from ..status import load_status

LOG = logging.getLogger(__name__)

clr.AddReference("System.Windows.Forms")
clr.AddReference("System.Drawing")
clr.AddReference(str(webview_lib() / "Microsoft.Web.WebView2.Core.dll"))
clr.AddReference(str(webview_lib() / "Microsoft.Web.WebView2.WinForms.dll"))

import System.Windows.Forms as WinForms  # noqa: E402
from System import Action, DateTime  # noqa: E402
from System.Drawing import Color, Icon, SystemIcons  # noqa: E402
from Microsoft.Web.WebView2.Core import (  # noqa: E402
    CoreWebView2BrowsingDataKinds, CoreWebView2MemoryUsageTargetLevel)
from Microsoft.Web.WebView2.WinForms import CoreWebView2CreationProperties, WebView2  # noqa: E402

UI_DEBUG_ENV = "NAVISPHERE_UI_DEBUG_PORT"
TICK_MS = 100
STATUS_EVERY_SECONDS = 2.0
BOARDS_EVERY_SECONDS = 5.0
PANEL_RETRY_SECONDS = 3.0
BROWSER_RESTART_DELAY_SECONDS = 3.0
BROWSER_EXIT_WAIT_SECONDS = 15.0
# Вкладка направления, загруженная раньше этого, перезагружается, когда её открывают. Обычно
# до этого не доходит: скрытые вкладки освежаются в фоне (30.11: «пустые / долго грузятся»).
LANE_FRESH_SECONDS = 300.0
# Скрытую вкладку направления освежаем в фоне, когда она старше этого; по одной за раз.
LANE_REFRESH_SECONDS = 180.0
REFRESH_GAP_SECONDS = 10.0
# Вкладки направлений грузятся следом за биржами по одной, а не все разом.
PRELOAD_GAP_SECONDS = 2.0
# Как часто искать вкладки, оставшиеся на странице входа у вошедших бирж (login_tabs).
LOGIN_TABS_EVERY_SECONDS = 30.0
# Биржа ждёт код или вход — как часто смотреть и сколько держать уведомление.
LOGIN_CHECK_SECONDS = 2.0
LOGIN_ALERT_SHOW_MS = 15000
VIEW_RETRY_SECONDS = 5.0
TABS_SAVE_SECONDS = 15.0
# Как часто проверять, не пора ли усыпить давно не открытые вкладки (tab_sleep).
SLEEP_CHECK_SECONDS = 15.0
# Как часто смотреть, не пришли ли грузы для уведомления на компьютере. Проверка — один
# stat ленты; раз в секунду уведомление опаздывало в среднем на полсекунды (10.12).
ALERT_EVERY_SECONDS = 0.2
ALERT_SHOW_MS = 8000
TOP_HEIGHT = 46
TABS_HEIGHT = 36
BROWSER_FLAGS = ("--disable-background-timer-throttling --disable-renderer-backgrounding "
                 "--disable-backgrounding-occluded-windows")
BACKGROUND = Color.FromArgb(18, 20, 26)
PANEL_MODE, BROWSER_MODE = "panel", "browser"


def guarded(handler):
    """Исключение в обработчике события — строка в журнале, а не падение окна."""
    @functools.wraps(handler)
    def wrapper(*args):
        try:
            return handler(*args)
        except Exception as exc:  # noqa: BLE001 — окно должно жить дальше
            LOG.exception("Обработчик %s: %s", handler.__name__, exc)
            return None
    return wrapper


class Window:
    def __init__(self, *, root: Path, home: Path, cdp_port: int, panel_url: str, bridge: Bridge,
                 supervisor: Supervisor) -> None:
        self.root, self.home = root, home
        self.cdp_port = cdp_port
        self.panel_url = panel_url
        self.bridge = bridge
        self.supervisor = supervisor
        self.search_path = recovery.search_path(root)
        self.setting_up = not self.search_path.is_file()
        self.suggested = recovery.candidate(root, self.search_path) if self.setting_up else None
        self.status_path = root / "status.json"
        self.tabs_path = home / "tabs.json"
        self.history = History(home / "history.jsonl")
        self.tabs = tabs_model.load(self.tabs_path)
        self.mode = PANEL_MODE
        self.views: dict[str, object] = {}
        self.engine = EngineState(STARTING)
        self.quitting = False
        self.dirty = True
        self._boards: list[tabs_model.BoardPage] = []
        # Когда вкладка в последний раз загрузилась: вкладку направления освежаем при показе.
        self._loaded_at: dict[str, float] = {}
        self._boards_stamp = 0.0
        self._boards_at = 0.0
        self._status_at = 0.0
        self._panel_ok = False
        self._panel_tried = 0.0
        self._restart_at = 0.0
        self._retry_views_at = 0.0
        self._tabs_saved = ""
        self._tabs_saved_at = 0.0
        # Экономия памяти: когда вкладку в последний раз видели и через сколько усыплять.
        self._seen_at: dict[str, float] = {}
        self._sleep_checked = 0.0
        self._sleep_minutes = float(tab_sleep.DEFAULT_MINUTES)
        self._env_stamp: float | None = None
        # Уведомления о грузах на компьютере: новые строки ленты присланных.
        self.alerts = FeedTail(self.status_path.with_name(FEED_NAME))
        self._alert_url = ""
        self._alerts_at = 0.0
        self._told_about_tray = False
        # «Нужен код»: какую биржу открыть по нажатию на уведомление и на каком сайте её вход.
        self.login_alerts = LoginAlerts()
        self._alert_board = ""
        self._alert_host = ""
        self._login_checked = 0.0
        # Вкладки направлений, ждущие загрузки, и такт фонового освежения.
        self._preload: list[str] = []
        self._preload_at = 0.0
        self._refreshed_at = 0.0
        # Вкладки, возвращённые со страницы входа: когда (time.time) — не дёргать каждый такт.
        self._returned: dict[str, float] = {}
        self._login_tabs_at = 0.0
        self.keeper = SessionCookieKeeper(self._cookie_manager,
                                          lambda: DateTime.Now.AddDays(KEEP_DAYS))
        self._build()

    # ------------------------------------------------------------- сборка окна

    def _build(self) -> None:
        form = WinForms.Form()
        self.form = form
        form.Text = APP_NAME
        form.StartPosition = WinForms.FormStartPosition.CenterScreen
        form.BackColor = BACKGROUND
        self.scale = max(1.0, form.DeviceDpi / 96.0)
        form.Width, form.Height = self._px(1400), self._px(900)
        icon_path = bundled("assets", "navisphere.ico")
        icon = Icon(str(icon_path)) if icon_path.exists() else SystemIcons.Application
        form.Icon = icon

        self.stack = WinForms.Panel()
        self.stack.Dock = WinForms.DockStyle.Fill
        self.stack.BackColor = BACKGROUND
        form.Controls.Add(self.stack)

        self.shell = self._ui_view(self._shell_ready, self._shell_message)
        self.shell.Dock = WinForms.DockStyle.Top
        self.shell.Height = self._px(TOP_HEIGHT)
        form.Controls.Add(self.shell)

        self.panel = self._ui_view(self._panel_ready, self._panel_message)
        self.panel.Dock = WinForms.DockStyle.Fill
        self.stack.Controls.Add(self.panel)

        self._build_tray(icon)
        if not self.setting_up:
            self._load_boards()
        self.tabs.ensure_boards(self._boards)
        self.tabs.ensure_lanes(self._boards)
        # Сразу — вкладки бирж; вкладки направлений следом по одной (если сна нет).
        for tab in tab_sleep.wanted_at_start(self.tabs):
            self._make_view(tab)
        self._read_sleep_setting()
        self._queue_preload()
        self._show_active()

        form.FormClosing += self._on_closing
        self.timer = WinForms.Timer()
        self.timer.Interval = TICK_MS
        self.timer.Tick += self._tick
        self.timer.Start()

    def _build_tray(self, icon) -> None:
        menu = WinForms.ContextMenuStrip()
        menu.Items.Add("Открыть").Click += lambda _s, _a: self.show()
        menu.Items.Add("Выход").Click += lambda _s, _a: self.quit()
        self.tray = WinForms.NotifyIcon()
        self.tray.Icon = icon
        self.tray.Text = APP_NAME
        self.tray.ContextMenuStrip = menu
        self.tray.Visible = True
        self.tray.DoubleClick += lambda _s, _a: self.show()
        self.tray.BalloonTipClicked += lambda _s, _a: self._open_alert()

    def _px(self, value: float) -> int:
        return int(value * self.scale)

    def _ui_view(self, ready, message):
        view = WebView2()
        props = CoreWebView2CreationProperties()
        props.UserDataFolder = str(self.home / "ui")
        debug_port = os.environ.get(UI_DEBUG_ENV)
        if debug_port:                  # только для проверок: в обычной работе порта нет
            props.AdditionalBrowserArguments = f"--remote-debugging-port={debug_port} {BROWSER_FLAGS}"
        view.CreationProperties = props

        def initialized(sender, args):
            if not args.IsSuccess:
                LOG.error("Панель окна не поднялась: %s", args.InitializationException)
                return
            settings = sender.CoreWebView2.Settings
            settings.AreDefaultContextMenusEnabled = False
            settings.IsStatusBarEnabled = False
            settings.AreDevToolsEnabled = False
            sender.CoreWebView2.WebMessageReceived += message
            ready(sender)

        view.CoreWebView2InitializationCompleted += initialized
        view.EnsureCoreWebView2Async(None)
        return view

    def _shell_ready(self, sender) -> None:
        sender.CoreWebView2.NavigateToString(shell_ui.PAGE)

    def _panel_ready(self, sender) -> None:
        core = sender.CoreWebView2
        core.NavigationStarting += self._panel_navigation
        core.NavigationCompleted += self._panel_loaded
        core.NewWindowRequested += self._panel_new_window
        core.NavigateToString(recovery.PAGE if self.setting_up else shell_ui.OFFLINE)

    # ------------------------------------------------------------- вкладки

    def _make_view(self, tab: tabs_model.Tab, *, popup=None):
        """WebView2 вкладки. `popup` — окно, которое попросила сама страница (вход и т. п.)."""
        if self._restart_at or tab.id in self.views:
            return self.views.get(tab.id)   # после перезапуска вкладку создаст его конец
        view = WebView2()
        props = CoreWebView2CreationProperties()
        props.UserDataFolder = str(self.home / "profile")
        props.AdditionalBrowserArguments = (f"--remote-debugging-port={self.cdp_port} "
                                            + BROWSER_FLAGS)
        view.CreationProperties = props
        view.Dock = WinForms.DockStyle.Fill
        # Скрыта, пока её не покажут (`_show_active`): спрятанная вкладка не рисуется.
        view.Visible = False
        self.views[tab.id] = view
        self.stack.Controls.Add(view)
        tab_id = tab.id
        # Только что открытая: не усыплять сразу и не перезагружать, пока грузится.
        self._seen_at[tab_id] = self._loaded_at[tab_id] = time.monotonic()

        @guarded
        def initialized(sender, args):
            if not args.IsSuccess:
                LOG.error("Вкладка не поднялась: %s", args.InitializationException)
                if popup is not None:
                    popup[1].Complete()
                self._drop_view(tab_id, view)
                self._retry_views_at = time.monotonic() + VIEW_RETRY_SECONDS
                return
            self._wire_tab(tab_id, sender.CoreWebView2)
            self._spare_memory()
            if popup is not None:
                self._adopt_popup(popup, sender.CoreWebView2, tab_id)
                return
            current = self.tabs.get(tab_id)
            self._navigate(sender.CoreWebView2, current.url if current else tab.url)

        view.CoreWebView2InitializationCompleted += initialized
        view.EnsureCoreWebView2Async(None)
        return view

    def _adopt_popup(self, popup, core, tab_id: str) -> None:
        """Страница получает новую вкладку как своё окно; не вышло — просто открываем адрес."""
        source, deferral = popup
        try:
            source.NewWindow = core
        except Exception as exc:  # noqa: BLE001 — браузер не принял окно
            LOG.warning("Окно страницы не привязалось: %s", exc)
            current = self.tabs.get(tab_id)
            self._navigate(core, current.url if current else tabs_model.BLANK)
        finally:
            deferral.Complete()

    def _drop_view(self, tab_id: str, view) -> None:
        if self.views.get(tab_id) is view:
            del self.views[tab_id]
        self.stack.Controls.Remove(view)
        view.Dispose()

    def _wire_tab(self, tab_id: str, core) -> None:
        settings = core.Settings
        settings.IsPasswordAutosaveEnabled = True
        settings.IsGeneralAutofillEnabled = True

        @guarded
        def title_changed(sender, _args):
            self.tabs.update(tab_id, title=str(sender.DocumentTitle or ""))
            self.history.named(tab_id, str(sender.Source or ""), str(sender.DocumentTitle or ""))
            self.dirty = True

        @guarded
        def loaded(_sender, _args):
            self._loaded_at[tab_id] = time.monotonic()

        @guarded
        def source_changed(sender, _args):
            url = str(sender.Source or "")
            self.tabs.update(tab_id, url=url)
            # Заголовок здесь ещё от прошлой страницы: новый допишет title_changed.
            self.history.visit(tab_id, url)
            self.dirty = True

        def history_changed(_sender, _args):
            self.dirty = True

        @guarded
        def new_window(_sender, args):
            # Страница открывает окно (target=_blank, вход) — это новая вкладка.
            deferral = args.GetDeferral()
            args.Handled = True
            try:
                new = self.tabs.open(str(args.Uri or tabs_model.BLANK))
                self._make_view(new, popup=(args, deferral))
            except Exception:
                deferral.Complete()
                raise
            self._show_active()
            self.dirty = True

        @guarded
        def close_requested(_sender, _args):
            self._close_tab(tab_id)

        @guarded
        def process_failed(sender, args):
            kind = str(args.ProcessFailedKind)
            LOG.warning("Браузер: сбой процесса (%s)", kind)
            if self.quitting:
                return
            if "BrowserProcessExited" in kind:
                self.restart_browser()
            elif "RenderProcessExited" in kind:
                sender.Reload()         # упала одна страница — иначе вкладка осталась бы пустой

        core.DocumentTitleChanged += title_changed
        core.SourceChanged += source_changed
        core.NavigationCompleted += loaded
        core.HistoryChanged += history_changed
        core.NewWindowRequested += new_window
        core.WindowCloseRequested += close_requested
        core.ProcessFailed += process_failed

    def _navigate(self, core, url: str) -> None:
        try:
            core.Navigate(url or tabs_model.BLANK)
        except Exception as exc:  # noqa: BLE001 — кривой адрес не должен ронять окно
            LOG.warning("Адрес не открылся: %s (%s)", url, str(exc).splitlines()[0][:100])

    def _core(self, tab_id: str):
        view = self.views.get(tab_id)
        return view.CoreWebView2 if view is not None else None

    def _active_core(self):
        return self._core(self.tabs.active)

    def _cookie_manager(self):
        for tab_id in self.views:
            core = self._core(tab_id)
            if core is not None:
                return core.CookieManager
        return None

    def open_tab(self, url: str, *, select: bool = True) -> None:
        tab = self.tabs.open(url, select=select)
        self._make_view(tab)
        if select:
            self.set_mode(BROWSER_MODE)
        self.dirty = True

    def _close_tab(self, tab_id: str) -> None:
        if not self.tabs.close(tab_id):
            return
        view = self.views.pop(tab_id, None)
        if view is not None:
            self.stack.Controls.Remove(view)
            view.Dispose()
        self._seen_at.pop(tab_id, None)
        self._show_active()
        self.dirty = True

    def _show_active(self) -> None:
        if self.mode != PANEL_MODE:
            tab = self.tabs.get(self.tabs.active)
            if tab is not None and tab.id not in self.views:
                self._make_view(tab)    # спала или ещё не открывалась — загружаем
                self.dirty = True
        self._spare_memory()
        front = self.panel if self.mode == PANEL_MODE else self.views.get(self.tabs.active)
        if front is not None and front is not self.panel:
            self._seen_at[self.tabs.active] = time.monotonic()
        self._only_shown(front)

    def _only_shown(self, front) -> None:
        """Видна одна страница — меню или открытая вкладка; остальные спрятаны.

        2.12 «всё лагает»: вкладки лежали стопкой и все были «видны» — 16 сайтов и меню
        рисовались за кадром (видеокарта — больше половины ядра). Спрятанная страница не
        рисуется, но живёт: движок читает через неё, вход и куки на месте, показ — мгновенный.
        """
        # Без сравнения с view.Visible: пока окно спрятано в трей, оно у всех False.
        for view in (self.panel, *self.views.values()):
            view.Visible = view is front
        if front is not None:
            front.BringToFront()

    def _spare_memory(self) -> None:
        """Скрытые вкладки направлений ужимают память: Chrome такие усыплял сам, WebView2 — нет."""
        visible = self.tabs.active if self.mode != PANEL_MODE else ""
        for tab in self.tabs.items:
            core = self._core(tab.id) if tab.lane else None
            if core is None:
                continue
            level = (CoreWebView2MemoryUsageTargetLevel.Normal if tab.id == visible
                     else CoreWebView2MemoryUsageTargetLevel.Low)
            try:
                if core.MemoryUsageTargetLevel != level:
                    core.MemoryUsageTargetLevel = level
            except Exception as exc:  # noqa: BLE001 — старый WebView2 не умеет — не беда
                LOG.debug("Память вкладки не ужалась: %s", exc)
                return

    def set_mode(self, mode: str) -> None:
        if mode == BROWSER_MODE and not self.tabs.get(self.tabs.active):
            self.open_tab(tabs_model.BLANK)
            return
        self.mode = mode if mode == PANEL_MODE else BROWSER_MODE
        height = TOP_HEIGHT if self.mode == PANEL_MODE else TOP_HEIGHT + TABS_HEIGHT
        self.shell.Height = self._px(height)
        self._show_active()
        self.dirty = True

    def restart_browser(self) -> None:
        """Закрываем все вкладки браузера и открываем заново: профиль и входы на месте."""
        if self._restart_at:
            return
        LOG.warning("Перезапускаю браузер программы")
        for view in list(self.views.values()):
            self.stack.Controls.Remove(view)
            view.Dispose()
        self.views.clear()
        self._restart_at = time.monotonic() + BROWSER_RESTART_DELAY_SECONDS

    # ------------------------------------------------------------- сообщения панели

    @guarded
    def _shell_message(self, _sender, args) -> None:
        message = _message_of(args)
        kind = message.get("type")
        core = self._active_core()
        if kind == "ready":
            self.dirty = True
        elif kind == "mode":
            self.set_mode(str(message.get("mode")))
        elif kind == "tab.select":
            self.tabs.select(str(message.get("id")))
            self.set_mode(BROWSER_MODE)
            self._freshen(str(message.get("id")))
        elif kind == "tab.close":
            self._close_tab(str(message.get("id")))
        elif kind == "attention":
            self._open_board(str(message.get("slug") or ""))
        elif kind == "tab.new":
            self.open_tab(tabs_model.BLANK)
            self.shell.CoreWebView2.PostWebMessageAsJson(json.dumps({"type": "focus-address"}))
        elif kind == "nav" and core is not None:
            self._navigate(core, tabs_model.address_of(str(message.get("url") or "")))
        elif kind == "back" and core is not None and core.CanGoBack:
            core.GoBack()
        elif kind == "forward" and core is not None and core.CanGoForward:
            core.GoForward()
        elif kind == "reload" and core is not None:
            core.Reload()

    @guarded
    def _panel_message(self, _sender, args) -> None:
        if self.setting_up:
            if str(args.Source) == "about:blank":
                message = _message_of(args)
                if message.get("type") == "setup":
                    # Открываем диалог после выхода из обработчика WebView2.
                    self.form.BeginInvoke(Action(lambda: self._setup(message.get("action"))))
            return
        if not str(args.Source or "").startswith(self._panel_base()):
            return                      # с чужой страницы окно команд не принимает
        message = _message_of(args)
        kind = message.get("type")
        if kind == "open":
            self._open_from_panel(str(message.get("url") or ""))
        elif kind == "open-board":
            self._open_board(str(message.get("slug") or ""))
        elif kind == "history":
            self._reply({"type": "history",
                         "items": self.history.search(str(message.get("query") or ""))})
        elif kind == "history.clear":
            self.history.clear()
            self._reply({"type": "history", "items": []})
        elif kind == "browser.clear":
            self._clear_browser(str(message.get("what") or ""))
        elif kind == "browser.restart":
            self.restart_browser()
            self._reply({"type": "done", "text": "Браузер перезапускается"})

    @guarded
    def _setup(self, action: str) -> None:
        if not self.setting_up:
            return
        source = None
        if action == "choose":
            dialog = WinForms.OpenFileDialog()
            try:
                dialog.Filter = "Настройки поиска (*.json)|*.json"
                dialog.Title = "Выберите search.json или резервную копию"
                dialog.RestoreDirectory = True
                if dialog.ShowDialog(self.form) == WinForms.DialogResult.OK:
                    source = Path(str(dialog.FileName))
                else:
                    action = "ready"
            finally:
                dialog.Dispose()
        elif action == "restore":
            source = self.suggested
        note = ""
        if action in ("choose", "restore", "check"):
            note = recovery.recover(source, self.search_path)
            if not note:
                self.setting_up = False
                self._boards_at = 0
                self._refresh_boards()
                self.supervisor.start()
                self._panel_tried = 0
                self._retry_panel()
                self.dirty = True
                return
        self._reply({"target": str(self.search_path), "found": str(self.suggested or ""),
                     "note": note})

    def _open_from_panel(self, url: str) -> None:
        if urlsplit(url).scheme in ("http", "https"):
            self.open_tab(url)

    def _freshen(self, tab_id: str) -> None:
        """Вкладку направления открыли посмотреть — выдача в ней не старше минуты."""
        tab = self.tabs.get(tab_id)
        core = self._core(tab_id)
        if tab is None or not tab.lane or core is None:
            return
        if time.monotonic() - self._loaded_at.get(tab_id, 0.0) >= LANE_FRESH_SECONDS:
            self._reopen(tab_id, core)

    def _open_board(self, slug: str, host: str = "") -> None:
        """Вкладка биржи; если биржа ждёт код или вход — вкладка, где открыта страница входа."""
        if not host:
            host = next((str(item.get("host") or "") for item in
                         items_of(load_status(self.status_path)) if item["slug"] == slug), "")
        tab = next((tab for tab in self.tabs.items if host and not tab.lane
                    and (urlsplit(tab.url).hostname or "") == host), None)
        tab = tab or self.tabs.of_board(slug)
        if tab is not None:
            self.tabs.select(tab.id)
            self.set_mode(BROWSER_MODE)
            self.dirty = True

    def _clear_browser(self, what: str) -> None:
        kinds = {"cache": CoreWebView2BrowsingDataKinds.DiskCache,
                 "cookies": CoreWebView2BrowsingDataKinds.Cookies}
        core = next((self._core(tab_id) for tab_id in self.views
                     if self._core(tab_id) is not None), None)
        if what not in kinds or core is None:
            self._reply({"type": "done", "text": "Браузер ещё не готов"})
            return
        core.Profile.ClearBrowsingDataAsync(kinds[what])
        self._reply({"type": "done", "text": "Кэш очищен" if what == "cache"
                     else "Куки и входы очищены — на биржи нужно войти заново"})

    def _reply(self, message: dict) -> None:
        core = self.panel.CoreWebView2
        if core is not None:
            core.PostWebMessageAsJson(json.dumps(message, ensure_ascii=False))

    def _panel_base(self) -> str:
        parts = urlsplit(self.panel_url)
        return f"{parts.scheme}://{parts.netloc}/"

    @guarded
    def _panel_navigation(self, _sender, args) -> None:
        url = str(args.Uri or "")
        if url.startswith(self._panel_base()) or url.startswith(("data:", "about:")):
            return
        args.Cancel = True              # чужие адреса — во вкладку браузера, не в панель
        self._open_from_panel(url)

    @guarded
    def _panel_new_window(self, _sender, args) -> None:
        args.Handled = True
        self._open_from_panel(str(args.Uri or ""))

    @guarded
    def _panel_loaded(self, sender, args) -> None:
        source = str(sender.Source or "")
        if source.startswith(self._panel_base()):
            self._panel_ok = bool(args.IsSuccess)
            if not args.IsSuccess:
                sender.NavigateToString(shell_ui.OFFLINE)

    # ------------------------------------------------------------- такт

    def _tick(self, _sender, _args) -> None:
        for step in (self._do_actions, self._finish_browser_restart, self._retry_views,
                     self.keeper.tick, self._refresh_boards, self._retry_panel,
                     self._preload_lanes, self._refresh_hidden, self._return_login_tabs,
                     self._sleep_hidden,
                     self._desktop_alerts, self._login_alerts, self._save_tabs,
                     self._push_state):
            try:
                step()
            except Exception as exc:  # noqa: BLE001 — один сбой не должен останавливать такт
                LOG.exception("Такт окна (%s): %s", getattr(step, "__name__", step), exc)

    def _do_actions(self) -> None:
        for action, body in self.bridge.drain():
            try:
                self._do_action(action, body)
            except Exception as exc:  # noqa: BLE001 — остальные просьбы не должны пропасть
                LOG.exception("Просьба %s не выполнилась: %s", action, exc)

    def _do_action(self, action: str, body: dict) -> None:
        if action == "open":
            self._engine_wants_tab(str(body.get("url") or ""))
        elif action == "restart":
            self.restart_browser()
        elif action == "show":
            self.show()
        elif action == "quit":
            self.quit()

    def _engine_wants_tab(self, url: str) -> None:
        """Движок просит вкладку. Вкладка биржи и так есть — второй такой не нужно."""
        if urlsplit(url).scheme not in ("http", "https"):
            LOG.warning("Движок просил открыть странный адрес: %s", url[:100])
            return
        if any(board.url == url and self.tabs.of_board(board.slug) for board in self._boards):
            LOG.info("Вкладка биржи уже открыта: %s", url)
            return
        self.open_tab(url, select=False)

    def _finish_browser_restart(self) -> None:
        moment = time.monotonic()
        if not self._restart_at or moment < self._restart_at:
            return
        # Старый браузер ещё закрывается: новые вкладки к нему не прикрепятся.
        if moment < self._restart_at + BROWSER_EXIT_WAIT_SECONDS and _port_open(
                f"http://127.0.0.1:{self.cdp_port}/", timeout=0.05):
            return
        self._restart_at = 0.0
        self._make_missing_views()

    def _retry_views(self) -> None:
        if self._retry_views_at and time.monotonic() >= self._retry_views_at:
            self._retry_views_at = 0.0
            self._make_missing_views()

    def _make_missing_views(self) -> None:
        # Вкладки бирж — сразу; открытая сейчас проснётся в _show_active, направления — следом.
        for tab in tab_sleep.wanted_at_start(self.tabs):
            if tab.id not in self.views:
                self._make_view(tab)
        self._show_active()
        self._queue_preload()

    def _queue_preload(self) -> None:
        self._preload = [tab.id for tab in tab_sleep.preload(self.tabs, minutes=self._sleep_minutes)
                         if tab.id not in self.views]

    def _preload_lanes(self) -> None:
        """Вкладки направлений грузятся по одной следом за биржами: нажал — выдача уже есть."""
        moment = time.monotonic()
        if (not self._preload or self._restart_at
                or moment - self._preload_at < PRELOAD_GAP_SECONDS):
            return
        self._preload_at = moment
        while self._preload:
            tab = self.tabs.get(self._preload.pop(0))
            if tab is not None and tab.id not in self.views:
                self._make_view(tab)
                self.dirty = True
                return

    def _refresh_hidden(self) -> None:
        """Скрытые вкладки направлений освежаются в фоне по одной — не на глазах у человека."""
        moment = time.monotonic()
        if self._restart_at or moment - self._refreshed_at < REFRESH_GAP_SECONDS:
            return
        self._refreshed_at = moment
        visible = self.tabs.active if self.mode != PANEL_MODE else ""
        tab_id = tab_sleep.due_refresh(self.tabs.items, awake=list(self.views), visible=visible,
                                       loaded_at=self._loaded_at, now=moment,
                                       every=LANE_REFRESH_SECONDS)
        core = self._core(tab_id) if tab_id else None
        if core is None:
            return
        self._loaded_at[tab_id] = moment    # пока грузится — снова не выбирать
        self._reopen(tab_id, core)

    def _reopen(self, tab_id: str, core) -> None:
        """Освежить вкладку направления. Застряла на странице входа — открыть направление
        заново: обновление оставило бы её на входе (2.12 у CH)."""
        tab = self.tabs.get(tab_id)
        board = next((item for item in self._boards
                      if tab is not None and item.slug == (tab.board or tab.lane.split("|")[0])),
                     None)
        home = home_of(tab, self._boards) if tab is not None else ""
        if home and board is not None and looks_like_login(tab.url, board.login_mark):
            self._navigate(core, home)
        else:
            core.Reload()

    def _return_login_tabs(self) -> None:
        """Биржа вошла, а её вкладки ещё на странице входа — вернуть их к поиску."""
        moment = time.monotonic()
        if self._restart_at or moment - self._login_tabs_at < LOGIN_TABS_EVERY_SECONDS:
            return
        self._login_tabs_at = moment
        now = time.time()
        for tab_id, home in to_return(self.tabs.items, boards=self._boards,
                                      awake=list(self.views), status=load_status(self.status_path),
                                      returned=self._returned, now=now):
            core = self._core(tab_id)
            if core is None:
                continue
            self._returned[tab_id] = now
            LOG.info("Вкладка %s осталась на странице входа, а биржа уже читается — "
                     "вернул к поиску", tab_id)
            self._navigate(core, home)

    def _sleep_hidden(self) -> None:
        """Экономия памяти: давно не открытые вкладки засыпают (страница выгружается)."""
        moment = time.monotonic()
        if moment - self._sleep_checked < SLEEP_CHECK_SECONDS:
            return
        self._sleep_checked = moment
        self._read_sleep_setting()
        visible = self.tabs.active if self.mode != PANEL_MODE else ""
        if visible in self.views:
            self._seen_at[visible] = moment
        for tab_id in tab_sleep.to_sleep(self.tabs.items, awake=list(self.views),
                                         visible=visible, seen_at=self._seen_at, now=moment,
                                         minutes=self._sleep_minutes):
            self._put_to_sleep(tab_id)

    def _desktop_alerts(self) -> None:
        """Новые грузы для компьютера — уведомлением Windows от значка у часов."""
        moment = time.monotonic()
        if moment - self._alerts_at < ALERT_EVERY_SECONDS:
            return
        self._alerts_at = moment
        alert = alert_of(self.alerts.new_entries())
        if alert is None:
            return
        self._alert_url, self._alert_board, self._alert_host = alert.url, "", ""
        self.tray.ShowBalloonTip(ALERT_SHOW_MS, alert.title, alert.text,
                                 WinForms.ToolTipIcon.Info)

    def _login_alerts(self) -> None:
        """Биржа ждёт код, капчу или вход — уведомление Windows; висит — напоминает."""
        moment = time.monotonic()
        if moment - self._login_checked < LOGIN_CHECK_SECONDS:
            return
        self._login_checked = moment
        alert = self.login_alerts.due(items_of(load_status(self.status_path)), now=time.time())
        if alert is None:
            return
        LOG.info("Уведомление о входе: %s", alert.title)
        self._alert_url, self._alert_board, self._alert_host = "", alert.slug, alert.host
        self.tray.ShowBalloonTip(LOGIN_ALERT_SHOW_MS, alert.title, alert.text,
                                 WinForms.ToolTipIcon.Warning)

    def _open_alert(self) -> None:
        """Нажали на уведомление: груз — во вкладке программы, «нужен код» — вкладка входа."""
        url, self._alert_url = self._alert_url, ""
        board, self._alert_board = self._alert_board, ""
        host, self._alert_host = self._alert_host, ""
        self.show()
        if board:
            self._open_board(board, host)
        elif urlsplit(url).scheme in ("http", "https"):
            self.open_tab(url)

    def _put_to_sleep(self, tab_id: str) -> None:
        view = self.views.pop(tab_id, None)
        if view is None:
            return
        self.stack.Controls.Remove(view)
        view.Dispose()
        self._loaded_at.pop(tab_id, None)
        self._seen_at.pop(tab_id, None)
        tab = self.tabs.get(tab_id)
        LOG.info("Вкладка уснула (не открывали %g мин): %s", self._sleep_minutes,
                 (tab.title if tab else tab_id)[:80])
        self.dirty = True

    def _read_sleep_setting(self) -> None:
        """Через сколько минут усыплять — из .env; перечитывается, когда файл поменяли."""
        try:
            stamp = (self.root / env_settings.ENV_NAME).stat().st_mtime
        except OSError:
            stamp = None
        if stamp == self._env_stamp:
            return
        self._env_stamp = stamp
        minutes = tab_sleep.sleep_minutes(env_settings.read_values(self.root))
        changed = minutes != self._sleep_minutes
        self._sleep_minutes = minutes
        if changed:
            self._queue_preload()       # сон выключили — вкладки направлений грузятся сами

    def _save_tabs(self) -> None:
        """Вкладки на диск и по ходу работы: выключение компьютера не должно их терять."""
        moment = time.monotonic()
        if moment - self._tabs_saved_at < TABS_SAVE_SECONDS:
            return
        self._tabs_saved_at = moment
        snapshot = json.dumps(self.tabs.state(), ensure_ascii=False, sort_keys=True)
        if snapshot != self._tabs_saved:
            self._tabs_saved = snapshot
            tabs_model.save(self.tabs_path, self.tabs, self._boards)

    def _refresh_boards(self) -> None:
        if self.setting_up:
            return
        moment = time.monotonic()
        if moment - self._boards_at < BOARDS_EVERY_SECONDS:
            return
        self._boards_at = moment
        try:
            stamp = self.search_path.stat().st_mtime
        except OSError:
            return
        if stamp == self._boards_stamp:
            return
        self._load_boards()
        # Новой бирже — вкладка сразу; новое направление ждёт в полосе, пока его не откроют.
        for tab in self.tabs.ensure_boards(self._boards):
            self._make_view(tab)
            self.dirty = True
        if self.tabs.ensure_lanes(self._boards):
            self.dirty = True
            self._queue_preload()

    def _load_boards(self) -> None:
        try:
            stamp = self.search_path.stat().st_mtime
            self._boards = tabs_model.boards_from(read_config(self.search_path).get("sources") or [])
            self._boards_stamp = stamp  # только после удачного чтения: иначе не повторим
        except Exception as exc:  # noqa: BLE001 — файл заняли или он битый: прежний список
            LOG.warning("Биржи не прочитались: %s", exc)

    def _retry_panel(self) -> None:
        moment = time.monotonic()
        if self.setting_up or self._panel_ok or moment - self._panel_tried < PANEL_RETRY_SECONDS:
            return
        self._panel_tried = moment
        core = self.panel.CoreWebView2
        if core is not None and _port_open(self.panel_url):
            core.Navigate(self.panel_url)

    def _push_state(self) -> None:
        moment = time.monotonic()
        if moment - self._status_at >= STATUS_EVERY_SECONDS:
            self._status_at = moment
            self.dirty = True
        if not self.dirty:
            return
        core = self.shell.CoreWebView2
        if core is None:
            return
        self.dirty = False
        active = self._active_core()
        bot = ({"level": "warn", "text": "Нужны маршруты"} if self.setting_up
               else describe(self.engine, load_status(self.status_path)))
        core.PostWebMessageAsJson(json.dumps({
            "type": "state", "mode": self.mode, "tabs": self.tabs.state(awake=self.views),
            "url": (self.tabs.get(self.tabs.active).url if self.tabs.get(self.tabs.active) else ""),
            "canBack": bool(active is not None and active.CanGoBack),
            "canForward": bool(active is not None and active.CanGoForward),
            "bot": bot,
        }, ensure_ascii=False))
        self.tray.Text = (APP_NAME + ": " + bot["text"])[:63]

    # ------------------------------------------------------------- жизнь окна

    def set_engine(self, state: EngineState) -> None:
        """Из потока присмотра: просто запоминаем — покажет следующий такт."""
        self.engine = state
        self.dirty = True

    def show(self) -> None:
        self.form.Show()
        self.form.WindowState = WinForms.FormWindowState.Normal
        self.form.Activate()

    @guarded
    def _on_closing(self, _sender, args) -> None:
        leaving = (WinForms.CloseReason.WindowsShutDown, WinForms.CloseReason.TaskManagerClosing,
                   WinForms.CloseReason.ApplicationExitCall)
        LOG.info("Окно закрывается: %s (выход: %s)", args.CloseReason, self.quitting)
        if self.quitting or args.CloseReason in leaving:
            self._shutdown()
            return
        # Крестик прячет окно в трей: бот продолжает работать.
        args.Cancel = True
        self.form.Hide()
        if not self._told_about_tray:
            self._told_about_tray = True
            self._alert_url = self._alert_board = ""    # подсказка: нажатие ничего не открывает
            self.tray.ShowBalloonTip(5000, APP_NAME + " работает",
                                     "Бот продолжает искать грузы. Выйти — правой кнопкой по "
                                     "значку рядом с часами.", WinForms.ToolTipIcon.Info)

    def quit(self) -> None:
        self.quitting = True
        self.form.Close()

    def _shutdown(self) -> None:
        self.timer.Stop()
        tabs_model.save(self.tabs_path, self.tabs, self._boards)
        self.tray.Visible = False
        self.tray.Dispose()
        self.supervisor.stop()
        for view in list(self.views.values()):
            view.Dispose()

    def run(self) -> None:
        self.supervisor.on_state = self.set_engine
        if not self.setting_up:
            self.supervisor.start()
        WinForms.Application.Run(self.form)


def _message_of(args) -> dict:
    try:
        data = json.loads(str(args.WebMessageAsJson))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _port_open(url: str, timeout: float = 0.05) -> bool:
    parts = urlsplit(url)
    try:
        with socket.create_connection((parts.hostname, parts.port or 80), timeout=timeout):
            return True
    except OSError:
        return False

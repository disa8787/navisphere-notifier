"""Первый запуск на новом компьютере: окно с вопросами вместо консоли.

Вопросы те же, что и раньше (`setup_wizard.FirstRun`): токен бота, сообщение боту. Диалог
идёт в своём потоке и ждёт ответа, а окно только показывает его и принимает ввод.
"""

from __future__ import annotations

import logging
import queue
import threading
from pathlib import Path

from ..brand import APP_NAME
from ..setup_wizard import FirstRun

LOG = logging.getLogger(__name__)


class Dialog:
    """Разговор мастера с человеком через две очереди — окну и от окна."""

    def __init__(self) -> None:
        self.to_window: queue.SimpleQueue = queue.SimpleQueue()
        self.answers: queue.SimpleQueue = queue.SimpleQueue()
        self.closed = threading.Event()

    def say(self, text: str = "") -> None:
        self.to_window.put(("say", str(text)))

    def ask(self, prompt: str) -> str:
        if self.closed.is_set():
            return ""
        self.to_window.put(("ask", str(prompt)))
        return str(self.answers.get())

    def close(self) -> None:
        """Человек закрыл окно: мастер получает пустые ответы и заканчивает сам."""
        self.closed.set()
        self.answers.put("")


def walk_through(root: Path, dialog: Dialog, *, wizard=None) -> bool:
    """Весь диалог. True — настройки записаны."""
    helper = wizard if wizard is not None else FirstRun(ask=dialog.ask, say=dialog.say)
    try:
        return helper.write(root) is not None
    except Exception as exc:  # noqa: BLE001 — окно должно закрыться и с ошибкой
        LOG.exception("Первый запуск не прошёл: %s", exc)
        dialog.say(f"Не получилось: {exc}")
        return False


def run_first_setup(root: Path) -> bool:
    """Показывает окно первого запуска. True — можно работать дальше."""
    import clr  # noqa: PLC0415

    clr.AddReference("System.Threading")
    from System.Threading import ApartmentState, Thread, ThreadStart  # noqa: PLC0415

    dialog = Dialog()
    outcome: list[bool] = []

    def wizard_thread() -> None:
        outcome.append(walk_through(root, dialog))
        dialog.to_window.put(("done", ""))

    threading.Thread(target=wizard_thread, name="first-run", daemon=True).start()
    thread = Thread(ThreadStart(lambda: _show(dialog)))
    thread.SetApartmentState(ApartmentState.STA)
    thread.Start()
    thread.Join()
    dialog.close()
    return bool(outcome and outcome[0])


def _show(dialog: Dialog) -> None:
    clr_names = _forms()
    forms, Color = clr_names
    form = forms.Form()
    form.Text = APP_NAME + " — первый запуск"
    form.Width, form.Height = 720, 480
    form.StartPosition = forms.FormStartPosition.CenterScreen
    form.BackColor = Color.FromArgb(18, 20, 26)

    log = forms.TextBox()
    log.Multiline = True
    log.ReadOnly = True
    log.ScrollBars = forms.ScrollBars.Vertical
    log.Dock = forms.DockStyle.Fill
    log.BackColor = Color.FromArgb(25, 28, 36)
    log.ForeColor = Color.FromArgb(232, 234, 240)

    bar = forms.Panel()
    bar.Dock = forms.DockStyle.Bottom
    bar.Height = 44
    bar.BackColor = Color.FromArgb(18, 20, 26)
    entry = forms.TextBox()
    entry.Dock = forms.DockStyle.Fill
    entry.Enabled = False
    send = forms.Button()
    send.Text = "Ответить"
    send.Dock = forms.DockStyle.Right
    send.Width = 110
    send.Enabled = False
    send.ForeColor = Color.White
    bar.Controls.Add(entry)
    bar.Controls.Add(send)
    form.Controls.Add(log)
    form.Controls.Add(bar)

    def submit(*_args):
        if not entry.Enabled:
            return
        log.AppendText("> " + ("•" * min(len(entry.Text), 8) if "оке" in form.Tag else entry.Text)
                       + "\r\n")
        dialog.answers.put(str(entry.Text))
        entry.Text = ""
        entry.Enabled = send.Enabled = False

    def keyed(_sender, args):
        if args.KeyCode == forms.Keys.Enter:
            args.SuppressKeyPress = True
            submit()

    form.Tag = ""
    send.Click += submit
    entry.KeyDown += keyed

    def tick(_sender, _args):
        while True:
            try:
                kind, text = dialog.to_window.get_nowait()
            except queue.Empty:
                return
            if kind == "done":
                timer.Stop()
                form.Close()
                return
            log.AppendText(text + "\r\n")
            if kind == "ask":
                form.Tag = text
                entry.Enabled = send.Enabled = True
                entry.Focus()

    timer = forms.Timer()
    timer.Interval = 100
    timer.Tick += tick
    timer.Start()
    form.FormClosing += lambda _s, _a: dialog.close()
    forms.Application.Run(form)


def _forms():
    import clr  # noqa: PLC0415

    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Drawing")
    import System.Windows.Forms as forms  # noqa: PLC0415
    from System.Drawing import Color  # noqa: PLC0415

    return forms, Color

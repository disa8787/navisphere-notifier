"""Переход со старого консольного бота на программу: только с согласия человека."""

import psutil
import pytest

from navisphere.app import migrate


class Process:
    def __init__(self, name, exe):
        self.info = {"name": name, "exe": exe}
        self.terminated = False

    def terminate(self):
        self.terminated = True


@pytest.fixture
def bot(tmp_path, monkeypatch):
    monkeypatch.setattr(psutil, "wait_procs", lambda procs, timeout: (procs, []))
    return Process("NavisphereBot.exe", str(tmp_path / "NavisphereBot.exe"))


def test_the_scan_opens_only_the_old_bot(tmp_path, monkeypatch):
    """Открывать каждую программу Windows долго — только NavisphereBot.exe из снимка."""
    from navisphere import bot_control

    class Running:
        def __init__(self, exe):
            self._exe = exe

        def exe(self):
            return self._exe

    running = {1: Running(str(tmp_path / "chrome.exe")),
               2: Running(str(tmp_path / "NavisphereBot.exe"))}
    opened = []

    def open_process(pid):
        opened.append(pid)
        return running[pid]

    monkeypatch.setattr(bot_control, "running_names",
                        lambda: [(1, "chrome.exe"), (2, "NavisphereBot.exe")])
    monkeypatch.setattr(psutil, "Process", open_process)

    assert migrate.old_bots(tmp_path) == [running[2]]
    assert opened == [2]


def test_only_the_old_bot_of_this_folder_counts(tmp_path, bot):
    other_folder = Process("NavisphereBot.exe", str(tmp_path / "другая" / "NavisphereBot.exe"))
    stranger = Process("chrome.exe", str(tmp_path / "chrome.exe"))

    assert migrate.old_bots(tmp_path, processes=[bot, other_folder, stranger]) == [bot]


def test_without_an_old_bot_nothing_is_asked(tmp_path):
    def forbidden():
        raise AssertionError("спрашивать не о чем")

    assert migrate.make_way(tmp_path, ask=forbidden, processes=[]) is True


def test_a_refusal_leaves_the_old_bot_running(tmp_path, bot):
    assert migrate.make_way(tmp_path, ask=lambda: False, processes=[bot]) is False
    assert not bot.terminated


def test_the_old_bot_stops_only_after_consent(tmp_path, bot):
    assert migrate.make_way(tmp_path, ask=lambda: True, processes=[bot]) is True
    assert bot.terminated


def test_the_program_never_touches_autostart_by_itself():
    """Автозапуск включает человек скриптом: молчаливая запись в автозагрузку похожа на троян."""
    assert not hasattr(migrate, "move_autostart")
    assert not hasattr(migrate, "startup_folder")


class Running:
    def __init__(self, pid):
        self.pid = pid


def test_another_bot_of_this_folder_is_stopped_only_after_consent(tmp_path, monkeypatch):
    """Фоновый бот окна настроек и программа вместе давали Telegram 409 и двойные сообщения."""
    from navisphere import bot_control

    stopped = []
    monkeypatch.setattr(migrate, "old_bots", lambda _root, **_k: [])
    monkeypatch.setattr(bot_control, "bot_processes", lambda _root: [Running(4242)])
    monkeypatch.setattr(bot_control, "stop", lambda root: stopped.append(root) or 3)

    assert migrate.make_way(tmp_path, ask=lambda: False) is False
    assert stopped == []
    assert migrate.make_way(tmp_path, ask=lambda: True) is True
    assert stopped == [tmp_path]


def test_the_program_does_not_count_itself(tmp_path, monkeypatch):
    import os

    from navisphere import bot_control

    monkeypatch.setattr(migrate, "old_bots", lambda _root, **_k: [])
    monkeypatch.setattr(bot_control, "bot_processes", lambda _root: [Running(os.getpid())])

    assert migrate.make_way(tmp_path, ask=lambda: pytest.fail("спрашивать не о чем")) is True

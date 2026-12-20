"""Программа одним файлом: распаковки прошлых запусков убираются, живые — нет."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from navisphere.app import unpacked


def leftover(temp: Path, name: str, *, ours: bool = True, age: float = 3600) -> Path:
    """Папка `_MEI…`, какой её оставляет программа, закрытая диспетчером задач
    (по умолчанию — час назад)."""
    folder = temp / name
    (folder / "assets").mkdir(parents=True)
    (folder / "playwright" / "driver").mkdir(parents=True)
    (folder / "playwright" / "driver" / "node.exe").write_bytes(b"node")
    (folder / "python311.dll").write_bytes(b"dll")
    if ours:
        (folder / "assets" / "navisphere.ico").write_bytes(b"ico")
    return aged(folder, age)


def aged(folder: Path, age: float) -> Path:
    moment = time.time() - age
    os.utime(folder, (moment, moment))
    return folder


def test_leftovers_of_killed_runs_are_removed(tmp_path):
    first = leftover(tmp_path, "_MEI1001")
    second = leftover(tmp_path, "_MEI1002")

    assert sorted(unpacked.sweep(tmp_path, own=None)) == [first, second]
    assert not first.exists() and not second.exists()


def test_the_running_copy_keeps_its_folder(tmp_path):
    own = leftover(tmp_path, "_MEI2001")

    assert unpacked.sweep(tmp_path, own=own) == []
    assert (own / "assets" / "navisphere.ico").exists()


def test_a_folder_still_in_use_is_left_whole(tmp_path, monkeypatch):
    busy = leftover(tmp_path, "_MEI3001")
    remove = os.remove

    def locked(path):
        if Path(path).name.startswith("python3"):
            raise PermissionError(5, "Отказано в доступе")
        remove(path)

    monkeypatch.setattr(unpacked.os, "remove", locked)

    assert unpacked.sweep(tmp_path, own=None) == []
    assert (busy / "assets" / "navisphere.ico").exists(), "чужое не тронуто ни файлом"
    assert (busy / "playwright" / "driver" / "node.exe").exists()


def test_other_programs_and_files_are_not_touched(tmp_path):
    other = leftover(tmp_path, "_MEI4001", ours=False)
    stray = tmp_path / "_MEI4002.txt"
    stray.write_text("x", encoding="utf-8")
    unrelated = tmp_path / "something"
    unrelated.mkdir()

    assert unpacked.sweep(tmp_path, own=None) == []
    assert other.exists() and stray.exists() and unrelated.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="занятость DLL — правило Windows")
def test_a_library_loaded_by_a_running_copy_keeps_the_folder(tmp_path):
    """Живая копия держит python311.dll: такую папку не трогаем, после выхода — убираем."""
    library = Path(sys.base_prefix) / "python311.dll"
    if not library.is_file():
        pytest.skip("нет python311.dll рядом с Python")
    folder = leftover(tmp_path, "_MEI5001")
    shutil.copy2(library, folder / "python311.dll")
    aged(folder, 3600)
    running = subprocess.Popen(
        [sys.executable, "-c", "import ctypes, sys, time; ctypes.WinDLL(sys.argv[1]); "
                               "print('ok', flush=True); time.sleep(60)", str(folder / "python311.dll")],
        stdout=subprocess.PIPE, text=True)
    try:
        assert running.stdout.readline().strip() == "ok"
        assert unpacked.sweep(tmp_path, own=None) == []
        assert (folder / "assets" / "navisphere.ico").exists()
    finally:
        running.kill()
        running.wait()
    assert unpacked.sweep(tmp_path, own=None) == [folder]


def test_nothing_is_swept_outside_the_single_exe(tmp_path, monkeypatch):
    leftover(tmp_path, "_MEI6001")
    monkeypatch.delattr(unpacked.sys, "frozen", raising=False)
    monkeypatch.setattr(unpacked.tempfile, "gettempdir", lambda: str(tmp_path))

    assert unpacked.tidy() == []
    assert (tmp_path / "_MEI6001").exists()


def test_the_single_exe_sweeps_the_temp_folder_but_not_itself(tmp_path, monkeypatch):
    old = leftover(tmp_path, "_MEI7001")
    own = leftover(tmp_path, "_MEI7002")
    monkeypatch.setattr(unpacked.sys, "frozen", True, raising=False)
    monkeypatch.setattr(unpacked.sys, "executable", str(tmp_path / "Desktop" / "109 Bot.exe"))
    monkeypatch.setattr(unpacked.sys, "_MEIPASS", str(own), raising=False)
    monkeypatch.setattr(unpacked.tempfile, "gettempdir", lambda: str(tmp_path))

    assert unpacked.tidy() == [old]
    assert own.exists()


def test_a_copy_that_is_still_unpacking_is_not_touched(tmp_path):
    """Двойной щелчок: вторая копия распаковывается и ещё не загрузила Python — её папку
    первая копия не трогает, иначе вместо «показать окно» вышла бы ошибка загрузчика."""
    starting = leftover(tmp_path, "_MEI8001", age=5)

    assert unpacked.sweep(tmp_path, own=None) == []
    assert (starting / "python311.dll").exists() and (starting / "assets" / "navisphere.ico").exists()


def test_an_exe_above_the_temp_folder_still_sweeps(tmp_path, monkeypatch):
    """Exe в корне профиля: временная папка Windows внутри него — это всё равно один файл."""
    temp = tmp_path / "AppData" / "Local" / "Temp"
    old = leftover(temp, "_MEI9001")
    own = leftover(temp, "_MEI9002")
    monkeypatch.setattr(unpacked.sys, "frozen", True, raising=False)
    monkeypatch.setattr(unpacked.sys, "executable", str(tmp_path / "109 Bot.exe"))
    monkeypatch.setattr(unpacked.sys, "_MEIPASS", str(own), raising=False)
    monkeypatch.setattr(unpacked.tempfile, "gettempdir", lambda: str(temp))

    assert unpacked.tidy() == [old]

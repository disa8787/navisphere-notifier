"""Обновление в новую папку: настройки переезжают, профиль Chrome — прежний, входы те же."""

from navisphere.install_home import move_in, previous, remember
from navisphere.launcher import check_config


def old_install(tmp_path):
    old = tmp_path / "old"
    (old / "chrome-profile" / "Default").mkdir(parents=True)
    (old / ".env").write_text("TELEGRAM_BOT_TOKEN=123:abc\nTELEGRAM_CHAT_ID=-100500\n"
                              "CHROME_PROFILE_DIR=chrome-profile\nPOLL_INTERVAL_SECONDS=1\n",
                              encoding="utf-8")
    (old / "search.json").write_text('{"sources": []}', encoding="utf-8")
    (old / "seen_loads.json").write_text('{"entries": {"ch:id:1": 1}}', encoding="utf-8")
    (old / "backups").mkdir()
    (old / "backups" / "search-1.json").write_text("{}", encoding="utf-8")
    return old


def test_the_new_folder_finds_the_old_one_and_reuses_its_browser(tmp_path):
    old = old_install(tmp_path)
    new = tmp_path / "new"
    new.mkdir()
    remember(old, old / "chrome-profile")

    assert previous(new) == old
    moved = move_in(old, new)

    assert {".env", "search.json", "seen_loads.json", "backups"} <= set(moved)
    env = (new / ".env").read_text(encoding="utf-8")
    assert f"CHROME_PROFILE_DIR={old / 'chrome-profile'}" in env, "профиль — прежний"
    assert not (new / "chrome-profile").exists(), "профиль не копируется"
    assert (new / "seen_loads.json").read_text(encoding="utf-8").count("ch:id:1") == 1


def test_the_same_folder_is_not_a_previous_one(tmp_path):
    old = old_install(tmp_path)
    remember(old, old / "chrome-profile")
    assert previous(old) is None


def test_nothing_remembered_means_a_fresh_install(tmp_path):
    assert previous(tmp_path) is None


def test_starting_in_a_new_folder_moves_in_without_the_wizard(tmp_path, monkeypatch):
    old = old_install(tmp_path)
    new = tmp_path / "new"
    new.mkdir()
    remember(old, old / "chrome-profile")
    monkeypatch.setattr("navisphere.launcher.say", lambda *_a, **_k: None)

    config, step = check_config(new)

    assert step.ok, step.hint
    assert config.chrome_profile_dir == old / "chrome-profile"
    assert previous(tmp_path / "elsewhere") == new, "новая папка запомнена как текущая"


# ------------------------------------------------------------------ где настройки программы

def single_exe(monkeypatch, exe, unpacked):
    """Программа одним файлом: exe где угодно, сама распакована во временную папку."""
    from navisphere import install_home

    monkeypatch.setattr(install_home.sys, "frozen", True, raising=False)
    monkeypatch.setattr(install_home.sys, "executable", str(exe))
    monkeypatch.setattr(install_home.sys, "_MEIPASS", str(unpacked), raising=False)


def test_the_single_exe_on_the_desktop_works_from_the_bot_folder(tmp_path, monkeypatch):
    """Exe на рабочем столе: настройки и память — в прежней папке бота, стол чистый."""
    from navisphere.install_home import app_home

    old = old_install(tmp_path)
    remember(old, old / "chrome-profile")
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    single_exe(monkeypatch, desktop / "109 Bot.exe", tmp_path / "Temp" / "_MEI4242")

    assert app_home() == old
    assert not any(desktop.iterdir()), "на рабочий стол ничего не пишем"


def test_settings_beside_the_single_exe_come_first(tmp_path, monkeypatch):
    """Папка из архива для другого ПК: search.json лежит рядом с exe — там и работаем."""
    from navisphere.install_home import app_home

    old = old_install(tmp_path)
    remember(old, old / "chrome-profile")
    folder = tmp_path / "109Bot"
    folder.mkdir()
    (folder / "search.json").write_text('{"sources": []}', encoding="utf-8")
    single_exe(monkeypatch, folder / "109 Bot.exe", tmp_path / "Temp" / "_MEI1")

    assert app_home() == folder


def test_another_programs_env_on_the_desktop_is_not_ours(tmp_path, monkeypatch):
    """.env бывает у многих программ: на рабочем столе он может быть чужой. Папку бота
    выдаёт только search.json."""
    from navisphere.install_home import app_home

    old = old_install(tmp_path)
    remember(old, old / "chrome-profile")
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    (desktop / ".env").write_text("OTHER_APP_KEY=1\n", encoding="utf-8")
    single_exe(monkeypatch, desktop / "109 Bot.exe", tmp_path / "Temp" / "_MEI7")

    assert app_home() == old


def test_the_single_exe_in_the_profile_folder_does_not_settle_there(tmp_path, monkeypatch):
    """Временная папка Windows лежит внутри профиля: exe в корне профиля — всё равно
    программа одним файлом, а не сборка папкой. Настройки — в папке бота."""
    from navisphere.install_home import app_home

    old = old_install(tmp_path)
    remember(old, old / "chrome-profile")
    profile = tmp_path / "Users" / "x"
    single_exe(monkeypatch, profile / "109 Bot.exe",
               profile / "AppData" / "Local" / "Temp" / "_MEI8")

    assert app_home() == old


def test_a_new_computer_keeps_the_settings_off_the_desktop(tmp_path, monkeypatch):
    from navisphere.install_home import app_home

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    single_exe(monkeypatch, tmp_path / "Desktop" / "109 Bot.exe", tmp_path / "Temp" / "_MEI1")

    assert app_home() == tmp_path / "Local" / "NavisphereBot" / "home"


def test_a_remembered_folder_without_settings_is_not_used(tmp_path, monkeypatch):
    from navisphere.install_home import app_home

    gone = tmp_path / "gone"
    gone.mkdir()
    remember(gone, gone / "chrome-profile")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    single_exe(monkeypatch, tmp_path / "Desktop" / "109 Bot.exe", tmp_path / "Temp" / "_MEI1")

    assert app_home() == tmp_path / "Local" / "NavisphereBot" / "home"


def test_the_folder_build_keeps_its_settings_beside_the_exe(tmp_path, monkeypatch):
    """Сборка папкой (exe + _internal) — как раньше: настройки рядом, переезд из прошлой папки."""
    from navisphere.install_home import app_home

    old = old_install(tmp_path)
    remember(old, old / "chrome-profile")
    folder = tmp_path / "bot"
    (folder / "_internal").mkdir(parents=True)
    single_exe(monkeypatch, folder / "Navisphere.exe", folder / "_internal")

    assert app_home() == folder


def test_the_engine_gets_the_folder_from_the_window(tmp_path, monkeypatch):
    from navisphere.install_home import app_home

    monkeypatch.setenv("NAVISPHERE_HOME", str(tmp_path / "home"))
    single_exe(monkeypatch, tmp_path / "Desktop" / "109 Bot.exe", tmp_path / "Temp" / "_MEI1")

    assert app_home() == tmp_path / "home"


def test_window_and_engine_agree_on_the_folder(tmp_path, monkeypatch):
    from navisphere import launcher
    from navisphere.app import paths

    old = old_install(tmp_path)
    remember(old, old / "chrome-profile")
    single_exe(monkeypatch, tmp_path / "Desktop" / "109 Bot.exe", tmp_path / "Temp" / "_MEI1")

    assert paths.app_root() == launcher.app_root() == old

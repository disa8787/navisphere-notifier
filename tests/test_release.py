"""Архив для другого компьютера: всё для запуска, установщик зависимостей и ничего личного."""

import zipfile

import pytest

from navisphere.release import EXE_NAME, FOLDER_NAME, INSTALLER, PRIVATE, assemble, pack


@pytest.fixture
def project(tmp_path):
    """Рабочая папка бота, как она выглядит после месяца работы."""
    root = tmp_path / "bot"
    root.mkdir()
    for name, text in {
        EXE_NAME: "exe",
        "Navisphere.pyw": "#! python3.11",
        "run_app.py": "def main(): return 0",
        "run_bot.py": "",
        "requirements.txt": "requests",
        INSTALLER: "@echo off",
        "Включить автозапуск.cmd": "@echo off",
        "search.json": '{"sources": []}',
        ".env.example": "TELEGRAM_BOT_TOKEN=",
        ".env": "TELEGRAM_BOT_TOKEN=123:секрет",
        "seen_loads.json": "{}",
        "status.json": "{}",
        "menu.json": "{}",
        "alert_state.json": "{}",
        "routes.json": "{}",
        "api_ch.json": "{}",
    }.items():
        (root / name).write_text(text, encoding="utf-8")
    for folder, files in {"navisphere": ["__init__.py", "runner.py"], "assets": ["navisphere.ico"],
                          "deploy": ["setup_windows.ps1", "autostart.ps1"],
                          "navisphere/__pycache__": ["runner.cpython-311.pyc"],
                          "chrome-profile": ["Cookies"]}.items():
        (root / folder).mkdir(parents=True, exist_ok=True)
        for name in files:
            (root / folder / name).write_text("кука-входа-77" if folder == "chrome-profile" else "x",
                                              encoding="utf-8")
    tunnel = tmp_path / "cloudflared.exe"
    tunnel.write_text("tunnel", encoding="utf-8")
    return root, tunnel


def build(root, tunnel, **options):
    target = root / "release" / FOLDER_NAME
    assemble(root, target, exe=root / EXE_NAME, tunnel=str(tunnel), **options)
    return target


def test_everything_needed_to_start_is_inside(project):
    root, tunnel = project

    target = build(root, tunnel)

    names = {path.name for path in target.iterdir()}
    assert {EXE_NAME, "cloudflared.exe", "search.json", ".env.example",
            "ЗАПУСК.txt", INSTALLER, "Navisphere.pyw", "run_app.py", "requirements.txt",
            "navisphere", "assets", "deploy"} <= names
    assert (target / "deploy" / "setup_windows.ps1").exists(), "установщик зависимостей"
    assert (target / "navisphere" / "runner.py").exists(), "исходники — на случай, если exe не пустят"


def test_no_compiled_leftovers_travel(project):
    root, tunnel = project

    target = build(root, tunnel)

    assert not list(target.rglob("__pycache__")) and not list(target.rglob("*.pyc"))


def test_nothing_personal_leaves_the_computer(project):
    """Токен, входы на биржи и память о грузах остаются у хозяина."""
    root, tunnel = project

    target = build(root, tunnel)

    names = {path.name for path in target.rglob("*")}
    assert not names & set(PRIVATE)
    assert all("секрет" not in path.read_text(encoding="utf-8", errors="ignore")
               for path in target.rglob("*") if path.is_file())
    assert all("кука-входа-77" not in path.read_text(encoding="utf-8", errors="ignore")
               for path in target.rglob("*") if path.is_file())


def test_telegram_settings_travel_only_when_asked(project):
    root, tunnel = project

    target = build(root, tunnel, with_env=True)

    assert "секрет" in (target / ".env").read_text(encoding="utf-8")
    assert "одна запущенная копия" in (target / "ЗАПУСК.txt").read_text(encoding="utf-8").lower()


def test_without_a_built_program_the_installer_still_travels(project):
    """Нет готового exe — на другом компьютере установщик поставит Python и пакеты."""
    root, tunnel = project
    (root / EXE_NAME).unlink()
    target = root / "release" / FOLDER_NAME

    assemble(root, target, exe=None, tunnel=str(tunnel))

    assert not (target / EXE_NAME).exists()
    assert (target / INSTALLER).exists() and (target / "run_app.py").exists()


def test_without_a_tunnel_the_folder_is_still_made(project, caplog):
    root, _tunnel = project
    target = root / "release" / FOLDER_NAME

    with caplog.at_level("WARNING"):
        assemble(root, target, exe=root / EXE_NAME, tunnel="")

    assert (target / EXE_NAME).exists()
    assert any("cloudflared" in record.getMessage() for record in caplog.records), \
        "без туннеля установщик скачает его сам — об этом надо сказать"


def test_an_old_release_is_replaced(project):
    root, tunnel = project
    target = root / "release" / FOLDER_NAME
    target.mkdir(parents=True)
    (target / "старьё.txt").write_text("x", encoding="utf-8")

    build(root, tunnel)

    assert not (target / "старьё.txt").exists()


def test_the_instructions_explain_the_first_run(project):
    root, tunnel = project

    target = build(root, tunnel)

    text = (target / "ЗАПУСК.txt").read_text(encoding="utf-8")
    assert INSTALLER in text
    assert "@BotFather" in text and "/start" in text
    assert "одна запущенная копия" in text.lower()


def test_the_archive_holds_the_folder(project):
    root, tunnel = project
    target = build(root, tunnel)

    archive = pack(target)

    with zipfile.ZipFile(archive) as packed:
        names = packed.namelist()
    assert f"{FOLDER_NAME}/{EXE_NAME}" in names
    assert f"{FOLDER_NAME}/{INSTALLER}" in names
    assert not any(name.endswith("/.env") for name in names)


def test_the_command_builds_folder_and_archive(project, monkeypatch):
    from navisphere import release

    root, tunnel = project
    monkeypatch.chdir(root)
    monkeypatch.setattr(release, "program_path", lambda: str(tunnel))

    assert release.main([]) == 0
    assert (root / "release" / FOLDER_NAME / EXE_NAME).exists()
    assert (root / "release" / f"{FOLDER_NAME}.zip").exists()
    assert not (root / "release" / FOLDER_NAME / ".env").exists()


def test_the_command_can_take_telegram_settings(project, monkeypatch):
    from navisphere import release

    root, tunnel = project
    monkeypatch.chdir(root)
    monkeypatch.setattr(release, "program_path", lambda: str(tunnel))

    assert release.main(["--with-env"]) == 0
    assert (root / "release" / FOLDER_NAME / ".env").exists()


def test_the_command_wants_the_program_folder(tmp_path, monkeypatch):
    from navisphere import release

    monkeypatch.chdir(tmp_path)

    assert release.main([]) == 2
    assert not (tmp_path / "release").exists()


def test_the_program_library_folder_travels_with_the_exe(project):
    root, tunnel = project
    (root / "_internal").mkdir()
    (root / "_internal" / "python311.dll").write_text("dll", encoding="utf-8")

    target = build(root, tunnel)

    assert (target / "_internal" / "python311.dll").exists(), "без этой папки exe не запустится"


def test_the_program_is_one_file_named_like_the_bot():
    assert EXE_NAME == "109 Bot.exe"


def test_the_command_takes_the_freshly_built_single_exe(project, monkeypatch):
    """Exe одним файлом лежит в сборке (и на рабочем столе), а не в папке проекта."""
    from navisphere import release

    root, tunnel = project
    (root / EXE_NAME).unlink()
    built = root / "build" / "app"
    built.mkdir(parents=True)
    (built / EXE_NAME).write_text("свежий", encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.setattr(release, "program_path", lambda: str(tunnel))

    assert release.main([]) == 0
    assert (root / "release" / FOLDER_NAME / EXE_NAME).read_text(encoding="utf-8") == "свежий"

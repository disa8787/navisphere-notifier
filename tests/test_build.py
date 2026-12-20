"""Сборка: программа — один файл «109 Bot.exe», без папки с библиотеками рядом."""

from navisphere.app import build


def test_the_program_is_built_as_one_file_named_like_the_bot(tmp_path):
    parts = build.command(tmp_path)

    assert "--onefile" in parts and "--onedir" not in parts
    assert parts[parts.index("--name") + 1] == "109 Bot"
    assert "--windowed" in parts
    assert parts[-1].endswith("run_app.py")


def test_everything_the_window_needs_rides_inside(tmp_path):
    parts = build.command(tmp_path)
    data = [parts[index + 1] for index, part in enumerate(parts) if part == "--add-data"]

    assert any(item.endswith(";assets") for item in data), "значок окна и трея"
    assert any(item.endswith(";webview_lib") for item in data), "библиотеки WebView2"
    for hidden in ("navisphere.app.window", "navisphere.launcher", "clr"):
        assert hidden in parts


def test_installing_puts_one_file_where_asked(tmp_path):
    built = tmp_path / "build" / "app"
    built.mkdir(parents=True)
    (built / "109 Bot.exe").write_bytes(b"new")
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    (desktop / "109 Bot.exe").write_bytes(b"old")

    placed = build.install(tmp_path, desktop)

    assert placed == desktop / "109 Bot.exe" and placed.read_bytes() == b"new"
    assert [path.name for path in desktop.iterdir()] == ["109 Bot.exe"], "никакой папки рядом"

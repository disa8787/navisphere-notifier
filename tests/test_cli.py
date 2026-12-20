import pytest

from navisphere import cli, logs
from navisphere.cli import EXIT_CONFIG, EXIT_ERROR, EXIT_OK, build_parser, main
from navisphere.errors import ManualInterventionRequired
from navisphere.runner import EXIT_MANUAL_ACTION, PollResult


@pytest.fixture
def in_tmp_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_parser_requires_a_command():
    with pytest.raises(SystemExit):
        build_parser().parse_args([])


def test_parser_accepts_probe_options():
    args = build_parser().parse_args(["probe", "https://example.com", "--headful"])
    assert args.url == "https://example.com"
    assert args.headful is True


def test_missing_telegram_settings_exit_with_config_code(in_tmp_cwd):
    assert main(["once"]) == EXIT_CONFIG


def test_missing_search_config_exits_with_config_code(in_tmp_cwd, telegram_env):
    assert main(["once"]) == EXIT_CONFIG


def test_once_reports_result(in_tmp_cwd, telegram_env, monkeypatch):
    monkeypatch.setattr(cli.Sites, "load", classmethod(lambda _cls, _path: object()))
    monkeypatch.setattr(
        cli, "poll_once",
        lambda *_a, **_k: PollResult(total=5, new=2, sent=2, seeded=False),
    )
    assert main(["once"]) == EXIT_OK


def test_manual_intervention_maps_to_its_own_exit_code(in_tmp_cwd, telegram_env, monkeypatch):
    monkeypatch.setattr(cli.Sites, "load", classmethod(lambda _cls, _path: object()))

    def boom(*_args, **_kwargs):
        raise ManualInterventionRequired("нужен код из SMS")

    monkeypatch.setattr(cli, "poll_once", boom)
    assert main(["once"]) == EXIT_MANUAL_ACTION


def test_check_sends_a_test_message(in_tmp_cwd, telegram_env, monkeypatch):
    sent = []
    monkeypatch.setattr(cli.TelegramNotifier, "send",
                        lambda _self, text, **_kw: sent.append(text))

    assert main(["check"]) == EXIT_OK
    assert "Проверка связи" in sent[0]


def test_login_without_credentials_exits_with_config_code(in_tmp_cwd, telegram_env):
    assert main(["login"]) == EXIT_CONFIG


def test_dotenv_is_loaded_from_working_directory(in_tmp_cwd, monkeypatch):
    (in_tmp_cwd / ".env").write_text(
        "TELEGRAM_BOT_TOKEN=1:2\nTELEGRAM_CHAT_ID=99\n", encoding="utf-8"
    )
    sent = []
    monkeypatch.setattr(cli.TelegramNotifier, "send",
                        lambda _self, text, **_kw: sent.append(text))

    assert main(["check"]) == EXIT_OK
    assert sent, "после чтения .env бот должен уметь писать в Telegram"


def test_chatid_lists_chats(in_tmp_cwd, telegram_env, monkeypatch, caplog):
    monkeypatch.setattr(
        cli.TelegramNotifier, "discover_chats",
        lambda _self: [{"chat_id": "-100500", "type": "group", "title": "Грузы"}],
    )
    with caplog.at_level("INFO"):
        assert main(["chatid"]) == EXIT_OK
    assert any("-100500" in record.getMessage() for record in caplog.records)


def test_chatid_without_updates_warns(in_tmp_cwd, telegram_env, monkeypatch, caplog):
    monkeypatch.setattr(cli.TelegramNotifier, "discover_chats", lambda _self: [])
    with caplog.at_level("WARNING"):
        assert main(["chatid"]) == EXIT_OK
    assert any("Напишите боту" in record.message for record in caplog.records)


def test_probe_works_on_an_unfilled_search_config(in_tmp_cwd, telegram_env, monkeypatch):
    """probe запускают именно тогда, когда search.json ещё состоит из заглушек."""
    monkeypatch.setenv("BROWSER_MODE", "own")
    (in_tmp_cwd / "search.json").write_text(
        '{"mode": "dom", "find_loads_url": "FILL_ME", "lanes": []}', encoding="utf-8"
    )
    seen = {}
    monkeypatch.setattr(cli, "probe",
                        lambda _cfg, url, **_kw: seen.update(url=url) or in_tmp_cwd)

    assert main(["probe"]) == EXIT_OK
    assert seen["url"].startswith("https://"), "должен открыться портал, а не упасть"


def test_probe_prefers_the_url_from_a_filled_config(in_tmp_cwd, telegram_env, monkeypatch):
    monkeypatch.setenv("BROWSER_MODE", "own")
    (in_tmp_cwd / "search.json").write_text(
        '{"find_loads_url": "https://www.navispherecarrier.com/find-loads"}', encoding="utf-8"
    )
    seen = {}
    monkeypatch.setattr(cli, "probe",
                        lambda _cfg, url, **_kw: seen.update(url=url) or in_tmp_cwd)

    main(["probe"])
    assert seen["url"].endswith("/find-loads")


def test_login_accepts_headful_flag():
    assert build_parser().parse_args(["login", "--headful"]).headful is True


def test_login_flag_beats_env(in_tmp_cwd, telegram_env, monkeypatch):
    """На Windows проще передать флаг, чем выставлять HEADFUL в окружении."""
    monkeypatch.setenv("NAVISPHERE_USERNAME", "user@example.com")
    monkeypatch.setenv("NAVISPHERE_PASSWORD", "secret")
    seen = {}

    def fake_session(_config, *, headful, use_storage_state):
        seen["headful"] = headful
        raise ManualInterventionRequired("останавливаемся до реального браузера")

    monkeypatch.setattr(cli, "browser_session", fake_session)

    main(["login", "--headful"])
    assert seen["headful"] is True


def test_probe_in_attach_mode_does_not_need_a_url(in_tmp_cwd, telegram_env, monkeypatch):
    """В браузере пользователя probe слушает уже открытую вкладку."""
    seen = {}
    monkeypatch.setattr(cli, "probe", lambda _cfg, url, **_kw: seen.update(url=url) or in_tmp_cwd)

    assert main(["probe"]) == EXIT_OK
    assert seen["url"] == "", "навигировать по чужой вкладке не нужно"


def test_browser_command_launches_chrome(in_tmp_cwd, telegram_env, monkeypatch):
    monkeypatch.delenv("CDP_PORT", raising=False)
    launched = {}
    monkeypatch.setattr(cli, "cdp_version", lambda _port: None)
    monkeypatch.setattr(cli, "find_chrome", lambda _path: "C:/chrome.exe")
    monkeypatch.setattr(
        cli, "launch_chrome",
        lambda chrome, profile, port, url: launched.update(
            chrome=chrome, profile=profile, port=port, url=url
        ),
    )

    assert main(["browser"]) == EXIT_OK
    assert launched["port"] == 9222
    assert "navispherecarrier.com" in launched["url"]


def test_browser_command_reuses_a_running_chrome(in_tmp_cwd, telegram_env, monkeypatch):
    """Второй запуск не должен плодить окна поверх уже открытого браузера."""
    monkeypatch.setattr(cli, "cdp_version", lambda _port: {"Browser": "Chrome/152"})
    monkeypatch.setattr(cli, "launch_chrome", lambda *_a: pytest.fail("Chrome уже открыт"))

    assert main(["browser"]) == EXIT_OK


def test_browser_command_accepts_a_custom_url(in_tmp_cwd, telegram_env, monkeypatch):
    launched = {}
    monkeypatch.setattr(cli, "cdp_version", lambda _port: None)
    monkeypatch.setattr(cli, "find_chrome", lambda _path: "C:/chrome.exe")
    monkeypatch.setattr(cli, "launch_chrome",
                        lambda _c, _p, _port, url: launched.update(url=url))

    main(["browser", "--url", "https://www.navispherecarrier.com/find-loads"])
    assert launched["url"].endswith("/find-loads")


def test_check_explains_an_unknown_chat(in_tmp_cwd, telegram_env, monkeypatch, caplog):
    """«chat not found» — самая частая ошибка настройки, она должна объясняться."""
    from navisphere.errors import TelegramError

    def boom(_self, _text, **_kw):
        raise TelegramError('HTTP 400: {"description":"Bad Request: chat not found"}')

    monkeypatch.setattr(cli.TelegramNotifier, "send", boom)

    with caplog.at_level("ERROR"):
        assert main(["check"]) == EXIT_CONFIG
    assert any("chatid" in record.getMessage() for record in caplog.records)


def test_check_does_not_swallow_other_telegram_errors(in_tmp_cwd, telegram_env, monkeypatch):
    from navisphere.errors import TelegramError

    def boom(_self, _text, **_kw):
        raise TelegramError("HTTP 401: unauthorized")

    monkeypatch.setattr(cli.TelegramNotifier, "send", boom)
    assert main(["check"]) == EXIT_ERROR


def test_setup_logging_survives_a_narrow_console(monkeypatch):
    """Стрелка в имени лейна не должна ронять вывод на cp866-консоли Windows."""
    calls = []

    class NarrowStream:
        def reconfigure(self, **kwargs):
            calls.append(kwargs)

    monkeypatch.setattr(logs.sys, "stdout", NarrowStream())
    monkeypatch.setattr(logs.sys, "stderr", NarrowStream())

    logs.setup_logging("INFO")

    assert all(call["errors"] == "replace" for call in calls)


def test_setup_logging_tolerates_streams_without_reconfigure(monkeypatch):
    monkeypatch.setattr(logs.sys, "stdout", object())
    monkeypatch.setattr(logs.sys, "stderr", object())

    logs.setup_logging("INFO")  # не должно бросать


def test_lanes_writes_open_tabs_into_search_config(in_tmp_cwd, telegram_env, monkeypatch):
    """Ссылки лейнов снимаются с вкладок — руками их копировать не надо."""
    from contextlib import contextmanager

    (in_tmp_cwd / "search.json").write_text('{"mode": "dom", "lanes": []}', encoding="utf-8")

    class Tab:
        def __init__(self, url):
            self.url = url

    @contextmanager
    def fake_session(_config):
        yield (object(), [
            Tab("https://x/home"),
            Tab("https://x/find-loads/single?originCity=Dallas&originStateProvinceCode=TX"),
            Tab("https://x/find-loads/single?originCity=Houston&originStateProvinceCode=TX"),
        ])

    monkeypatch.setattr(cli, "attached_session", fake_session)

    assert main(["lanes"]) == EXIT_OK

    import json
    saved = json.loads((in_tmp_cwd / "search.json").read_text(encoding="utf-8"))
    assert [lane["name"] for lane in saved["lanes"]] == [
        "Dallas, TX → куда угодно",
        "Houston, TX → куда угодно",
    ]
    assert all("find-loads" in lane["url"] for lane in saved["lanes"])
    assert saved["mode"] == "dom", "остальные настройки не должны потеряться"


def test_lanes_without_open_tabs_is_reported(in_tmp_cwd, telegram_env, monkeypatch):
    from contextlib import contextmanager

    @contextmanager
    def fake_session(_config):
        yield (object(), [])

    monkeypatch.setattr(cli, "attached_session", fake_session)

    assert main(["lanes"]) == EXIT_CONFIG


def test_export_session_saves_cookies(in_tmp_cwd, telegram_env, monkeypatch, caplog):
    saved = {}
    monkeypatch.setattr(cli, "export_storage_state",
                        lambda _config, path: saved.setdefault("path", path) and 0 or 12)

    with caplog.at_level("INFO"):
        assert main(["export-session"]) == EXIT_OK

    assert saved["path"].name == "storage_state.json"
    assert any("12 cookies" in record.getMessage() for record in caplog.records)
